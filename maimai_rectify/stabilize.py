"""Stabilize mode: keep the camera's own viewpoint, remove the shake.

Unlike render3 (which turns the cabinet to a front-on view), this keeps the
picture as it was filmed - same angle, same framing, nothing re-projected -
and only takes out hand shake. The screen lock (8 judgement dots + display
edge, per-frame homography Hcan: source px -> canonical screen plane) tells us
exactly how the camera moved relative to the screen each frame; we smooth that
path and warp each frame onto the smoothed path. The warp is small (a few % at
most), so the 3D effects that made the front-on views hard (side walls, keys
at another depth, bezel lip) barely show.

Pure algorithm: OpenCV + numpy on CPU, no model needed. A detector model
(YOLO pose, see export_yolo.py) can replace the lock as the source of Hcan,
and a GPU only makes it faster.

modes
  smooth  (default) camera path low-passed with a Gaussian of SIGMA seconds:
          slow moves and pans are kept, shake is removed
  tripod  screen pinned where it is on a reference frame, as if on a tripod

usage: python stabilize.py video.mp4 lock.npz out_dir [--mode smooth|tripod]
                                                     [--sigma 0.6] [--zoom auto|1.10]
writes out_dir/stabilized.mp4, out_dir/compare.mp4 (original | stabilized),
       out_dir/stab_report.txt（含独立稳定性指标，--no-metric 关闭）
"""
import argparse, os, subprocess, sys
import cv2
import livepreview
import numpy as np
try:
    from maimai_rectify import META as _META
except Exception:          # 直接用 python xxx.py 跑时
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        from maimai_rectify import META as _META
    except Exception:
        _META = []

FADE = 12          # frames to ease in/out of segments without a lock


_t = np.deg2rad(np.arange(0, 360, 30))
RING_PTS = np.stack([np.sin(_t), -np.cos(_t)], 1)


def persp(H, pts):
    p = np.c_[pts, np.ones(len(pts))] @ H.T
    return p[:, :2] / p[:, 2:3]


