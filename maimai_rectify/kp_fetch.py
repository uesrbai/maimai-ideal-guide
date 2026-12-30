"""下载社区贡献的训练数据（Release `dataset` 里的 contrib-*.zip），合并成一个 kp_train / kp_yolo 能直接用的目录。

  maiig model fetch-data OUT_DIR       （或 python kp_fetch.py OUT_DIR）
之后：maiig model train OUT_DIR（可以和自己生成的数据目录一起用：先各自生成，再把 labels.jsonl 拼起来）。
已经下载过的包会跳过。只用 Python 标准库；公开仓库不需要登录。
"""
import io, json, os, sys, urllib.error, urllib.request, zipfile

API = 'https://api.github.com/repos/uesrbai/maimai-ideal-guide'


def get(url, raw=False):
    r = urllib.request.Request(url, headers={'User-Agent': 'maiig', 'Accept': 'application/vnd.github+json'})
    with urllib.request.urlopen(r, timeout=300) as resp:
        b = resp.read()
    return b if raw else json.loads(b)


def fetch(out, log=print):
    os.makedirs(os.path.join(out, 'images'), exist_ok=True)
    try:
        rel = get(f'{API}/releases/tags/dataset')
    except urllib.error.HTTPError as e:
        if e.code == 404:
            log('还没有社区贡献的数据（仓库里没有 dataset 这个 Release）')
            return 0
        raise
    done_p = os.path.join(out, 'fetched.json')
    done = set(json.load(open(done_p))) if os.path.exists(done_p) else set()
    lab = os.path.join(out, 'labels.jsonl')
    n_new = 0
    for a in sorted(rel.get('assets', []), key=lambda a: a['name']):
        if not (a['name'].startswith('contrib-') and a['name'].endswith('.zip')) or a['name'] in done:
            continue
        log(f'下载 {a["name"]}（{a["size"] / 1e6:.1f} MB）')
        z = zipfile.ZipFile(io.BytesIO(get(a['browser_download_url'], raw=True)))
        rows = [json.loads(l) for l in z.read('labels.jsonl').decode().splitlines() if l.strip()]
        with open(lab, 'a') as f:
            for r in rows:
                name = os.path.basename(r['img'])
                if os.path.dirname(r['img']) != 'images' or '..' in name:
                    continue
                open(os.path.join(out, 'images', name), 'wb').write(z.read(r['img']))
                r['img'] = f'images/{name}'
                r['src'] = f'{r.get("src", "contrib")}|{a["name"]}'
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
                n_new += 1
        done.add(a['name'])
        json.dump(sorted(done), open(done_p, 'w'))
    log(f'新增 {n_new} 张；目录 {out}')
    return n_new


if __name__ == '__main__':
    fetch(sys.argv[1])
