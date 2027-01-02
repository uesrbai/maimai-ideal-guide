"""匿名使用统计：用户同意后才收集，默认不收。只用标准库。

收什么（白名单，其余一律丢掉）：
  版本号、操作系统（名称 + 大版本）、界面语言、CPU 核数档位、显卡类型（NVIDIA / AMD / Apple / 无）、
  用了哪个功能（run / web / live / compose / mark / pack / contribute / update / ui）、路线（cpu / gpu / yolo）、
  出了哪些成品、版式是哪个内置版式、成功还是失败（失败在哪一步）、耗时和视频时长 / 分辨率（取整到档位）、
  实时模式的模式和延迟档位，以及一个随机生成的安装编号（只用来算有多少人在用；同意之后才生成）。
不收：视频和画面、文件名和路径、网址、用户名、电脑名、任何账号信息。IP 只在服务器上用来限频，不存。

开关：~/.maiig/config.json 的 telemetry（true / false；没有 = 还没问过）。
  maiig config telemetry on|off|show；网页界面“环境与更新”页；环境变量 MAIIG_TELEMETRY=off 强制关（容器部署用）。
发到哪：和数据包直传同一个服务（contrib_url / CONTRIB_URL）的 /api/t；没设地址就什么都不发，也不问。
发过的内容留一份在 ~/.maiig/telemetry_sent.jsonl（最近 200 条），用户随时能看。
"""
import json, os, platform, sys, threading, time, urllib.request, uuid

BASE = os.path.join(os.path.expanduser('~'), '.maiig')
SENT = os.path.join(BASE, 'telemetry_sent.jsonl')
QUEUE = os.path.join(BASE, 'telemetry_queue.jsonl')
KEEP = 200

FEATURES = ('start', 'run', 'web', 'live', 'compose', 'mark', 'pack', 'contribute', 'update', 'ui', 'model')
ALLOWED = {                                # 事件里允许出现的字段和取值类型
    'backend': str, 'outputs': list, 'layout': str, 'ok': bool, 'failed_step': str, 'elapsed': str,
    'video_len': str, 'short_side': str, 'mode': str, 'delay': str, 'retries': int, 'speed': str, 'gpu': str,
}
BUILTIN_LAYOUTS = None


def _cfg():
    try:
        import updater
        return updater.config()
    except Exception:
        try:
            return json.load(open(os.path.join(BASE, 'config.json'), encoding='utf-8'))
        except Exception:
            return {}


