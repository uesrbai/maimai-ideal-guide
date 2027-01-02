"""maiig 网页界面（本机服务）。终端界面（tui.py）照常保留，两个都能用。

  maiig web [--host 127.0.0.1] [--port 8765] [--out-base ./maiig_out] [--token 口令] [--no-browser]

- 启动后打印访问地址和端口，一直运行，直到按 Ctrl+C 或在网页里点“停止服务”。
- 只给本机用（--host 127.0.0.1，默认）不需要口令；要给局域网、frp、反向代理 / 域名访问时用 --host 0.0.0.0，
  这时必须带访问口令（不给就随机生成并打印）：第一次打开带 ?token=口令 的链接，之后浏览器记住。
- 页面只用相对地址，挂在反向代理的任何路径下都能用。
- 处理排队进行（同一时间一个），处理中可以随时看进度、日志，打开画面框定位器标点。
只用 Python 标准库。
"""
import argparse, collections, hashlib, html, json, os, re, secrets, shutil, socket, sys, threading, time, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
STATIC = os.path.join(HERE, 'web')
from pickers import VIDEO_EXT, IMG_EXT
MIME = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
        '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg', '.json': 'application/json',
        '.mp4': 'video/mp4', '.zip': 'application/zip', '.txt': 'text/plain; charset=utf-8', '.csv': 'text/plain; charset=utf-8'}


def safe_name(stem):
    return ''.join(ch if (ch.isalnum() or ch in ' ._-') else '_' for ch in stem).strip() or 'video'


# ---------------------------------------------------------------- 任务

def layout_from(data):
    """网页“版式与蒙版”页的设置 -> 版式 dict：预设为底，叠加画布、主画面、焦点形状、区域外处理。"""
    import compose as cp
    L, _ = cp.load_layout(data.get('preset') or 'landscape_blur')
    cv = data.get('canvas') or ''
    if cv:
        w, h = (int(x) for x in cv.split('x'))
        L['canvas'] = {'width': w, 'height': h}
        L['main']['fit'] = 'width' if h > w else 'height'
    if data.get('main'):
        L['main']['layer'] = data['main']
    for k in ('x', 'y', 'scale'):                     # 画面中心和大小（拖动 / 滑块）
        if (data.get('pos') or {}).get(k) is not None:
            L['main'][k] = float(data['pos'][k])
    bg = data.get('background') or {}
    if bg.get('image'):
        if not os.path.isfile(bg['image']):
            raise FileNotFoundError(f'找不到背景图：{bg["image"]}')
        L['background'] = dict(L['background'], type='image', image=bg['image'])
    if data.get('shape'):
        L['focus']['shape'] = data['shape']
    o = L['focus']['outside']
    for k in ('blur', 'dim', 'desaturate', 'tint_alpha'):
        if (data.get('outside') or {}).get(k) is not None:
            o[k] = float(data['outside'][k])
    if (data.get('outside') or {}).get('tint'):
        o['tint'] = data['outside']['tint']
    if isinstance(data.get('components'), list):      # 组件素材：页面上编辑过就整体替换预设里的叠加层
        ovs = []
        for c in data['components']:
            t = c.get('type')
            if t not in ('pip', 'media', 'image', 'text', 'template'):
                continue
            if t in ('image', 'template') and not os.path.isfile(c.get('path') or ''):
                raise FileNotFoundError(f'找不到图片：{c.get("path")}')
            if t == 'media' and c.get('path') and not os.path.isfile(c['path']):
                raise FileNotFoundError(f'找不到素材：{c["path"]}')
            ov = {k: v for k, v in c.items() if k in ('type', 'layer', 'slot', 'path', 'text', 'color', 'stroke', 'shape', 'border',
                                                     'border_color', 'frame', 'default', 'offset')}
            for k in ('x', 'y', 'size', 'width', 'offset', 'border'):
                if c.get(k) not in (None, ''):
                    ov[k] = float(c[k])
            if t == 'pip' and c.get('frame') and not os.path.isfile(c['frame']):
                raise FileNotFoundError(f'找不到框图：{c["frame"]}')
            ovs.append(ov)
        L['overlays'] = ovs
    elif data.get('pip') is False:
        L['overlays'] = [ov for ov in L.get('overlays', []) if ov.get('type') != 'pip']
    return L


