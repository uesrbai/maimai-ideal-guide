"""把贡献包 / 分析包直接传到维护者的接收服务（contrib_server.py），不用 GitHub。

地址和口令：~/.maiig/config.json 的 contrib_url / contrib_key（`maiig config contrib-url ...` 设置），
没设就用 maimai_rectify.CONTRIB_URL / CONTRIB_KEY（维护者部署好服务后写进去，随更新发给所有人）。
只用标准库。上传前一定要用户确认（包里有视频画面）。
"""
import json, os, urllib.parse, urllib.request


def endpoint():
    try:
        import updater
        cfg = updater.config()
    except Exception:
        cfg = {}
    try:
        from maimai_rectify import CONTRIB_URL, CONTRIB_KEY
    except Exception:
        CONTRIB_URL, CONTRIB_KEY = '', ''
    url = (cfg.get('contrib_url') or CONTRIB_URL or '').rstrip('/')
    key = cfg.get('contrib_key') or CONTRIB_KEY or ''
    return url, key


def available():
    return bool(endpoint()[0])


def upload(path, kind='contrib', log=print, timeout=600):
    """上传一个 zip，返回服务端的回应 dict（含 id、status）。"""
    url, key = endpoint()
    if not url:
        raise RuntimeError('还没有设置接收服务的地址（maiig config contrib-url https://…）')
    try:
        from maimai_rectify import __version__
    except Exception:
        __version__ = '?'
    size = os.path.getsize(path)
    q = urllib.parse.urlencode(dict(kind=kind, name=os.path.basename(path)))
    req = urllib.request.Request(f'{url}/api/upload?{q}', data=open(path, 'rb'), method='POST',
                                 headers={'Content-Type': 'application/zip', 'Content-Length': str(size),
                                          'X-Maiig-Key': key, 'X-Maiig-Version': __version__, 'User-Agent': 'maiig'})
    log(f'上传 {os.path.basename(path)}（{size / 1e6:.1f} MB）到 {url} …')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get('error', '')
        except Exception:
            msg = ''
        raise RuntimeError(f'上传失败（{e.code}）{msg}')
    log(f'已上传，编号 {res.get("id")}' + ('（之前传过同一个包）' if res.get('duplicate') else ''))
    return res
