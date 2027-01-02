"""客户端更新：程序（GitHub main 分支最新提交）+ 模型（GitHub Release `models` 里的文件）。

  maiig update            检查并更新（先问）
  maiig update --check    只检查
  maiig update --yes      不问，直接更新
  maiig update --auto ask|auto|off    设置启动时的行为：先问（默认）/ 自动更新 / 不检查

怎么更新程序：
  - 装在 git 仓库里（开发者 clone 的）：git pull --ff-only
  - 其他（一键启动脚本、pip / pipx 装的）：pip 从 GitHub 下载 main 分支的源码包重新安装（不需要装 git）
模型装到 ~/.maiig/models/（kpnet.onnx、yolo_pose.pt、mvnet.onnx），maiig run / maiig live 自动找到。
记录在 ~/.maiig/installed.json；设置在 ~/.maiig/config.json。只用 Python 标准库。
"""
import hashlib, json, os, subprocess, sys, time, urllib.request

OWNER_REPO = 'uesrbai/maimai-ideal-guide'
API = f'https://api.github.com/repos/{OWNER_REPO}'
BASE = os.path.join(os.path.expanduser('~'), '.maiig')
STATE = os.path.join(BASE, 'installed.json')
CONFIG = os.path.join(BASE, 'config.json')
MODELS = os.path.join(BASE, 'models')
MODEL_FILES = {'kpnet.onnx': 'kpnet.onnx', 'yolo_pose.pt': 'yolo_pose.pt', 'mvnet.onnx': 'mvnet.onnx'}   # Release 资产名 -> 本地文件名
HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)


def _load(p, default):
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:
        return default