def default_base():
    """成品默认放在用户自己的“视频”文件夹里（Mac：影片），不跟着命令行当前目录走
    （管理员 PowerShell 的当前目录是 C:\\Windows\\System32，不能往那里写成品）。"""
    home = os.path.expanduser('~')
    for d in ('Videos', 'Movies', '视频', '影片'):
        if os.path.isdir(os.path.join(home, d)):
            return os.path.join(home, d, 'maiig_out')
    return os.path.join(home, 'maiig_out')


class Job:
    def __init__(self, jid, video, out, modes, backend, song, force):
        self.id, self.video, self.out = jid, video, out
        self.modes, self.backend, self.song, self.force = modes, backend, song, force
        self.state = 'queued'                      # queued / running / done / failed / stopped
        self.steps = collections.OrderedDict()     # key -> dict(title, desc, state, info)
        self.total = ''
        self.log = collections.deque(maxlen=800)
        self.created = time.time(); self.started = self.ended = None
        self.procs = []
        self.results = {}
        self.marker = None
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.comp = dict(state='', msg='', file='')   # 版式合成（网页“版式与蒙版”页）：'' / running / done / failed

    def summary(self):
        done = sum(1 for s in self.steps.values() if s['state'] in ('done', 'skip', 'fallback'))
        return dict(id=self.id, video=os.path.basename(self.video), video_path=self.video, out=self.out, state=self.state,
                    modes=self.modes, backend=self.backend, total=self.total, steps_done=done, steps_all=len(self.steps),
                    created=self.created, started=self.started, ended=self.ended, comp=self.comp)


