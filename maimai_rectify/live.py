"""实时模式（测试版）：maiig live 输入 [选项]

输入：视频文件、网络流（rtmp/srt/http…），或摄像头 / 采集卡（--device dshow|avfoundation|v4l2，输入写 ffmpeg 的设备名）。
一个 ffmpeg 负责解码：画面经管道交给我们，声音经本机 TCP 交给我们。两者进同一个缓冲，延迟 --delay 秒后一起交给输出的 ffmpeg，
所以整体晚 delay 秒（再加一两帧的处理），声音和画面晚同样多，不会错开。

模式（--mode）：
  stab     只防抖：用背景量相机的晃动并平滑掉（不需要模型）
  screen / buttons / cabinet   回正：mvnet 找判定点 → 以背景量出的相机运动为参照做稳健平滑 → 一次透视变换
延迟越长，平滑能看到的“未来”越多，越稳：约 0.2 秒只能看过去（有一点跟随感），2 秒左右接近离线出片，5 秒以上还能把挡手、糊掉的几秒补好。
不可靠的帧用前后帧补；长时间找不到机台时淡出到原画面（不黑屏）。这些地方会记进 live_events.jsonl，也可以 --mark 在角上标出来。

输出（--out）：默认 udp://127.0.0.1:23000（OBS 里加“媒体源”，取消“本地文件”，输入这个地址，格式 mpegts）；
也可以是 srt:// / rtmp://（推流）或一个 .mp4 / .mkv 文件。
"""
import argparse, json, os, queue, socket, subprocess, sys, threading, time
from collections import deque
import numpy as np
import cv2

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import i18n
except ImportError:                                   # pragma: no cover
    from maimai_rectify import i18n

SR, CH = 48000, 2
ANG = np.deg2rad(22.5 + 45 * np.arange(8))
U = np.stack([np.sin(ANG), -np.cos(ANG)], 1)
DOTS, KEYS = U * 1.0, U * 1.33
ANCH = np.float64([[-1.2, -1.2], [1.2, -1.2], [1.2, 1.2], [-1.2, 1.2]])
VIEWS = {'screen': (-1.2, 1.2, -1.2, 1.2), 'buttons': (-1.62, 1.62, -1.62, 1.62), 'cabinet': (-2.4, 2.4, -2.5, 2.5)}
SONG_RECT = np.float64([[-1.7, -3.05], [1.7, -3.05], [1.7, -1.9], [-1.7, -1.9]])
KLT_W = 480                                            # 量相机运动时缩到这个宽度
SIG_POSE, SIG_STAB = 12.0, 15.0                        # 平滑的高斯 σ（帧）
HOLD_S, FALLBACK_S = 2.0, 2.0                          # 找不到机台：先保持这么久，再淡出到原画面


def default_model():
    for p in (os.environ.get('MAIIG_MVNET'), os.path.expanduser('~/.maiig/models/mvnet.onnx'),
              os.path.join(HERE, 'assets', 'mvnet.onnx')):
        if p and os.path.exists(p):
            return p
    return None


# ---------------------------------------------------------------- 输入 / 输出

def probe(inp, fmt=None, extra=()):
    cmd = ['ffprobe', '-v', 'error'] + (['-f', fmt] if fmt else []) + list(extra) + ['-i', inp, '-show_entries',
          'stream=codec_type,width,height,avg_frame_rate,r_frame_rate', '-of', 'json']
    try:
        d = json.loads(subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout or '{}')
    except Exception:
        d = {}
    w = h = 0; fps = 30.0; audio = False
    for s in d.get('streams', []):
        if s.get('codec_type') == 'video' and not w:
            w, h = int(s.get('width') or 0), int(s.get('height') or 0)
            for k in ('avg_frame_rate', 'r_frame_rate'):
                try:
                    a, b = (s.get(k) or '0/0').split('/')
                    if float(b) > 0 and 5 < float(a) / float(b) < 121:
                        fps = float(a) / float(b); break
                except ValueError:
                    pass
        if s.get('codec_type') == 'audio':
            audio = True
    return w, h, fps, audio