def _save(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(d, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def config():
    c = dict(dict(auto_update='ask', check_interval_h=12), **_load(CONFIG, {}))
    if os.environ.get('MAIIG_AUTO_UPDATE'):          # 容器里部署时用环境变量关掉自动更新（镜像按版本发布）
        c['auto_update'] = os.environ['MAIIG_AUTO_UPDATE']
    return c


def set_config(**kw):
    c = _load(CONFIG, {}); c.update(kw); _save(CONFIG, c)


def _get(url, timeout=8):
    req = urllib.request.Request(url, headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'maiig-updater'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _git_checkout():
    return os.path.isdir(os.path.join(REPO_ROOT, '.git'))


def _local_sha():
    if _git_checkout():
        try:
            return subprocess.run(['git', '-C', REPO_ROOT, 'rev-parse', 'HEAD'], capture_output=True, text=True,
                                  timeout=10).stdout.strip() or None
        except Exception:
            return None
    return _load(STATE, {}).get('sha')


def version_string():
    """给界面看的版本：v0.1.0（有提交号就加上前 7 位）。"""
    try:
        from maimai_rectify import __version__
    except Exception:
        __version__ = '?'
    sha = _local_sha()
    return f'v{__version__}' + (f' ({sha[:7]})' if sha else '')


def _remote_version(sha, timeout=8):
    """main 上那个提交的版本号（读 maimai_rectify/__init__.py），读不到就 None。"""
    import re
    try:
        with urllib.request.urlopen(f'https://raw.githubusercontent.com/{OWNER_REPO}/{sha}/maimai_rectify/__init__.py',
                                    timeout=timeout) as r:
            m = re.search(r"__version__\s*=\s*'([^']+)'", r.read().decode())
            return m.group(1) if m else None
    except Exception:
        return None


def check(timeout=8):
    """返回 dict：code（有新提交时 {'from', 'to', 'message'}）、models（有更新的模型列表）、error。不改动任何东西。"""
    out = dict(code=None, models=[], error=None)
    try:
        c = _get(f'{API}/commits/main', timeout)
        sha, msg = c['sha'], c['commit']['message'].split('\n')[0]
        cur = _local_sha()
        if cur != sha:
            out['code'] = dict(to=sha, frm=cur, message=msg, date=c['commit']['committer']['date'],
                               version=_remote_version(sha, timeout))
    except Exception as e:
        out['error'] = f'检查程序更新失败：{e}'
        return out
    try:
        rel = _get(f'{API}/releases/tags/models', timeout)
        have = _load(STATE, {}).get('models', {})
        for a in rel.get('assets', []):
            if a['name'] in MODEL_FILES:
                local = os.path.join(MODELS, MODEL_FILES[a['name']])
                if have.get(a['name'], {}).get('id') != a['id'] or not os.path.exists(local):
                    out['models'].append(dict(name=a['name'], id=a['id'], url=a['browser_download_url'], size=a['size'],
                                              updated=a['updated_at']))
    except Exception:
        pass                    # 还没有发布模型（没有 models 这个 Release）就当没有更新
    return out


def describe(info):
    lines = []
    if info.get('error'):
        lines.append(info['error'])
    c = info.get('code')
    if c:
        lines.append(f'程序有新版本：{version_string()} → ' + (f'v{c["version"]} ' if c.get('version') else '') +
                     f'({c["to"][:7]})：{c["message"]}（{c["date"][:10]}）')
    for m in info.get('models', []):
        lines.append(f'模型有更新：{m["name"]}（{m["size"] / 1e6:.1f} MB，{m["updated"][:10]}）')
    return lines or ['已是最新']


def update_code(info, log=print):
    c = info['code']
    if _git_checkout():
        log('git 仓库：git pull --ff-only')
        rc = subprocess.call(['git', '-C', REPO_ROOT, 'pull', '--ff-only'])
    else:
        url = f'https://github.com/{OWNER_REPO}/archive/{c["to"]}.zip'
        log(f'从 GitHub 下载并重新安装：{url}')
        rc = subprocess.call([sys.executable, '-m', 'pip', 'install', '--upgrade', '--force-reinstall', '--no-deps', url])
        if rc == 0:
            rc = subprocess.call([sys.executable, '-m', 'pip', 'install', url])       # 新增的依赖
    if rc == 0:
        st = _load(STATE, {}); st['sha'] = c['to']; st['updated'] = time.strftime('%Y-%m-%d %H:%M:%S'); _save(STATE, st)
        log('程序已更新，重新打开 maiig 后生效')
    else:
        log('程序更新失败（见上面的信息），原来的版本还能用')
    return rc == 0


def update_models(info, log=print):
    os.makedirs(MODELS, exist_ok=True)
    st = _load(STATE, {}); have = st.setdefault('models', {})
    ok = True
    for m in info.get('models', []):
        dst = os.path.join(MODELS, MODEL_FILES[m['name']])
        tmp = dst + '.part'
        log(f'下载模型 {m["name"]}（{m["size"] / 1e6:.1f} MB）…')
        try:
            req = urllib.request.Request(m['url'], headers={'User-Agent': 'maiig-updater'})
            h = hashlib.sha256()
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, 'wb') as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b); h.update(b)
            if os.path.getsize(tmp) != m['size']:
                raise IOError('大小不对，下载不完整')
            os.replace(tmp, dst)
            have[m['name']] = dict(id=m['id'], sha256=h.hexdigest(), updated=m['updated'])
            log(f'  已装到 {dst}')
        except Exception as e:
            ok = False
            log(f'  下载失败：{e}')
            if os.path.exists(tmp):
                os.remove(tmp)
    _save(STATE, st)
    return ok


def record_install(sha=None):
    """一键启动脚本装完后调用：记下装的是哪个提交。"""
    st = _load(STATE, {})
    if sha is None:
        try:
            sha = _get(f'{API}/commits/main')['sha']
        except Exception:
            sha = None
    st['sha'] = sha; st['installed'] = time.strftime('%Y-%m-%d %H:%M:%S'); _save(STATE, st)


def due():
    """距离上次检查超过 check_interval_h 小时才检查（不每次启动都连网）。"""
    st = _load(STATE, {})
    return time.time() - st.get('last_check', 0) > config()['check_interval_h'] * 3600


def mark_checked():
    st = _load(STATE, {}); st['last_check'] = time.time(); _save(STATE, st)


def startup(ask=input, log=print, force=False):
    """启动时调用：按设置检查 / 询问 / 自动更新。返回 True 表示程序更新了（需要重新打开）。"""
    mode = config()['auto_update']
    if mode == 'off' or (not force and not due()):
        return False
    info = check(timeout=5)
    mark_checked()
    if info.get('error') or (not info['code'] and not info['models']):
        return False
    for ln in describe(info):
        log(ln)
    if mode != 'auto':
        try:
            a = ask('要现在更新吗？[Y/n] ').strip().lower()
        except EOFError:
            a = 'n'
        if a not in ('', 'y', 'yes', '是', '好'):
            log('先不更新（maiig update 随时可以更新；maiig update --auto auto 以后自动更新）')
            return False
    changed = False
    if info['models']:
        update_models(info, log)
    if info['code']:
        changed = update_code(info, log)
    return changed


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description='更新 maiig 程序和模型')
    ap.add_argument('--check', action='store_true'); ap.add_argument('--yes', action='store_true')
    ap.add_argument('--auto', choices=['ask', 'auto', 'off'])
    ap.add_argument('--startup', action='store_true', help='（启动脚本用）按设置检查')
    a = ap.parse_args(argv)
    if a.auto:
        set_config(auto_update=a.auto)
        print({'ask': '启动时检查，有更新先问', 'auto': '启动时检查，有更新自动装', 'off': '启动时不检查'}[a.auto])
        return 0
    if a.startup:
        ask = (lambda q: 'y') if a.yes else input
        return 3 if startup(ask=ask) else 0   # 3 = 程序更新了
    info = check()
    mark_checked()
    for ln in describe(info):
        print(ln)
    if a.check or info.get('error') or (not info['code'] and not info['models']):
        return 0
    if not a.yes:
        try:
            if input('要现在更新吗？[Y/n] ').strip().lower() not in ('', 'y', 'yes', '是', '好'):
                return 0
        except EOFError:
            return 0
    if info['models']:
        update_models(info)
    if info['code']:
        update_code(info)
    return 0


if __name__ == '__main__':
    sys.exit(main())