class Manager:
    def __init__(self, out_base):
        self.out_base = os.path.abspath(out_base)
        os.makedirs(self.out_base, exist_ok=True)
        self.jobs = collections.OrderedDict()
        self.queue = []
        self.cv = threading.Condition()
        self.scan()
        threading.Thread(target=self.worker, daemon=True).start()

    def scan(self):
        """输出目录里以前跑过的（有 work/state.json）当作历史任务列出来。"""
        for d in sorted(os.listdir(self.out_base)):
            p = os.path.join(self.out_base, d)
            st = os.path.join(p, 'work', 'state.json')
            if d.startswith('_') or not os.path.exists(st) or d in self.jobs:
                continue
            try:
                s = json.load(open(st, encoding='utf-8'))
            except Exception:
                continue
            j = Job(d, s.get('video', ''), p, s.get('modes', []), s.get('backend', 'cpu'), True, False)
            fails = [k for k, v in s.get('steps', {}).items() if v == 'fail']
            j.state = 'failed' if fails else ('done' if 'seconds' in s else 'stopped')
            j.created = j.ended = os.path.getmtime(st)
            for k, v in s.get('steps', {}).items():
                j.steps[k] = dict(title=k, desc='', state=v, info='')
            j.results = outputs_of(p)
            self.jobs[d] = j

    def submit(self, video, modes, backend, song, force, out=None):
        import fetch
        url = video if fetch.is_url(video) else None
        if url:                                    # 网络链接：先排队，轮到时先下载（下载进度在“下载网络视频”这一步）
            u = urllib.parse.urlparse(url)
            tail = [x for x in u.path.split('/') if x][-1:] or [u.netloc]
            q = urllib.parse.parse_qs(u.query).get('v', [''])[0]
            stem = safe_name(os.path.splitext(q or tail[0])[0])[:60] or 'web_video'
            video = os.path.join(self.out_base, '_downloads', stem + '.pending')     # 下到这次服务的成品目录里
        else:
            stem = safe_name(os.path.splitext(os.path.basename(video))[0])
        jid = os.path.basename(out) if out else stem
        out = out or os.path.join(self.out_base, stem)
        with self.cv:
            j = self.jobs.get(jid)
            if j and j.state in ('queued', 'running'):
                raise ValueError('这个视频已经在处理队列里了')
            j = Job(jid, os.path.abspath(video), os.path.abspath(out), modes, backend, song, force)
            j.url = url
            import pipeline as pl
            if url:
                import i18n
                j.steps['download'] = dict(title=i18n.t('dl_title'), desc=i18n.t('dl_desc'), state='wait', info='')
            for k, t in pl.step_list(modes, None, pl.resolve_backend(backend)[0]):
                j.steps[k] = dict(title=t, desc=pl.DESC.get(k, ''), state='wait', info='')
            self.jobs.pop(jid, None)
            self.jobs[jid] = j
            self.queue.append(j)
            self.cv.notify_all()
        return j

    def worker(self):
        import pipeline as pl
        while True:
            with self.cv:
                while not self.queue:
                    self.cv.wait()
                j = self.queue.pop(0)
            if j.state == 'stopped':
                continue
            j.state, j.started = 'running', time.time()

            def on_step(k, st, info, j=j):
                with j.lock:
                    if k == '__total__':
                        j.total = info or ''
                        return
                    s = j.steps.setdefault(k, dict(title=k, desc=pl.DESC.get(k, ''), state='wait', info=''))
                    if st == 'estimate':
                        s['info'] = '预计 ' + (info or '')
                    elif st == 'progress':
                        s['info'] = info or ''
                    else:
                        s['state'], s['info'] = st, info or ''

            def log(line, j=j):
                j.log.append(line)
            try:
                if getattr(j, 'url', None) and not os.path.isfile(j.video):
                    import fetch
                    on_step('download', 'run', '')
                    prog = pl.Progress()

                    def dlog(line, j=j):
                        rest = prog.feed(line)
                        if prog.parts:
                            on_step('download', 'progress', f'{round(100 * prog.frac())}%')
                        if rest:
                            j.log.append(rest)
                    j.video = fetch.download(j.url, os.path.join(self.out_base, '_downloads'), log=dlog)
                    on_step('download', 'done', os.path.basename(j.video))
                ok, res = pl.run(j.video, j.out, j.modes, force=j.force, log=log, on_step=on_step,
                                 proc_holder=j.procs, backend=j.backend, song_screen=j.song, cancel=j.cancel)
            except Exception as e:
                ok, res = False, {}
                j.log.append(f'[出错] {e}')
            j.ended = time.time()
            j.results = outputs_of(j.out)
            if j.state != 'stopped':
                j.state = 'done' if ok else 'failed'
            took = pl.fmt_dur(j.ended - j.started)
            j.total = {'done': f'完成，用时 {took}', 'failed': f'失败（用时 {took}），看日志里的 [失败] 一行',
                       'stopped': f'已停止（用时 {took}），再开始会接着做'}[j.state]

    def stop(self, j):
        with self.cv:
            if j in self.queue:
                self.queue.remove(j)
        j.state = 'stopped'
        j.cancel.set()
        for p in list(j.procs):
            try:
                if p.poll() is None:
                    p.terminate()
            except Exception:
                pass
        j.log.append('[停止] 已停止；再开始会从没完成的步骤接着做')


def outputs_of(out):
    res = {}
    for m, f in (('stab', 'stabilized.mp4'), ('cabinet', 'rectified.mp4'), ('screen', 'rectified.mp4'), ('compose', 'composed.mp4')):
        d = os.path.join(out, m)
        if os.path.exists(os.path.join(d, f)):
            res[m] = dict(main=f'{m}/{f}', compare=f'{m}/compare.mp4' if os.path.exists(os.path.join(d, 'compare.mp4')) else None)
    return res


# ---------------------------------------------------------------- HTTP