class AudioBuf:
    """按样本号取声音：取不到的部分补静音，并把之后迟到的同一段丢掉，保证和画面一直对齐。"""

    def __init__(self):
        self.b, self.debt, self.eof = bytearray(), 0, False
        self.cv = threading.Condition()

    def feed(self, data):
        with self.cv:
            if self.debt:
                drop = min(self.debt, len(data) // 4)
                data = data[drop * 4:]; self.debt -= drop
            self.b += data
            self.cv.notify_all()

    def take(self, n, wait):
        with self.cv:
            end = time.time() + wait
            while len(self.b) < 4 * n and not self.eof and time.time() < end:
                self.cv.wait(max(0.0, end - time.time()))
            have = min(n, len(self.b) // 4)
            out = bytes(self.b[:4 * have]); del self.b[:4 * have]
            if have < n:
                self.debt += n - have
                out += bytes(4 * (n - have))
            return out, n - have


def _listen():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(1)
    return s, s.getsockname()[1]


def start_input(inp, fmt, extra, w, h, fps, audio, pace, max_h):
    """ffmpeg 解码：画面 -> stdout（bgr24），声音 -> 我们监听的本机 TCP（s16le 48k 立体声）。"""
    sw, sh = w, h
    vf = []
    if max_h and h > max_h:
        sh = max_h // 2 * 2; sw = int(round(w * sh / h)) // 2 * 2
        vf = ['-vf', f'scale={sw}:{sh}:flags=area']
    srv = port = None
    if audio:
        srv, port = _listen()
    cmd = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin'] + (['-re'] if pace else []) + \
          (['-f', fmt] if fmt else []) + list(extra) + ['-i', inp, '-map', '0:v:0'] + vf + \
          ['-r', f'{fps:.6f}', '-f', 'rawvideo', '-pix_fmt', 'bgr24', 'pipe:1']
    if audio:
        cmd += ['-map', '0:a:0', '-f', 's16le', '-ar', str(SR), '-ac', str(CH), f'tcp://127.0.0.1:{port}']
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=sw * sh * 3)
    abuf = None
    if audio:
        abuf = AudioBuf()

        def rd():
            try:
                srv.settimeout(60)
                conn, _ = srv.accept()
                while True:
                    d = conn.recv(65536)
                    if not d:
                        break
                    abuf.feed(d)
            except Exception:
                pass
            with abuf.cv:
                abuf.eof = True; abuf.cv.notify_all()
        threading.Thread(target=rd, daemon=True).start()
    return proc, abuf, sw, sh


def start_output(out, W, H, fps, audio):
    """输出 ffmpeg：画面从 stdin、声音从本机 TCP（它监听、我们连），两路各由一个线程写，互不堵塞。"""
    port = None
    cmd = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}',
           '-r', f'{fps:.6f}', '-i', 'pipe:0']
    if audio:
        s, port = _listen(); s.close()                       # 找一个空端口给 ffmpeg 监听
        cmd += ['-f', 's16le', '-ar', str(SR), '-ac', str(CH), '-i', f'tcp://127.0.0.1:{port}?listen=1']
    cmd += ['-map', '0:v'] + (['-map', '1:a', '-c:a', 'aac', '-b:a', '192k'] if audio else [])
    low = out.split(':', 1)[0].lower()
    if low in ('udp', 'srt', 'rtmp', 'rtmps', 'tcp'):
        g = int(round(fps))
        cmd += ['-c:v', 'libx264', '-preset', 'veryfast', '-tune', 'zerolatency', '-pix_fmt', 'yuv420p', '-g', str(g),
                '-b:v', '8M', '-maxrate', '10M', '-bufsize', '4M']
        cmd += ['-f', 'flv' if low.startswith('rtmp') else 'mpegts', out]
    else:
        cmd += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p']
        if out.lower().endswith(('.mp4', '.mov')):
            cmd += ['-movflags', '+faststart']
        cmd += [out]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    vq, aq = queue.Queue(maxsize=int(fps * 2)), queue.Queue()

    def vw():
        while True:
            f = vq.get()
            if f is None:
                break
            try:
                proc.stdin.write(f.tobytes())
            except (BrokenPipeError, OSError):
                break
        try:
            proc.stdin.close()
        except OSError:
            pass

    def aw():
        c = None
        for _ in range(300):                                 # 等 ffmpeg 开始监听
            try:
                c = socket.create_connection(('127.0.0.1', port), timeout=2); break
            except OSError:
                time.sleep(0.05)
        while True:
            d = aq.get()
            if d is None:
                break
            if c is not None:
                try:
                    c.sendall(d)
                except OSError:
                    c = None
        if c is not None:
            c.close()
    ts = [threading.Thread(target=vw, daemon=True)]
    if audio:
        ts.append(threading.Thread(target=aw, daemon=True))
    for t in ts:
        t.start()
    return proc, vq, aq, ts


