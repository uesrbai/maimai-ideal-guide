"""训练数据贡献的自动审查与合入（GitHub Actions 每天跑一次，新 Issue / 评论 / 打标签时也会跑）。

流程（每个带 contribution 标签、还没处理过的 Issue）：
  1. 从 Issue 正文和评论里找最后一个 .zip 附件，下载
  2. tools/contrib_review.py 审查（格式、标注几何、和已有数据去重、人脸）
  3. accept：通过的样本打成 contrib-<Issue号>.zip，上传到 Release `dataset`，更新索引 index.json（内容哈希，用来去重），
             回复结果、打 merged 标签、关闭 Issue
     needs-review：打 needs-review 标签并说明原因；维护者看过后打 approved 标签，下一次运行就合入（或打 rejected）
     reject：回复原因、打 rejected 标签、关闭 Issue（改好后新开一个）
环境变量：GITHUB_TOKEN、GITHUB_REPOSITORY（Actions 自动提供）；CONTRIB_FACE_MODEL（YuNet 模型，可选）。

本地试跑（不连 GitHub，不改任何东西）：
  python tools/contrib_bot.py --dry-run --zip 包.zip [--index index.json]
"""
import argparse, io, json, os, re, shutil, sys, tempfile, time, urllib.error, urllib.request, zipfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import contrib_review as cr

API = 'https://api.github.com'
UPLOADS = 'https://uploads.github.com'
LABELS = {'contribution': '1d76db', 'merged': '0e8a16', 'needs-review': 'fbca04', 'approved': '5319e7', 'rejected': 'b60205'}
ZIP_RE = re.compile(r'https://github\.com/(?:user-attachments/files/\d+/[^\s)\]"<>]+?|[\w.-]+/[\w.-]+/files/\d+/[^\s)\]"<>]+?)\.zip')
DATASET_TAG = 'dataset'


class GH:
    def __init__(self, token, repo):
        self.token, self.repo = token, repo

    def req(self, method, url, data=None, ctype='application/json', accept='application/vnd.github+json', raw=False):
        if not url.startswith('http'):
            url = f'{API}/repos/{self.repo}{url}'
        body = None if data is None else (data if isinstance(data, (bytes, bytearray)) else json.dumps(data).encode())
        r = urllib.request.Request(url, data=body, method=method, headers={
            'Authorization': f'Bearer {self.token}', 'Accept': accept, 'User-Agent': 'maiig-contrib-bot',
            'X-GitHub-Api-Version': '2022-11-28', **({'Content-Type': ctype} if body is not None else {})})
        try:
            with urllib.request.urlopen(r, timeout=120) as resp:
                b = resp.read()
                return b if raw else (json.loads(b) if b else None)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise RuntimeError(f'{method} {url}: {e.code} {e.read()[:300]!r}')

    def paged(self, url):
        out, page = [], 1
        while True:
            sep = '&' if '?' in url else '?'
            r = self.req('GET', f'{url}{sep}per_page=100&page={page}') or []
            out += r
            if len(r) < 100:
                return out
            page += 1

    # ---- 标签、评论
    def ensure_labels(self):
        have = {l['name'] for l in self.paged('/labels')}
        for n, c in LABELS.items():
            if n not in have:
                self.req('POST', '/labels', dict(name=n, color=c))

    def comment(self, num, text):
        self.req('POST', f'/issues/{num}/comments', dict(body=text))

    def add_label(self, num, name):
        self.req('POST', f'/issues/{num}/labels', dict(labels=[name]))

    def remove_label(self, num, name):
        try:
            self.req('DELETE', f'/issues/{num}/labels/{urllib.request.quote(name)}')
        except RuntimeError:
            pass

    def close(self, num, reason='completed'):
        self.req('PATCH', f'/issues/{num}', dict(state='closed', state_reason=reason))

    # ---- Release
    def dataset_release(self):
        r = self.req('GET', f'/releases/tags/{DATASET_TAG}')
        if r is None:
            r = self.req('POST', '/releases', dict(tag_name=DATASET_TAG, name='训练数据集（社区贡献）', prerelease=True,
                                                    body='由 Issue 贡献、自动审查后合入的训练数据。每个 contrib-<Issue号>.zip 是一份；'
                                                         'index.json 记录内容哈希（去重）。用 `maiig model fetch-data` 下载合并。'))
        return r

    def asset(self, rel, name):
        for a in rel.get('assets', []):
            if a['name'] == name:
                return a
        return None

    def download_asset(self, a):
        return self.req('GET', a['url'], accept='application/octet-stream', raw=True)

    def upload_asset(self, rel, name, data, ctype):
        old = self.asset(rel, name)
        if old:
            self.req('DELETE', f'/releases/assets/{old["id"]}')
        url = f'{UPLOADS}/repos/{self.repo}/releases/{rel["id"]}/assets?name={urllib.request.quote(name)}'
        return self.req('POST', url, data=data, ctype=ctype)

    def download(self, url):
        r = urllib.request.Request(url, headers={'Authorization': f'Bearer {self.token}', 'User-Agent': 'maiig-contrib-bot'})
        with urllib.request.urlopen(r, timeout=300) as resp:
            return resp.read()


def find_zip(texts):
    urls = []
    for t in texts:
        urls += [m.group(0) for m in ZIP_RE.finditer(t or '')]
    return urls[-1] if urls else None


def zip_dir(d):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(d):
            for fn in files:
                full = os.path.join(root, fn)
                z.write(full, os.path.relpath(full, d))
    return buf.getvalue()