class App:
    def __init__(self, out_base, token, local_only):
        self.mgr = Manager(out_base)
        self.token, self.local_only = token, local_only
        self.server = None
        self.update_info = None
        threading.Thread(target=self._check_update, daemon=True).start()

    def _check_update(self):
        try:
            import updater
            if updater.config()['auto_update'] != 'off':
                self.update_info = updater.check(timeout=6)
        except Exception:
            pass

    def info(self):
        import parallel
        try:
            import kpnet as kn
            gpu = [dict(name=n, ok=o, info=str(i)) for n, o, i in kn.gpu_report()]
        except Exception:
            gpu = []
        try:
            from maimai_rectify import __version__, REPO_URL
        except Exception:
            __version__, REPO_URL = '?', 'https://github.com/uesrbai/maimai-ideal-guide'
        upd = self.update_info or {}
        import updater
        import i18n
        try:
            import updater
            vs = updater.version_string()
            newv = (upd.get('code') or {}).get('version')
        except Exception:
            vs, newv = f'v{__version__}', None
        return dict(lang=i18n.get_lang(), langs=i18n.LANGS, version=__version__, version_str=vs, new_version=newv, repo=REPO_URL, cores=parallel.jobs(), gpu=gpu, out_base=self.mgr.out_base,
                    local=self.local_only, update=updater.describe(upd) if (upd.get('code') or upd.get('models')) else [],
                    home=os.path.expanduser('~'), telemetry=self._tel())

    def _tel(self):
        try:
            import telemetry as tel
            return dict(state=tel.state(), ask=tel.should_ask(), url=tel.endpoint(), preview=tel.preview())
        except Exception:
            return dict(state=False, ask=False, url='', preview='')