def _set(**kw):
    try:
        import updater
        updater.set_config(**kw)
    except Exception:
        p = os.path.join(BASE, 'config.json')
        try:
            c = json.load(open(p, encoding='utf-8'))
        except Exception:
            c = {}
        c.update(kw); os.makedirs(BASE, exist_ok=True)
        json.dump(c, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def endpoint():
    try:
        import uploader
        url = uploader.endpoint()[0]
    except Exception:
        url = ''
    return (url + '/api/t') if url else ''


def state():
    """True（同意）/ False（不同意或被关掉）/ None（还没问过）。"""
    if os.environ.get('MAIIG_TELEMETRY', '').lower() in ('0', 'off', 'false', 'no'):
        return False
    v = _cfg().get('telemetry')
    return v if isinstance(v, bool) else None


def should_ask():
    return state() is None and bool(endpoint())


def set_enabled(on):
    kw = dict(telemetry=bool(on))
    c = _cfg()
    if on and not c.get('install_id'):
        kw['install_id'] = uuid.uuid4().hex                     # 同意之后才生成
    if not on:
        kw['install_id'] = ''                                   # 关掉就把编号也扔掉（以后再开是新编号）
    _set(**kw)


# ---------------------------------------------------------------- 档位（不发精确值）

def bucket_minutes(sec):
    if sec is None:
        return ''
    m = sec / 60
    for lim, name in ((1, '<1m'), (3, '1-3m'), (5, '3-5m'), (10, '5-10m'), (30, '10-30m'), (60, '30-60m')):
        if m < lim:
            return name
    return '60m+'


def bucket_side(short):
    for lim, name in ((480, '<480'), (700, '480-700'), (1000, '700-1000'), (1500, '1000-1500')):
        if short and short < lim:
            return name
    return '1500+' if short else ''


def bucket_delay(d):
    for lim, name in ((0.5, '<0.5s'), (1.5, '0.5-1.5s'), (3, '1.5-3s'), (10, '3-10s')):
        if d < lim:
            return name
    return '10s+'


def _cores():
    n = os.cpu_count() or 0
    for lim, name in ((3, '1-2'), (5, '3-4'), (9, '5-8'), (17, '9-16')):
        if n < lim:
            return name
    return '17+'


def _gpu():
    try:
        import kpnet
        for name, ok, info in kpnet.gpu_report():
            if ok and name.lower().startswith(('nvidia', 'cuda')):
                return 'nvidia'
            if ok and ('rocm' in name.lower() or 'amd' in name.lower() or 'directml' in name.lower()):
                return 'amd'
            if ok and ('mps' in name.lower() or 'coreml' in name.lower() or 'apple' in name.lower()):
                return 'apple'
    except Exception:
        pass
    return 'apple' if sys.platform == 'darwin' and platform.machine() == 'arm64' else 'none'


def _base():
    try:
        from maimai_rectify import __version__
    except Exception:
        try:
            from __init__ import __version__      # noqa
        except Exception:
            __version__ = '?'
    try:
        import i18n
        lang = i18n.get_lang()
    except Exception:
        lang = ''
    rel = platform.release().split('.')[0] if platform.system() != 'Windows' else platform.release()
    return dict(v=__version__, os=f'{platform.system()} {rel}'[:24], lang=lang, cores=_cores())


def clean(props):
    global BUILTIN_LAYOUTS
    out = {}
    for k, v in (props or {}).items():
        t = ALLOWED.get(k)
        if t is None or v is None:
            continue
        if t is list:
            v = [str(x)[:16] for x in v][:8]
        elif t is str:
            v = str(v)[:24]
        elif not isinstance(v, t):
            continue
        out[k] = v
    if 'layout' in out:                                    # 只认内置版式名，自定义版式的名字可能含个人信息
        if BUILTIN_LAYOUTS is None:
            try:
                import compose
                BUILTIN_LAYOUTS = set(compose.PRESET_INFO)
            except Exception:
                BUILTIN_LAYOUTS = set()
        if out['layout'] not in BUILTIN_LAYOUTS:
            out['layout'] = 'custom'
    return out


# ---------------------------------------------------------------- 发送

def _append(path, obj, keep=KEEP):
    try:
        os.makedirs(BASE, exist_ok=True)
        lines = open(path, encoding='utf-8').read().splitlines() if os.path.exists(path) else []
        lines = (lines + [json.dumps(obj, ensure_ascii=False)])[-keep:]
        open(path, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    except Exception:
        pass


def _post(url, batch, timeout=4):
    req = urllib.request.Request(url, data=json.dumps(dict(events=batch)).encode(), method='POST',
                                 headers={'Content-Type': 'application/json', 'User-Agent': 'maiig-telemetry'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status == 200


_THREADS = []


def _flush(url):
    """把队列里的事件一起发出去；发成功才删队列、记进“已发送”。"""
    try:
        queued = [json.loads(l) for l in open(QUEUE, encoding='utf-8') if l.strip()][-50:]
    except Exception:
        return
    if not queued:
        return
    try:
        ok = _post(url, queued)
    except Exception:
        ok = False
    if ok:
        try:
            os.remove(QUEUE)
        except OSError:
            pass
        for e in queued:
            _append(SENT, e)


def _send(url, ev, wait):
    _append(QUEUE, ev, keep=50)                    # 先落盘：进程马上退出也不丢，下次一起发
    t = threading.Thread(target=_flush, args=(url,), daemon=True)
    t.start()
    _THREADS.append(t)
    if wait:
        t.join(timeout=5)


def _at_exit():
    for t in _THREADS:
        t.join(timeout=1.5)


import atexit                                      # noqa: E402
atexit.register(_at_exit)


def event(name, wait=False, **props):
    """记一个事件。没同意、没设地址、名字不在白名单里时什么都不做。不会抛异常。"""
    try:
        if name not in FEATURES or state() is not True:
            return False
        url = endpoint()
        iid = _cfg().get('install_id')
        if not url or not iid:
            return False
        ev = dict(_base(), id=iid, e=name, t=int(time.time()), p=clean(props))
        _send(url, ev, wait)
        return True
    except Exception:
        return False


def daily_start():
    """每天最多一次“启动”，用来算活跃人数；带上显卡类型。"""
    try:
        if state() is not True:
            return
        day = time.strftime('%Y-%m-%d')
        if _cfg().get('telemetry_day') == day:
            return
        _set(telemetry_day=day)
        event('start', gpu=_gpu())
    except Exception:
        pass


def preview():
    """给用户看的“会发送的内容”样例（不发送）。"""
    ev = dict(_base(), id='（同意后随机生成）', e='run', t=int(time.time()),
              p=clean(dict(backend='cpu', outputs=['stab', 'cabinet'], ok=True, elapsed='10-30m', video_len='1-3m', short_side='700-1000')))
    return json.dumps(ev, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- 终端里问一次

def ask_terminal(log=print, inp=input):
    """在终端里问一次（只在有终端、还没问过、设了地址时）。默认不同意。"""
    if not should_ask() or not sys.stdin or not sys.stdin.isatty():
        return None
    import i18n
    log(i18n.t('tel_ask_title'))
    log(i18n.t('tel_ask_body'))
    try:
        ans = inp(i18n.t('tel_ask_prompt')).strip().lower()
    except (EOFError, KeyboardInterrupt):
        ans = ''
    on = ans in ('y', 'yes', '是', '好', 'はい', '1')
    set_enabled(on)
    log(i18n.t('tel_on' if on else 'tel_off'))
    return on