# ---------------------------------------------------------------- 估计

def sim_params(A):
    """2x3 相似变换 -> (tx, ty, angle, log scale)。"""
    s = np.hypot(A[0, 0], A[1, 0])
    return np.array([A[0, 2], A[1, 2], np.arctan2(A[1, 0], A[0, 0]), np.log(max(s, 1e-6))])


def sim_matrix(p):
    s = np.exp(p[3]); c, n = np.cos(p[2]) * s, np.sin(p[2]) * s
    return np.array([[c, -n, p[0]], [n, c, p[1]], [0, 0, 1.0]])


class CamMotion:
    """相邻帧之间的相机运动（相似变换，只看背景：有位姿时把机台屏幕和歌曲屏抠掉）。C_i：第 i 帧像素 -> 第 0 帧像素。"""

    def __init__(self, w, h):
        self.k = KLT_W / w; self.sz = (KLT_W, int(round(h * self.k)))
        self.prev = None; self.C = np.eye(3)
        self.S = np.diag([self.k, self.k, 1.0]); self.Si = np.linalg.inv(self.S)

    def step(self, fr, Hcan=None):
        g = cv2.cvtColor(cv2.resize(fr, self.sz, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        ok = False
        if self.prev is not None:
            mask = np.full(g.shape, 255, np.uint8)
            if Hcan is not None:
                Hi = self.S @ np.linalg.inv(Hcan)
                c = cv2.perspectiveTransform(np.float64([[[0, 0]]]), Hi)[0, 0]
                r = np.linalg.norm(cv2.perspectiveTransform(np.float64([[[1.6, 0]]]), Hi)[0, 0] - c)
                cv2.circle(mask, (int(c[0]), int(c[1])), int(r), 0, -1)
                cv2.fillConvexPoly(mask, cv2.perspectiveTransform(SONG_RECT[None], Hi)[0].astype(np.int32), 0)
            p0 = cv2.goodFeaturesToTrack(self.prev, 300, 0.01, 8, mask=mask)
            if p0 is not None and len(p0) >= 12:
                p1, st, _ = cv2.calcOpticalFlowPyrLK(self.prev, g, p0, None, winSize=(21, 21), maxLevel=3)
                good = st[:, 0] == 1
                if good.sum() >= 10:
                    A, inl = cv2.estimateAffinePartial2D(p0[good], p1[good], method=cv2.RANSAC, ransacReprojThreshold=1.0)
                    if A is not None and inl.sum() >= 10:
                        M = self.Si @ np.vstack([A, [0, 0, 1]]) @ self.S          # 上一帧像素 -> 这一帧像素（原分辨率）
                        self.C = self.C @ np.linalg.inv(M); ok = True
        self.prev = g
        return self.C.copy(), ok


class MvnetPose:
    """mvnet：当前帧 + 前几帧 -> 16 点 -> 由看得到的判定点（不够时用按键）解屏幕单应。"""

    def __init__(self, model, w, h):
        from mvnet import T, STRIDE
        from mvnet.infer import Runner
        from mvnet.data import letterbox, warp_in
        from mvnet import model as M
        self.R, self.M, self.T, self.ST = Runner(model), M, T, STRIDE
        self.Mx = letterbox(w, h); self.Mi = np.linalg.inv(self.Mx); self.warp_in = warp_in
        self.buf = deque(maxlen=(T - 1) * STRIDE + 1)
        self.device = self.R.device

    def step(self, fr):
        self.buf.append(self.warp_in(fr, self.Mx))
        b = list(self.buf)
        clip = np.stack([b[max(0, len(b) - 1 - j * self.ST)] for j in range(self.T)])
        hm, off, vis, sc, kv, q = self.R(self.M.to_input(clip))
        p, c, vp = self.M.decode(hm[0], off[0], vis[0])
        pts = cv2.perspectiveTransform(p[None].astype(np.float64), self.Mi)[0]
        qual = float(1 / (1 + np.exp(-q[0, 0])))
        if int(np.argmax(sc[0])) != 0:                                     # 不是打歌画面（选歌 / 结算 / 没拍到）
            return None, 0.0
        for idx, ref, wt in ((np.arange(8), DOTS, 1.0), (np.arange(8, 16), KEYS, 0.4)):
            sel = (vp[idx] > 0.5) & (c[idx] > 0.2)
            if sel.sum() >= 5:
                H, inl = cv2.findHomography(pts[idx][sel], ref[sel], cv2.RANSAC, 0.03)
                if H is not None and inl.sum() >= 5:
                    return H / H[2, 2], wt * qual * inl.sum() / 8
        return None, 0.0


# ---------------------------------------------------------------- 平滑（只用缓冲里已有的帧）

def robust_mean(Q, w, it=3):
    """Q [n,4,2]：各帧四个锚点（参照系像素），w 权重 -> 稳健加权平均（柯西权重，剔除离群帧）。"""
    m = (Q * w[:, None, None]).sum(0) / w.sum()
    for _ in range(it):
        r = np.linalg.norm(Q - m, axis=2).max(1)
        s = max(3.0, 1.5 * np.median(r[w > 0.05 * w.max()]) if (w > 0.05 * w.max()).any() else 3.0)
        ww = w / (1 + (r / s) ** 2)
        if ww.sum() < 1e-6:
            break
        m = (Q * ww[:, None, None]).sum(0) / ww.sum()
    return m


class Smoother:
    def __init__(self, fps, delay_frames, mode):
        self.fps, self.D, self.mode = fps, delay_frames, mode
        self.recs = {}                                                  # 帧号 -> dict(C, cam_ok, Q, w)
        self.last_H, self.last_good = None, -10 ** 9

    def add(self, i, C, cam_ok, Hcan=None, w=0.0):
        r = dict(C=C, cam_ok=cam_ok, w=w)
        if Hcan is not None and w > 0:
            P = cv2.perspectiveTransform(ANCH[None], np.linalg.inv(Hcan))[0]
            r['Q'] = cv2.perspectiveTransform(P[None], C)[0]                  # 换到参照系（去掉相机运动）
        self.recs[i] = r

    def _window(self, j, sig, last):
        W = int(3 * sig)
        ks = [k for k in range(j - W, min(last, j + W) + 1) if k in self.recs]
        g = np.exp(-0.5 * ((np.array(ks) - j) / sig) ** 2)
        return ks, g

    def stab(self, j, last):
        ks, g = self._window(j, SIG_STAB, last)
        P = np.array([sim_params(self.recs[k]['C']) for k in ks])
        P[:, 2] = np.unwrap(P[:, 2])
        ps = (P * g[:, None]).sum(0) / g.sum()
        return np.linalg.inv(sim_matrix(ps)) @ self.recs[j]['C'], 'ok'     # 第 j 帧像素 -> 平滑后的画面

    def pose(self, j, last):
        ks, g = self._window(j, SIG_POSE, last)
        w = np.array([self.recs[k]['w'] for k in ks]) * g
        have = np.array(['Q' in self.recs[k] for k in ks])
        rj = self.recs[j]
        state = 'ok' if rj['w'] > 0.3 else 'interp'
        if (w * have).sum() > 1e-3:
            Q = np.array([self.recs[k]['Q'] for k in np.array(ks)[have]])
            m = robust_mean(Q, w[have])
            P = cv2.perspectiveTransform(m[None], np.linalg.inv(rj['C']))[0]
            H = cv2.getPerspectiveTransform(P.astype(np.float32), ANCH.astype(np.float32)).astype(np.float64)
            self.last_H, self.last_good = H, j
            return H, state
        if self.last_H is not None and j - self.last_good < HOLD_S * self.fps:
            return self.last_H, 'hold'
        return None, 'fallback'

    def drop_before(self, j):
        for k in [k for k in self.recs if k < j - 4 * SIG_STAB]:
            del self.recs[k]


# ---------------------------------------------------------------- 画面

def view_matrix(rect, Wo):
    x0, x1, y0, y1 = rect
    s = Wo / (x1 - x0)
    return np.array([[s, 0, -x0 * s], [0, s, -y0 * s], [0, 0, 1]]), Wo, int(round((y1 - y0) * s)) // 2 * 2


def warp_fill(fr, M, W, H, persp=True):
    """变换到输出；原片以外的部分用模糊延伸补（不加黑边）。"""
    wf = cv2.warpPerspective if persp else (lambda a, m, s, **k: cv2.warpAffine(a, m[:2], s, **k))
    out = wf(fr, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    f = 4
    S = np.diag([1 / f, 1 / f, 1.0])
    small = (W // f, H // f)
    ones = np.full((fr.shape[0] // f, fr.shape[1] // f), 255, np.uint8)
    Ms = S @ M @ np.linalg.inv(S)
    m = wf(ones, Ms, small, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    if m.min() > 250:
        return out
    m = cv2.GaussianBlur(cv2.erode(m, np.ones((3, 3), np.uint8)), (0, 0), 2)
    bg = cv2.resize(cv2.GaussianBlur(cv2.resize(out, small, interpolation=cv2.INTER_AREA), (0, 0), 6), (W, H))
    a = cv2.resize(m, (W, H)).astype(np.float32) * (1 / 255)
    return cv2.blendLinear(out, bg, a, 1 - a)


def fit_frame(fr, W, H):
    h, w = fr.shape[:2]
    sc = min(W / w, H / h)
    fw, fh = int(w * sc) // 2 * 2, int(h * sc) // 2 * 2
    bg = cv2.GaussianBlur(cv2.resize(fr, (W // 8, H // 8), interpolation=cv2.INTER_AREA), (0, 0), 4)
    bg = cv2.resize(bg, (W, H))
    x0, y0 = (W - fw) // 2, (H - fh) // 2
    bg[y0:y0 + fh, x0:x0 + fw] = cv2.resize(fr, (fw, fh), interpolation=cv2.INTER_AREA)
    return bg


LAYOUTS = {'square': (1, 1), '16:9': (16, 9), '9:16': (9, 16)}


def place(img, layout, Ho):
    """把主画面放到画布中间，四周是它自己的模糊放大（不压暗、不加黑框）。"""
    if layout in (None, 'native'):
        return img
    a, b = LAYOUTS[layout]
    W, H = int(round(Ho * a / b)) // 2 * 2, Ho
    return fit_frame(img, W, H)


# ---------------------------------------------------------------- 主循环

EV_NAMES = {'interp': 'live_ev_interp', 'hold': 'live_ev_hold', 'fallback': 'live_ev_fallback', 'cam': 'live_ev_cam'}
EV_COL = {'interp': (0, 200, 255), 'hold': (0, 140, 255), 'fallback': (60, 60, 230), 'cam': (200, 120, 0)}


def run(a, log=print):
    fmt = a.device or None
    extra = []
    if a.video_size:
        extra += ['-video_size', a.video_size]
    if a.device and a.fps:
        extra += ['-framerate', str(a.fps)]
    w, h, fps, audio = probe(a.input, fmt, extra)
    w0 = w
    if a.fps:
        fps = float(a.fps)
    if not w:
        log(i18n.t('live_noinput', x=a.input)); return 2
    if a.no_audio:
        audio = False
    is_file = os.path.exists(a.input)
    pace = (is_file and not a.fast) or a.pace
    model = a.model or default_model()
    mode = a.mode or ('buttons' if model else 'stab')
    if mode != 'stab' and not model:
        log(i18n.t('live_nomodel')); mode = 'stab'
    if mode != 'stab' and model.endswith('.onnx'):
        try:
            import onnxruntime  # noqa: F401
        except ImportError:
            log(i18n.t('live_noort')); mode = 'stab'
    D = max(1, int(round(a.delay * fps)))
    proc, abuf, w, h = start_input(a.input, fmt, extra, w, h, fps, audio, pace, a.max_height)
    fb = w * h * 3
    cam = CamMotion(w, h)
    os.environ.setdefault('MAIIG_ORT_THREADS', str(max(1, min(4, (os.cpu_count() or 4) // 2))))
    est = MvnetPose(model, w, h) if mode != 'stab' else None
    sm = Smoother(fps, D, mode)
    Ho = a.height
    if mode == 'stab':
        Wm, Hm = int(round(w * Ho / h)) // 2 * 2, Ho
        Vm = None
    else:
        Vm, Wm, Hm = view_matrix(VIEWS[mode], Ho)
    probe_img = place(np.zeros((Hm, Wm, 3), np.uint8), a.layout if a.layout != 'native' else None, Ho)
    W, H = probe_img.shape[1], probe_img.shape[0]
    outp, vq, aq, wts = start_output(a.out, W, H, fps, audio)
    raw_ok = D * fb < a.mem_mb * 2 ** 20
    buf = deque()                                                   # (i, 帧或 jpg, 到达时间)
    log(i18n.t('live_start', inp=a.input, w=w, h=h, fps=f'{fps:.2f}', mode=i18n.t('live_mode_' + mode), d=f'{a.delay:g}',
               dev=(est.device if est else 'CPU'), out=a.out))
    if a.out.startswith('udp://'):
        log(i18n.t('live_obs', out=a.out))
    if audio:
        log(i18n.t('live_av'))
    events, ev_cur = [], None
    alpha, last_fr = 1.0, None
    t_est, t_emit, n_in, n_out, t0, last_log = 0.0, 0.0, 0, 0, time.time(), time.time()
    lat = []
    samples_done = 0
    silent = 0
    Hlog = {} if a.dump else None

    def note(j, kind):
        nonlocal ev_cur
        if kind in (None, 'ok'):
            if ev_cur:
                events.append(ev_cur); ev_cur = None
            return
        if ev_cur and ev_cur['kind'] == kind and ev_cur['end'] == j - 1:
            ev_cur['end'] = j
        else:
            if ev_cur:
                events.append(ev_cur)
            ev_cur = dict(kind=kind, start=j, end=j)

    def emit(j, last):
        nonlocal alpha, n_out, t_emit, samples_done, silent, last_fr
        t1 = time.time()
        _, fr, t_in = buf.popleft()
        if not isinstance(fr, np.ndarray) or fr.ndim == 1:
            fr = cv2.imdecode(fr, cv2.IMREAD_COLOR)
        if mode == 'stab':
            M, state = sm.stab(j, last)
            Sv = np.diag([Wm / w, Hm / h, 1.0])
            c = np.array([[a.zoom, 0, (1 - a.zoom) * Wm / 2], [0, a.zoom, (1 - a.zoom) * Hm / 2], [0, 0, 1]])
            img = warp_fill(fr, c @ Sv @ M, Wm, Hm)
            note(j, None if sm.recs[j]['cam_ok'] else 'cam')
        else:
            Hs, state = sm.pose(j, last)
            target = 0.0 if Hs is None else 1.0
            alpha += float(np.clip(target - alpha, -1 / 8, 1 / 8))
            rect = warp_fill(fr, Vm @ Hs, Wm, Hm) if Hs is not None else None
            if alpha >= 1 and rect is not None:
                img = rect
            else:
                full = fit_frame(fr, Wm, Hm)
                img = full if rect is None else cv2.addWeighted(rect, alpha, full, 1 - alpha, 0)
            note(j, state)
            if Hlog is not None:
                Hlog[j] = (Hs if Hs is not None else np.full((3, 3), np.nan), sm.recs[j]['w'])
        out = place(img, a.layout if a.layout != 'native' else None, Ho)
        if a.mark and ev_cur and ev_cur['end'] == j:
            cv2.circle(out, (W - 28, 28), 12, EV_COL[ev_cur['kind']], -1)
        vq.put(np.ascontiguousarray(out))
        if audio:
            n = int(round((j + 1) * SR / fps)) - samples_done
            d, miss = abuf.take(n, wait=0.5)
            samples_done += n; silent += miss
            aq.put(d)
        sm.drop_before(j)
        n_out += 1
        lat.append(time.time() - t_in)
        t_emit += time.time() - t1

    # 两个线程：这里读画面 + 识别（模型、相机运动），另一个线程在延迟到了以后渲染、写出（两边同时跑）
    cv = threading.Condition()
    st = dict(last=-1, eof=False, err=None)

    def emitter():
        try:
            while True:
                with cv:
                    while not (len(buf) > D or (st['eof'] and buf)):
                        if st['eof'] and not buf:
                            return
                        cv.wait(0.5)
                    j, last = buf[0][0], st['last']
                with lock:
                    emit(j, last)
                with cv:
                    cv.notify_all()
        except Exception as e:                                          # pragma: no cover
            st['err'] = e

    lock = threading.RLock()
    et = threading.Thread(target=emitter, daemon=True); et.start()
    i = 0
    try:
        while True:
            data = proc.stdout.read(fb)
            if not data or len(data) < fb:
                break
            t_arr = time.time()
            fr = np.frombuffer(bytearray(data), np.uint8).reshape(h, w, 3)
            t1 = time.time()
            if est is not None:
                Hc, wt = est.step(fr)
                C, ok = cam.step(fr, Hc if Hc is not None else sm.last_H)
            else:
                Hc, wt = None, 0.0
                C, ok = cam.step(fr)
            with lock:
                sm.add(i, C, ok, Hc, wt)
            t_est += time.time() - t1
            item = (i, fr if raw_ok else cv2.imencode('.jpg', fr, [cv2.IMWRITE_JPEG_QUALITY, 92])[1], t_arr)
            with cv:
                while len(buf) > D + int(2 * fps) and et.is_alive():       # 渲染落后太多：等一等，别无限占内存
                    cv.wait(0.2)
                buf.append(item); st['last'] = i; cv.notify_all()
            n_in += 1
            i += 1
            if st['err']:
                raise st['err']
            if time.time() - last_log > 5:
                last_log = time.time()
                el = time.time() - t0
                speed = min(n_in / max(1e-6, t_est), n_out / max(1e-6, t_emit)) if n_out else n_in / max(1e-6, t_est)
                log(i18n.t('live_status', t=f'{n_in / fps:.0f}', d=f'{np.median(lat[-150:]) if lat else 0:.1f}',
                           p=f'{speed:.0f}', need=f'{fps:.0f}', ev=len(events) + (1 if ev_cur else 0)))
                if pace and lat and np.median(lat[-150:]) > a.delay + 1.0:
                    log(i18n.t('live_slow'))
        with cv:
            st['eof'] = True; cv.notify_all()
        et.join()
        if st['err']:
            raise st['err']
    except KeyboardInterrupt:
        log(i18n.t('live_stop'))
    finally:
        note(10 ** 12, None)
        vq.put(None); aq.put(None)
        for t in wts:
            t.join(timeout=30)
        try:
            proc.kill()
        except Exception:
            pass
        outp.wait(timeout=60)
    secs = lambda k: round(k / fps, 2)
    evs = [dict(kind=e['kind'], start=secs(e['start']), end=secs(e['end'] + 1), what=i18n.t(EV_NAMES[e['kind']])) for e in events]
    ev_path = a.events or (os.path.splitext(a.out)[0] + '_events.jsonl' if not a.out.split(':', 1)[0] in ('udp', 'srt', 'rtmp', 'rtmps', 'tcp')
                           else os.path.join(os.path.expanduser('~'), '.maiig', 'live_events.jsonl'))
    os.makedirs(os.path.dirname(os.path.abspath(ev_path)), exist_ok=True)
    with open(ev_path, 'w', encoding='utf-8') as f:
        for e in evs:
            f.write(json.dumps(e, ensure_ascii=False) + '\n')
    if Hlog is not None:
        ks = sorted(Hlog)
        np.savez(a.dump, frames=np.array(ks), Hcan=np.array([Hlog[k][0] for k in ks]), w=np.array([Hlog[k][1] for k in ks]), fps=fps,
                 scale=w / w0)                                           # 处理用的画面 / 原输入（--max-height 缩小过）
    tot = {k: sum(e['end'] - e['start'] for e in evs if e['kind'] == k) for k in EV_NAMES}
    speed = min(n_in / max(1e-6, t_est), n_out / max(1e-6, t_emit)) if n_out else 0
    try:
        import telemetry as tel
        tel.event('live', wait=True, mode=mode, delay=tel.bucket_delay(a.delay), video_len=tel.bucket_minutes(n_out / fps),
                  speed='realtime' if speed >= fps else 'slow', short_side=tel.bucket_side(min(w0, h)),
                  backend=('mvnet' if est else 'none'))
    except Exception:
        pass
    log(i18n.t('live_done', n=n_out, t=f'{n_out / fps:.1f}', p=f'{speed:.0f}',
               d=f'{np.median(lat) if lat else 0:.2f}', ev=len(evs), path=ev_path))
    for k, v in tot.items():
        if v:
            log(f'  - {i18n.t(EV_NAMES[k])}: {v:.1f} s')
    if audio and silent:
        log(i18n.t('live_audio_gap', s=f'{silent / SR:.2f}'))
    return 0


def build_parser(ap=None):
    ap = ap or argparse.ArgumentParser(prog='maiig live', description='实时模式（测试版）')
    ap.add_argument('input', help='视频文件 / 网络流地址 / 设备名（配合 --device）')
    ap.add_argument('--out', default='udp://127.0.0.1:23000', help='输出：udp:// srt:// rtmp:// 或文件（默认 udp://127.0.0.1:23000，OBS 媒体源拉这个）')
    ap.add_argument('--delay', type=float, default=2.0, help='整体延迟（秒，0.2–30，默认推荐 2）：0.2 只能看过去、会抖；2 以上平滑已经看全')
    ap.add_argument('--mode', choices=['stab', 'screen', 'buttons', 'cabinet'], help='默认：有模型 buttons，没有 stab')
    ap.add_argument('--model', help='mvnet 模型（.onnx / .pt；默认 ~/.maiig/models/mvnet.onnx）')
    ap.add_argument('--layout', default='native', choices=['native', 'square', '16:9', '9:16'], help='输出画布（默认按画面本身）')
    ap.add_argument('--height', type=int, default=1080, help='输出高度')
    ap.add_argument('--device', choices=['dshow', 'avfoundation', 'v4l2'], help='摄像头 / 采集卡（Windows dshow、Mac avfoundation、Linux v4l2）')
    ap.add_argument('--video-size', help='设备的分辨率，例如 1920x1080'); ap.add_argument('--fps', type=float, help='帧率（默认读输入）')
    ap.add_argument('--max-height', type=int, default=1080, help='输入高于这个就先缩小（保证实时）')
    ap.add_argument('--zoom', type=float, default=1.06, help='防抖模式的放大（藏住边缘）')
    ap.add_argument('--mark', action='store_true', help='在右上角用小圆点标出补过 / 保持 / 回退的帧')
    ap.add_argument('--no-audio', action='store_true')
    ap.add_argument('--fast', action='store_true', help='文件输入不按实时速度读（离线测试用）')
    ap.add_argument('--pace', action='store_true', help='网络流也按实时速度读')
    ap.add_argument('--mem-mb', type=int, default=1500, help='缓冲超过这个就存 JPEG 省内存')
    ap.add_argument('--events', help='记录补过的地方（默认和输出同名 _events.jsonl）')
    ap.add_argument('--dump', help=argparse.SUPPRESS)
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    a.delay = float(np.clip(a.delay, 0.1, 60))
    sys.exit(run(a))


if __name__ == '__main__':
    main()