class Handler(BaseHTTPRequestHandler):
    app = None
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    # ---- 工具
    def _send(self, code, body=b'', ctype='application/json; charset=utf-8', headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _err(self, code, msg):
        return self._send(code, dict(error=msg))

    def _json(self):
        n = int(self.headers.get('Content-Length', 0) or 0)
        return json.loads(self.rfile.read(n) or b'{}') if n else {}

    def _authed(self, q):
        tok = self.app.token
        if not tok:
            return True
        c = self.headers.get('Cookie', '')
        m = re.search(r'maiig_token=([^;\s]+)', c)
        given = (q.get('token', [None])[0]) or (m.group(1) if m else None) or self.headers.get('X-Maiig-Token')
        return given is not None and secrets.compare_digest(given, tok)

    def _file(self, path, ctype=None):
        """支持 Range 的文件下载（视频拖动进度条要用）。"""
        if not os.path.isfile(path):
            return self._err(404, '文件不存在')
        size = os.path.getsize(path)
        ctype = ctype or MIME.get(os.path.splitext(path)[1].lower(), 'application/octet-stream')
        rng = self.headers.get('Range')
        start, end = 0, size - 1
        if rng and rng.startswith('bytes='):
            a, b = rng[6:].split(',')[0].split('-')
            start = int(a) if a else max(0, size - int(b))
            end = int(b) if (a and b) else size - 1
        end = min(end, size - 1)
        length = max(0, end - start + 1)
        self.send_response(206 if rng else 200)
        self.send_header('Content-Type', ctype)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(length))
        if rng:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        if self.command == 'HEAD':
            return
        with open(path, 'rb') as f:
            f.seek(start)
            left = length
            while left > 0:
                b = f.read(min(1 << 20, left))
                if not b:
                    break
                try:
                    self.wfile.write(b)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(b)

    def _job(self, jid):
        return self.app.mgr.jobs.get(urllib.parse.unquote(jid))

    # ---- 路由
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        path = u.path
        if not self._authed(q):
            return self._send(401, LOGIN_PAGE, 'text/html; charset=utf-8')
        extra = {}
        if 'token' in q and self.app.token:          # 第一次带口令进来：记到 cookie，再去掉地址里的口令
            extra['Set-Cookie'] = f'maiig_token={self.app.token}; Path=/; Max-Age=31536000; SameSite=Lax; HttpOnly'
        if path in ('/', '/index.html') or path.endswith('/index.html') or path == '':
            return self._send(200, open(os.path.join(STATIC, 'index.html'), 'rb').read(), MIME['.html'], extra)
        if path.startswith('/static/'):
            p = os.path.normpath(os.path.join(STATIC, path[len('/static/'):]))
            if not p.startswith(STATIC):
                return self._err(403, '不允许')
            return self._file(p)
        if path == '/api/layouts':
            import compose as cp
            return self._send(200, dict(slots=cp.SLOTS, presets=[dict(key=k, title=cp.preset_title(k), desc=cp.preset_desc(k),
                                                                       layout=cp.load_layout(k)[0]) for k in cp.presets()]))
        m = re.match(r'^/api/jobs/([^/]+)/layers$', path)
        if m:
            j = self._job(m.group(1))
            if not j:
                return self._err(404, '没有这个任务')
            import compose as cp
            return self._send(200, dict(layers=cp.available_layers(j.out)))
        if path == '/api/info':
            return self._send(200, self.app.info())
        if path == '/api/jobs':
            return self._send(200, [j.summary() for j in reversed(self.app.mgr.jobs.values())])
        m = re.match(r'^/api/jobs/([^/]+)$', path)
        if m:
            j = self._job(m.group(1))
            if not j:
                return self._err(404, '没有这个任务')
            with j.lock:
                d = j.summary()
                import i18n
                d['steps'] = [dict(v, key=k, title=i18n.step_title(k, v['title']), desc=i18n.step_desc(k) or v.get('desc', ''))
                              for k, v in j.steps.items()]
                n = int(q.get('log', ['200'])[0])
                d['log'] = list(j.log)[-n:]
                d['results'] = j.results or outputs_of(j.out)
                d['live'] = os.path.exists(os.path.join(j.out, 'work', 'preview.on'))
                pj = os.path.join(j.out, 'work', 'preview.jpg')
                d['live_t'] = os.path.getmtime(pj) if os.path.exists(pj) else 0
                d['marks'] = os.path.exists(os.path.join(j.out, 'marks', 'marks.json'))
            return self._send(200, d)
        m = re.match(r'^/api/jobs/([^/]+)/file$', path)
        if m:
            j = self._job(m.group(1))
            rel = q.get('p', [''])[0]
            if not j or not rel:
                return self._err(404, '没有这个文件')
            p = os.path.normpath(os.path.join(j.out, rel))
            if not p.startswith(os.path.normpath(j.out) + os.sep):
                return self._err(403, '不允许')
            return self._file(p)
        if path == '/api/browse':
            return self._browse(q.get('dir', [''])[0], q.get('kind', [''])[0])
        m = re.match(r'^/mark/([^/]+)/(.*)$', path)
        if m:
            return self._mark_get(m.group(1), m.group(2))
        return self._err(404, '没有这个页面')

    def _layout(self, j, act, data):
        """版式与蒙版：预设 + 页面上的改动 -> 预览一帧（同步）或合成整段（后台）。"""
        import compose as cp
        try:
            L = layout_from(data)
        except Exception as e:
            return self._err(400, str(e))
        media = {k: v for k, v in (data.get('media') or {}).items() if v}
        for v in media.values():
            if not os.path.isfile(v) and not __import__('fetch').is_url(v):
                return self._err(400, f'找不到素材文件：{v}')
        if act == 'preview':
            try:
                key = data.get('tag') or 'web'
                p = cp.preview(j.out, L, data.get('frame'), os.path.join(j.out, 'compose', f'preview_{key}.png'),
                               log=j.log.append, media=media)
            except Exception as e:
                return self._err(400, str(e))
            return self._send(200, dict(ok=True, file=os.path.relpath(p, j.out), t=time.time()))
        if j.comp.get('state') == 'running':
            return self._err(409, '正在合成')
        j.comp = dict(state='running', msg='', file='')

        def run():
            try:
                os.makedirs(os.path.join(j.out, 'compose'), exist_ok=True)
                json.dump(L, open(os.path.join(j.out, 'compose', 'web_layout.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
                p = cp.compose(j.out, L, log=lambda s: (j.log.append(s), j.comp.__setitem__('msg', s)), media=media)
                j.comp = dict(state='done', msg='', file=os.path.relpath(p, j.out))
                j.results = outputs_of(j.out)
            except Exception as e:
                j.comp = dict(state='failed', msg=str(e), file='')
        threading.Thread(target=run, daemon=True).start()
        return self._send(200, dict(ok=True))

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        path = u.path
        if not self._authed(q):
            return self._err(401, '需要访问口令')
        if path == '/api/upload':
            return self._upload(q.get('name', ['video.mp4'])[0])
        try:
            data = self._json()
        except Exception:
            return self._err(400, '请求格式不对')
        if path == '/api/plan':
            import pipeline as pl
            v = data.get('video', '')
            import fetch
            if fetch.is_url(v):
                import pipeline as pl, i18n
                steps = [dict(key='download', title=i18n.t('dl_title'), desc=i18n.t('dl_desc'), est=None)] + \
                        [dict(key=k, title=t, desc=pl.DESC.get(k, ''), est=None) for k, t in
                         pl.step_list(data.get('modes') or ['stab'], None, pl.resolve_backend(data.get('backend'))[0])]
                return self._send(200, dict(total=0, total_text='', note=i18n.t('dl_note'), steps=steps, frames=0, url=True))
            if not os.path.isfile(v):
                return self._err(400, '找不到这个视频文件')
            out = os.path.join(self.app.mgr.out_base, safe_name(os.path.splitext(os.path.basename(v))[0]))
            est, total, note = pl.plan(v, out, data.get('modes') or ['stab'], data.get('backend'), data.get('song', True))
            import pipeline as pl2
            steps = [dict(key=k, title=t, desc=pl2.DESC.get(k, ''), est=est.get(k)) for k, t in
                     pl2.step_list(data.get('modes') or ['stab'], None, pl2.resolve_backend(data.get('backend'))[0])]
            return self._send(200, dict(total=total, total_text=pl.fmt_dur(total), note=note, steps=steps,
                                        frames=pl.video_frames(v)))
        if path == '/api/jobs':
            v = data.get('video', '')
            if not os.path.isfile(v) and not __import__('fetch').is_url(v):
                return self._err(400, '找不到这个视频文件')
            try:
                j = self.app.mgr.submit(v, data.get('modes') or ['stab'], data.get('backend'), data.get('song', True),
                                        bool(data.get('force')))
            except ValueError as e:
                return self._err(409, str(e))
            return self._send(200, j.summary())
        m = re.match(r'^/api/jobs/([^/]+)/layout/(preview|compose)$', path)
        if m:
            j = self._job(m.group(1))
            if not j:
                return self._err(404, '没有这个任务')
            return self._layout(j, m.group(2), data)
        m = re.match(r'^/api/jobs/([^/]+)/live$', path)
        if m:                                          # 显示处理画面：开 / 关（默认关）
            j = self._job(m.group(1))
            if not j:
                return self._err(404, '没有这个任务')
            import livepreview
            w = os.path.join(j.out, 'work'); os.makedirs(w, exist_ok=True)
            f = livepreview.flag_path(w)
            if data.get('on'):
                open(f, 'w').close()
            elif os.path.exists(f):
                os.remove(f)
            return self._send(200, dict(on=os.path.exists(f)))
        m = re.match(r'^/api/jobs/([^/]+)/(stop|restart|open|pack|contribute)$', path)
        if m:
            j = self._job(m.group(1))
            if not j:
                return self._err(404, '没有这个任务')
            act = m.group(2)
            if act == 'stop':
                self.app.mgr.stop(j)
                return self._send(200, dict(ok=True))
            if act == 'restart':
                try:
                    j2 = self.app.mgr.submit(j.video, j.modes, j.backend, j.song, False, j.out)
                except ValueError as e:
                    return self._err(409, str(e))
                return self._send(200, j2.summary())
            if act == 'open':
                if not self.app.local_only:
                    return self._err(400, '远程访问时不能打开服务器上的文件夹')
                from tui import open_path
                return self._send(200, dict(ok=open_path(j.out)))
            if act in ('pack', 'contribute'):
                try:
                    if act == 'pack':
                        import marker
                        p = marker.pack(j.out, video=j.video, log=j.log.append)
                    else:
                        import kp_data
                        p = kp_data.contribution_pack(j.out, log=j.log.append)
                except Exception as e:
                    return self._err(500, f'失败：{e}')
                import uploader
                return self._send(200, dict(ok=True, file=os.path.relpath(p, j.out), can_upload=uploader.available()))
        m = re.match(r'^/api/jobs/([^/]+)/upload$', path)
        if m:                                          # 把刚生成的包直接传给维护者（页面上已经让用户确认过）
            j = self._job(m.group(1))
            if not j:
                return self._err(404, '没有这个任务')
            rel = data.get('file', '')
            p = os.path.normpath(os.path.join(j.out, rel))
            if not p.startswith(os.path.abspath(j.out) + os.sep) or not p.endswith('.zip') or not os.path.isfile(p):
                return self._err(400, '找不到这个包')
            import uploader
            try:
                res = uploader.upload(p, 'analysis' if data.get('kind') == 'pack' else 'contrib', log=j.log.append)
            except Exception as e:
                return self._err(502, str(e))
            return self._send(200, res)
        if path == '/api/pick':                        # 本机打开时：调起系统的选文件窗口
            if not self.app.local_only or self.client_address[0] not in ('127.0.0.1', '::1'):
                return self._err(400, 'remote')
            import pickers
            try:
                p = pickers.pick_file(data.get('kind') or 'video', data.get('title') or 'maiig', data.get('dir'))
            except pickers.Unavailable as e:
                return self._err(501, str(e))
            return self._send(200, dict(path=p))
        if path == '/api/lang':
            import i18n
            try:
                i18n.set_lang(data.get('lang', ''))
            except ValueError:
                return self._err(400, 'zh / ja / en')
            return self._send(200, dict(ok=True, lang=i18n.get_lang()))
        if path == '/api/telemetry':
            import telemetry as tel
            tel.set_enabled(bool(data.get('on')))
            return self._send(200, self.app._tel())
        if path == '/api/update':
            return self._update()
        if path == '/api/shutdown':
            threading.Thread(target=self.app.server.shutdown, daemon=True).start()
            return self._send(200, dict(ok=True))
        m = re.match(r'^/mark/([^/]+)/(.*)$', path)
        if m:
            return self._mark_post(m.group(1), m.group(2), data)
        return self._err(404, '没有这个接口')

    # ---- 具体功能
    def _browse(self, d, kind=''):
        if not self.app.local_only and not self.app.token:
            return self._err(403, '不允许')
        d = os.path.abspath(os.path.expanduser(d or self.app.mgr.out_base))
        if not os.path.isdir(d):
            return self._err(404, '文件夹不存在')
        dirs, files = [], []
        try:
            for e in sorted(os.scandir(d), key=lambda e: e.name.lower()):
                if e.name.startswith('.'):
                    continue
                if e.is_dir():
                    dirs.append(e.name)
                elif e.name.lower().endswith(VIDEO_EXT + (IMG_EXT if kind == 'media' else ())):
                    files.append(dict(name=e.name, size=e.stat().st_size))
        except PermissionError:
            return self._err(403, '没有权限读这个文件夹')
        roots = []
        if os.name == 'nt':
            import string
            roots = [f'{c}:\\' for c in string.ascii_uppercase if os.path.exists(f'{c}:\\')]
        return self._send(200, dict(dir=d, parent=os.path.dirname(d) if os.path.dirname(d) != d else None,
                                    dirs=dirs, files=files, roots=roots))

    def _upload(self, name):
        """浏览器上传视频（远程用时）：请求体就是文件内容，边收边写。"""
        name = safe_name(os.path.basename(name))
        if not name.lower().endswith(VIDEO_EXT + IMG_EXT):
            return self._err(400, '只能上传视频或图片')
        n = int(self.headers.get('Content-Length', 0) or 0)
        if n <= 0:
            return self._err(400, '空文件')
        d = os.path.join(self.app.mgr.out_base, '_uploads')
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        left = n
        with open(p + '.part', 'wb') as f:
            while left > 0:
                b = self.rfile.read(min(1 << 20, left))
                if not b:
                    break
                f.write(b)
                left -= len(b)
        if left:
            os.remove(p + '.part')
            return self._err(400, '上传中断')
        os.replace(p + '.part', p)
        return self._send(200, dict(ok=True, path=p))

    def _update(self):
        import updater
        info = updater.check(timeout=8)
        msgs = []
        if info.get('models'):
            updater.update_models(info, msgs.append)
        if info.get('code'):
            updater.update_code(info, msgs.append)
        self.app.update_info = None
        return self._send(200, dict(ok=True, log=msgs or ['已是最新']))

    def _marker_ctx(self, j):
        if j.marker is None:
            import marker
            j.marker = marker.make_context(j.video, j.out, log=j.log.append)
        return j.marker

    def _mark_get(self, jid, rest):
        import marker
        j = self._job(jid)
        if not j or not os.path.isfile(j.video):
            return self._err(404, '没有这个任务或视频已不在')
        if rest in ('', 'index.html'):
            return self._send(200, open(marker.PAGE, 'rb').read(), MIME['.html'])
        c = self._marker_ctx(j)
        if rest == 'info':
            return self._send(200, marker.info_payload(c))
        if rest == 'marks':
            return self._send(200, marker.marks_payload(c))
        if rest.startswith('video'):
            return self._file(c['play'], 'video/mp4')
        return self._err(404, '没有这个页面')

    def _mark_post(self, jid, rest, data):
        import marker
        j = self._job(jid)
        if not j:
            return self._err(404, '没有这个任务')
        c = self._marker_ctx(j)
        if rest == 'fit':
            return self._send(200, dict(ellipse=marker.fit_ellipse(data.get('points', []))))
        if rest == 'marks':
            return self._send(200, marker.save_marks(c, data))
        return self._err(404, '没有这个接口')


LOGIN_PAGE = """<!doctype html><meta charset="utf-8"><title>maiig</title>
<body style="font-family:system-ui,sans-serif;max-width:420px;margin:15vh auto;color:#212529">
<h1 style="font-size:20px">maiig 需要访问口令</h1>
<p>这个服务开放给了局域网或外网，打开时要带上启动时打印的口令。</p>
<form method="get"><input name="token" placeholder="访问口令" style="width:100%;padding:8px;font-size:16px;border:1px solid #ced4da;border-radius:4px">
<button style="margin-top:12px;padding:8px 18px;background:#fcc419;color:#2b1d00;border:1px solid #fab005;border-radius:4px;font-size:15px">进入</button></form></body>"""


def lan_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return sorted(i for i in ips if not i.startswith('127.'))


def serve(host='127.0.0.1', port=8765, out_base='maiig_out', token=None, open_browser=True, log=print):
    local_only = host in ('127.0.0.1', 'localhost', '::1')
    if not local_only and not token:
        token = secrets.token_urlsafe(12)
    app = App(out_base, token, local_only)
    Handler.app = app
    srv = None
    for p in range(port, port + 30):
        try:
            srv = ThreadingHTTPServer((host, p), Handler)
            port = p
            break
        except OSError:
            continue
    if srv is None:
        raise RuntimeError(f'端口 {port} 起的 30 个都被占用了')
    srv.daemon_threads = True
    app.server = srv
    q = f'?token={token}' if token else ''
    log('maiig 网页界面已启动（一直运行，按 Ctrl+C 或在网页里点“停止服务”结束）')
    log(f'  本机：  http://127.0.0.1:{port}/{q}')
    if not local_only:
        for ip in lan_ips():
            log(f'  局域网：http://{ip}:{port}/{q}')
        log(f'  frp / 反向代理：把本地端口 {port} 映射出去，用域名访问时同样带上 ?token={token}（第一次带上，之后浏览器记住）')
        log(f'  访问口令：{token}（只给信任的人）')
    else:
        log('  只有这台电脑能打开。要给手机、局域网或 frp / 域名访问：maiig web --host 0.0.0.0')
    log(f'  成品保存在：{app.mgr.out_base}')
    if open_browser:
        import browsers
        browsers.choose_and_open(f'http://127.0.0.1:{port}/{q}', log=log)      # 每次都问用哪个浏览器
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for j in app.mgr.jobs.values():
            if j.state in ('running', 'queued'):
                app.mgr.stop(j)
        srv.server_close()
        log('maiig 网页界面已停止')


def main(argv=None):
    ap = argparse.ArgumentParser(description='maiig 网页界面')
    ap.add_argument('--host', default='127.0.0.1', help='127.0.0.1 = 只给本机；0.0.0.0 = 局域网 / frp / 域名（需要口令）')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--out-base', default=default_base(), help='成品保存在哪')
    ap.add_argument('--token', default=None, help='访问口令（--host 0.0.0.0 时不给就随机生成）')
    ap.add_argument('--no-browser', action='store_true')
    a = ap.parse_args(argv)
    serve(a.host, a.port, a.out_base, a.token, not a.no_browser)


if __name__ == '__main__':
    main()