def smooth_masked(x, valid, sigma):
    """Gaussian smoothing along axis 0 that ignores invalid samples."""
    if sigma <= 0:
        return x.copy()
    r = int(3 * sigma) + 1
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    w = valid.astype(float)
    num = np.stack([np.convolve(x[:, j] * w, k, 'same') for j in range(x.shape[1])], 1)
    den = np.convolve(w, k, 'same')[:, None]
    return np.where(den > 1e-6, num / np.maximum(den, 1e-6), x)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('video'); ap.add_argument('lock'); ap.add_argument('out')
    ap.add_argument('--mode', default='smooth', choices=['smooth', 'tripod'])
    ap.add_argument('--sigma', type=float, default=0.6, help='seconds (smooth mode)')
    ap.add_argument('--zoom', default='auto')
    ap.add_argument('--model', default='similarity', choices=['similarity', 'homography'],
                    help='每帧修正用的模型。similarity（默认）：只修平移/旋转/缩放，透视部分不逐帧修——'
                         '斜拍时画面四角投到屏幕平面很远，锁定里一点点透视噪声会被放大成整帧抖动')
    ap.add_argument('--compare-width', type=int, default=1080)
    ap.add_argument('--hf', default='klt', choices=['klt', 'lock'],
                    help='高频（约 0.1 s 以内）的抖动从哪来。klt（默认）：直接从原片里静止特征点的共同运动量出来，'
                         '锁定只管慢变化（位姿、回正）；lock：全用锁定（锁定的逐帧噪声会原样进成品）')
    ap.add_argument('--no-metric', action='store_true', help='不跑独立稳定性指标（shake_metric.py）')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    cap = cv2.VideoCapture(a.video)
    W, H = int(cap.get(3)), int(cap.get(4)); fps = cap.get(5); N = int(cap.get(7))
    L = np.load(a.lock)
    Hc = L['Hcan'][:N]
    valid = (L['status'][:N] != 2) if 'status' in L.files else np.ones(N, bool)
    valid &= np.isfinite(Hc).all((1, 2))
    n = len(Hc)

    # camera path = where the four frame corners land on the screen plane
    corners = np.array([[0, 0], [W, 0], [W, H], [0, H]], float)
    path = np.array([persp(Hc[i], corners).ravel() if valid[i] else np.full(8, np.nan) for i in range(n)])
    filled = path.copy()
    idx = np.where(valid)[0]
    for j in range(8):                       # gaps: hold/interpolate for the smoother only
        filled[:, j] = np.interp(np.arange(n), idx, path[idx, j])
    if a.mode == 'tripod':
        ref = np.median(filled[valid], 0)
        target = np.tile(ref, (n, 1))
    else:
        target = smooth_masked(filled, valid, a.sigma * fps)

    # ease weight: 1 inside locked runs, ramps to 0 over FADE frames into gaps
    d = np.full(n, 10 ** 6)
    last = -10 ** 6
    for i in range(n):
        last = i if not valid[i] else last
        d[i] = min(d[i], i - last)
    last = 10 ** 6
    for i in range(n - 1, -1, -1):
        last = i if not valid[i] else last
        d[i] = min(d[i], last - i)
    ease = np.clip(d / FADE, 0, 1) * valid

    # hf=klt：修正里用 0.1 s 平滑后的锁定（去掉锁定的逐帧噪声），高频再由原片特征点补上
    Huse = Hc
    if a.hf == 'klt':
        path_lf = smooth_masked(filled, valid, 0.1 * fps)
        Huse = Hc.copy()
        for i in np.where(valid)[0]:
            Hl = cv2.getPerspectiveTransform(corners.astype(np.float32), path_lf[i].reshape(4, 2).astype(np.float32)).astype(float)
            Huse[i] = Hl / Hl[2, 2]

    # correction per frame, as the image of the 4 frame corners (src px -> out px)
    C = []
    for i in range(n):
        if ease[i] <= 0:
            C.append(np.eye(3)); continue
        Href = cv2.getPerspectiveTransform(corners.astype(np.float32),
                                           target[i].reshape(4, 2).astype(np.float32))
        M = np.linalg.inv(Href) @ Huse[i]                  # src px -> stabilized px
        if a.model == 'similarity':
            # 在机台附近（规范半径 0.5~1.6 的点）用相似变换近似 M
            ring = np.concatenate([persp(np.linalg.inv(Huse[i]), RING_PTS * r) for r in (0.5, 1.0, 1.6)])
            A, _ = cv2.estimateAffinePartial2D(ring.astype(np.float32), persp(M, ring).astype(np.float32), method=cv2.LMEDS)
            if A is not None:
                M = np.vstack([A, [0, 0, 1]])
        q = persp(M, corners)
        q = corners + ease[i] * (q - corners)
        C.append(cv2.getPerspectiveTransform(corners.astype(np.float32), q.astype(np.float32)))
    C = np.array(C)

    if a.hf == 'klt':
        # 锁定只用到 0.1 s 以上的慢变化；更快的抖动用原片里静止特征的共同运动（噪声底 ~0.1 px，锁定逐帧噪声 ~0.5 px）
        import sys
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import shake_metric as sm
        _, mk = sm.measure(a.video, sigma=0.1)
        if mk is not None:
            m, k = mk
            d = np.full((n, 2), np.nan)
            fr = m['frame'].astype(int)
            sel = fr < n
            d[fr[sel]] = np.c_[m['dx'][sel], m['dy'][sel]] * k * W / 1080.0     # 原片像素
            lim = 6.0 * W / 1080.0                       # 共同运动太大（切镜、整片遮挡）就不信它
            ok = np.isfinite(d).all(1) & (ease > 0) & (np.hypot(d[:, 0], d[:, 1]) < lim)
            for i in np.where(ok)[0]:
                Tm = np.array([[1, 0, -d[i, 0] * ease[i]], [0, 1, -d[i, 1] * ease[i]], [0, 0, 1.0]])
                C[i] = Tm @ C[i]
            print(f'高频来自原片特征点：{ok.sum()}/{n} 帧', flush=True)

    # zoom so the moving borders stay outside the picture
    def needed(Mi):
        inv = np.linalg.inv(Mi)
        best = 1.0
        for z in np.arange(1.0, 1.5, 0.005):
            S = np.array([[z, 0, W / 2 * (1 - z)], [0, z, H / 2 * (1 - z)], [0, 0, 1]])
            # output corners -> source; must lie inside the frame
            src = persp(inv @ np.linalg.inv(S), corners)
            if (src[:, 0] >= -1).all() and (src[:, 0] <= W + 1).all() and (src[:, 1] >= -1).all() and (src[:, 1] <= H + 1).all():
                return z
        return 1.5
    need = np.array([needed(C[i]) for i in range(0, n, 3)])
    zoom = float(np.clip(np.percentile(need, 97), 1.0, 1.25)) if a.zoom == 'auto' else float(a.zoom)
    S = np.array([[zoom, 0, W / 2 * (1 - zoom)], [0, zoom, H / 2 * (1 - zoom)], [0, 0, 1]])

    # report: high-frequency motion of the screen centre, before and after
    cen_in = np.array([persp(np.linalg.inv(Hc[i]), np.zeros((1, 2)))[0] for i in range(n)])
    cen_out = np.array([persp(S @ C[i], cen_in[i:i + 1])[0] for i in range(n)])
    def jitter(c):
        hp = c - smooth_masked(c, valid, 0.25 * fps)
        return np.percentile(np.hypot(*hp[valid].T), [50, 95])
    ji, jo = jitter(cen_in), jitter(cen_out)
    rep = (f'{a.video}: mode {a.mode}, sigma {a.sigma}s, zoom {zoom:.3f}\n'
           f'locked frames {valid.sum()}/{n}\n'
           f'screen-centre shake (high-pass, px)  before: median {ji[0]:.1f} p95 {ji[1]:.1f}'
           f'   after: median {jo[0]:.1f} p95 {jo[1]:.1f}\n')
    print(rep, end=''); open(os.path.join(a.out, 'stab_report.txt'), 'w').write(rep)

    cw = a.compare_width; ch = int(round(H * (cw / 2) / W / 2)) * 2
    def enc(path, w, h):
        return subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
                                 '-s', f'{w}x{h}', '-r', str(fps), '-i', '-', '-i', a.video, '-map', '0:v',
                                 '-map', '1:a?', *_META, '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18',
                                 '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', path], stdin=subprocess.PIPE)
    e1 = enc(os.path.join(a.out, 'stabilized.mp4'), W, H)
    e2 = enc(os.path.join(a.out, 'compare.mp4'), cw, ch)
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    half = (cw // 2, ch)

    def render_one(i, f):
        o = cv2.warpPerspective(f, S @ C[i], (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        cmp_ = np.hstack([cv2.resize(f, half, interpolation=cv2.INTER_AREA), cv2.resize(o, half, interpolation=cv2.INTER_AREA)])
        return cv2.cvtColor(o, cv2.COLOR_BGR2RGB).tobytes(), cv2.cvtColor(cmp_, cv2.COLOR_BGR2RGB).tobytes()

    # 逐帧独立：线程池并行，按顺序写出
    import parallel
    from concurrent.futures import ThreadPoolExecutor
    from collections import deque
    nth = parallel.jobs()
    with ThreadPoolExecutor(max_workers=nth) as ex:
        q = deque()

        def flush_one():
            i_, fut = q.popleft()
            b1, b2 = fut.result()
            if livepreview.want():                  # 处理画面（默认关闭）：对比画面
                livepreview.save(cv2.cvtColor(np.frombuffer(b2, np.uint8).reshape(ch, cw, 3), cv2.COLOR_RGB2BGR),
                                 f'stabilize  frame {i_}')
            e1.stdin.write(b1); e2.stdin.write(b2)
            if i_ % 500 == 0:
                print('frame', i_, flush=True)
        for i in range(n):
            ok, f = cap.read()
            if not ok:
                break
            parallel.progress(i + 1, n, lo=0.35, hi=0.85)
            q.append((i, ex.submit(render_one, i, f)))
            if len(q) >= 2 * nth:
                flush_one()
        while q:
            flush_one()
    for e in (e1, e2):
        e.stdin.close(); e.wait()
    if not a.no_metric:
        # 独立指标：只看成品画面，不用锁定（锁定的自证数字见上面）
        import sys
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import shake_metric as sm
        cmp_path = os.path.join(a.out, 'compare.mp4')
        lines = ['independent metric (shake_metric.py, KLT on static features, px @1080 wide):']
        from concurrent.futures import ProcessPoolExecutor
        import multiprocessing as mp
        with ProcessPoolExecutor(2, mp_context=mp.get_context('spawn')) as ex:   # 左右两半同时测
            res = [ex.submit(sm.measure, cmp_path, h_) for h_ in ('left', 'right')]
            for fut, label in zip(res, ('original  ', 'stabilized')):
                st, _ = fut.result()
                lines.append(f'  {label}: ' + sm.fmt(st))
        txt = '\n'.join(lines) + '\n'
        print(txt, end='')
        open(os.path.join(a.out, 'stab_report.txt'), 'a').write(txt)
    print('done')


if __name__ == '__main__':
    main()