def report_md(rep):
    s = rep.get('summary', {})
    lines = [f'- 样本：{rep["samples"]} 张，通过几何检查 {rep["passed"]} 张，和已有数据重复 {rep["duplicates"]} 张',
             f'- 人脸检查：{rep.get("face_check", "?")}，疑似人脸 {len(rep.get("faces", []))} 张',
             f'- 来源：{s.get("source", "?")}（{s.get("frames", "?")} 帧，maiig {s.get("maiig", "?")}，路线 {s.get("backend", "?")}）']
    if rep.get('fail_reasons'):
        lines.append('- 没通过的原因：' + '，'.join(f'{k} {v} 张' for k, v in rep['fail_reasons'].items()))
    if rep.get('reasons'):
        lines.append('- 结论说明：' + '；'.join(rep['reasons']))
    return '\n'.join(lines)


def process(gh, issue, rel, index, log=print):
    num = issue['number']
    labels = {l['name'] for l in issue.get('labels', [])}
    approved = 'approved' in labels
    texts = [issue.get('body') or ''] + [c.get('body') or '' for c in gh.paged(f'/issues/{num}/comments')]
    url = find_zip(texts)
    if not url:
        gh.comment(num, '没找到 .zip 附件。请把 `maiig contribute 输出目录` 生成的 zip 拖进评论框，等出现链接后再发表评论。')
        gh.add_label(num, 'rejected')
        return 'no-zip'
    tmp = tempfile.mkdtemp(prefix='contrib_')
    try:
        zp = os.path.join(tmp, 'pack.zip')
        data = gh.download(url)
        if len(data) > 30 * 1024 * 1024:
            raise RuntimeError('附件超过 30 MB')
        open(zp, 'wb').write(data)
        out = os.path.join(tmp, 'ok')
        rep = cr.review(zp, index['sha1'], out)
        verdict = rep['verdict']
        if verdict == 'needs-review' and approved and rep['passed']:
            verdict = 'accept'
            rep['reasons'].append('维护者已确认（approved）')
        if verdict == 'accept':
            name = f'contrib-{num}.zip'
            gh.upload_asset(rel, name, zip_dir(out), 'application/zip')
            index['sha1'] += rep.get('shas', [])
            index['packs'].append(dict(issue=num, asset=name, samples=rep['passed'], date=time.strftime('%Y-%m-%d'),
                                       source=rep.get('summary', {}).get('source')))
            gh.upload_asset(rel, 'index.json', json.dumps(index, ensure_ascii=False).encode(), 'application/json')
            gh.comment(num, f'✅ 自动审查通过，已合入训练数据集（Release `{DATASET_TAG}` 的 `{name}`）。谢谢！\n\n{report_md(rep)}')
            for l in ('needs-review', 'rejected'):
                gh.remove_label(num, l)
            gh.add_label(num, 'merged')
            gh.close(num)
        elif verdict == 'needs-review':
            faces = '\n'.join(f'  - `{f}`' for f in rep.get('faces', [])[:20])
            gh.comment(num, f'👀 需要人工确认后再合入。\n\n{report_md(rep)}\n\n疑似有人脸的图：\n{faces or "（无）"}\n\n'
                            '维护者看过没问题请打 `approved` 标签（下次运行自动合入），有问题请打 `rejected`。')
            gh.add_label(num, 'needs-review')
        else:
            gh.comment(num, f'❌ 自动审查没通过。\n\n{report_md(rep)}\n\n'
                            + (f'没通过的例子：{", ".join(e["img"] + "（" + e["reason"] + "）" for e in rep.get("fail_examples", [])[:3])}\n\n'
                               if rep.get('fail_examples') else '')
                            + '请用最新版 maiig 重新生成（`maiig update` 后 `maiig contribute 输出目录 --submit`），新开一个 Issue 提交。')
            gh.add_label(num, 'rejected')
            gh.close(num, 'not_planned')
        log(f'#{num}: {verdict}（{rep["passed"]}/{rep["samples"]}）')
        return verdict
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true'); ap.add_argument('--zip'); ap.add_argument('--index')
    a = ap.parse_args()
    if a.dry_run:
        idx = json.load(open(a.index)) if a.index else dict(sha1=[], packs=[])
        rep = cr.review(a.zip, idx['sha1'], None)
        print(f'结论：{rep["verdict"]}\n{report_md(rep)}')
        return 0
    gh = GH(os.environ['GITHUB_TOKEN'], os.environ['GITHUB_REPOSITORY'])
    gh.ensure_labels()
    rel = gh.dataset_release()
    ia = gh.asset(rel, 'index.json')
    index = json.loads(gh.download_asset(ia)) if ia else dict(sha1=[], packs=[])
    issues = gh.paged('/issues?state=open&labels=contribution')
    todo = []
    for it in issues:
        if 'pull_request' in it:
            continue
        labels = {l['name'] for l in it.get('labels', [])}
        if labels & {'merged', 'rejected'}:
            continue
        if 'needs-review' in labels and 'approved' not in labels:
            continue
        todo.append(it)
    print(f'待审查 {len(todo)} 个 Issue')
    for it in todo:
        try:
            process(gh, it, rel, index)
            rel = gh.dataset_release()                      # 资产列表变了，重新取
        except Exception as e:
            print(f'#{it["number"]}: 出错 {e}')
            try:
                gh.comment(it['number'], f'⚠️ 自动审查出错，稍后会重试：`{str(e)[:300]}`')
            except Exception:
                pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
