"""Render v3: adjustable output framing.

usage: python render3.py sdr_video.mp4 track.npz out_dir [view] [width] [lock.npz] [button_lock.npz]
  view: screen | buttons | cabinet | portrait   (default buttons)
  width: output width in px (height follows the view's aspect)

Canonical plane coordinates: screen centre (0,0), judgement ring radius 1,
y pointing down. A view is a rectangle in these coordinates.

Per frame: pose smoothing and lost-frame handling as in render2; brightness
and tint correction measured on the ring band (auto-picked per skin) and faded
out away from the screen; far-side sharpening; anything the camera did not see
in this frame (outside the picture, beyond the plane's horizon, or sampled too
sparsely) is filled from a background plate built from the whole video, and
what was never seen at all fades into a blurred extension.
writes rectified.mp4, compare.mp4, quality.csv, plate.png

按高度取样（relief.py）：button_lock 带 'parallax' 字段（jointlock.py fuse / dotlock --joint 的输出）
或设 RELIEF=1 时启用：屏幕 / 黑边 / 按键面按各自高度一次 remap，取代两层拼接 + 径向重排 + EDGE_FIX；
黑边自动标定（抽帧的单平面中位图上量），逐帧几何对称裁切。RELIEF=0 强制用旧的两层渲染。
"""
import os, sys, subprocess, time
import cv2
import livepreview
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
try:
    from maimai_rectify import META as _META
except Exception:          # 直接用 python xxx.py 跑时
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        from maimai_rectify import META as _META
    except Exception:
        _META = []

VIEWS = {                     # x0, x1, y0, y1 in ring radii
    'screen':   (-1.2, 1.2, -1.2, 1.2),
    'buttons':  (-1.62, 1.62, -1.62, 1.62),
    'cabinet':  (-2.4, 2.4, -2.5, 2.5),
    'cabinet_song': (-2.4, 2.4, -3.3, 2.5),       # 机台 + 上方歌曲屏（副屏，约 y = -3.0 ~ -1.95）
    'portrait': (-1.75, 1.75, -3.8, 2.42),
    'screen_only': (-1.14, 1.14, -1.14, 1.14),   # just the round display, nothing around it
}
DISPLAY_R = 1.125            # round display edge in ring radii
MAX_UNSEEN = 0.02            # screen_only: more of the display than this out of picture -> fade out
MAX_GAP, HOLD_MAX, SIGMA = 20, 15, 1.0
FADE = 8                     # frames of cross-fade into / out of NOT LOCKED
SHORT_GAP = 10               # unlocked runs up to this long between locked frames are interpolated
LAYER_SEAM = (1.10, 1.20)    # ring radii: screen layer inside, button layer outside, blended between
ANCHOR = os.environ.get('LAYER_ANCHOR', '1') != '0'   # pin the button layer's inner edge to the screen edge
ANCHOR_SEAM = (1.125, 1.17)  # seam used with the anchor: starts exactly at the display edge
ANCHOR_HI = 2.0              # radius beyond which the button layer is left as is
SPIKE_OUT_PX, WEAK_INLIERS = 8.0, 25
BAND_WIDTH, NBINS, GAIN_SIGMA = 0.03, 72, 12.0
PLATE_SAMPLES = 110
MIN_DENSITY = 0.18           # source px per output px below this counts as unseen
GAIN_FADE = (1.3, 1.9)       # brightness correction fades out between these radii
ANCH = np.float32([[-1.2, -1.2], [1.2, -1.2], [1.2, 1.2], [-1.2, 1.2]])


def gauss_smooth(x, w, sigma, rad):
    k = np.arange(-rad, rad + 1)
    g = np.exp(-0.5 * (k / sigma) ** 2)
    out = np.empty_like(x)
    for i in range(len(x)):
        js = np.clip(i + k, 0, len(x) - 1)
        ww = g * w[js]
        out[i] = (x[js] * ww[:, None]).sum(0) / max(ww.sum(), 1e-9)
    return out


def anchor_tracks(d):
    """Smoothed source positions of the 4 canonical anchors, plus status."""
    Hs, scale, T, RT = d['H'], float(d['scale']), int(d['T']), float(d['RT'])
    n = len(Hs)
    K = np.array([[RT, 0, T / 2], [0, RT, T / 2], [0, 0, 1]])
    D = np.diag([scale, scale, 1.0])
    P = np.full((n, 4, 2), np.nan)
    for i in range(n):
        if np.isfinite(Hs[i, 0, 0]):
            Hc = np.linalg.inv(K) @ Hs[i] @ D
            P[i] = cv2.perspectiveTransform(ANCH[None], np.linalg.inv(Hc))[0]
    raw_ok = np.isfinite(P[:, 0, 0])
    ok = raw_ok.copy()
    flat = P.reshape(n, 8)
    inl = d['inliers']
    size = np.full(n, np.nan)
    size[raw_ok] = np.linalg.norm(P[raw_ok, 1] - P[raw_ok, 0], axis=1)
    to_out = 2.4 * 248.4 / size          # source px -> px of a 720 screen view
    for _ in range(2):
        for i in range(1, n - 1):
            if not ok[i] or inl[i] >= WEAK_INLIERS:
                continue
            nb = [j for j in (i - 1, i + 1) if ok[j]]
            if nb:
                dev = np.max(np.linalg.norm((flat[i] - np.mean([flat[j] for j in nb], 0)).reshape(4, 2), axis=1)) * to_out[i]
                if dev > SPIKE_OUT_PX:
                    ok[i] = False
    status = np.where(ok, 0, 3)
    filled = np.full_like(flat, np.nan)
    good = np.where(ok)[0]
    filled[good] = flat[good]
    for a, b in zip(good[:-1], good[1:]):
        if 1 < b - a <= MAX_GAP + 1:
            w = (np.arange(a + 1, b) - a) / (b - a)
            filled[a + 1:b] = flat[a] * (1 - w[:, None]) + flat[b] * w[:, None]
            status[a + 1:b] = 1
    far = np.zeros(n, int)
    for i in np.where(status == 3)[0]:
        j = good[np.argmin(np.abs(good - i))]
        filled[i], status[i], far[i] = flat[j], 2, abs(j - i)
    w_all = np.where(status == 0, np.clip(inl / 40.0, 0.15, 1.0), 0.1)
    sm = filled.copy()
    k = np.arange(-4, 5)
    g = np.exp(-0.5 * (k / SIGMA) ** 2)
    live = status < 2
    for seg in np.split(np.arange(n), np.where(np.diff(live.astype(int)) != 0)[0] + 1):
        if not live[seg[0]] or len(seg) < 3:
            continue
        for i in seg:
            js = np.clip(i + k, seg[0], seg[-1])
            w = g * w_all[js]
            sm[i] = (filled[js] * w[:, None]).sum(0) / w.sum()
    Hcan = [cv2.getPerspectiveTransform(np.float32(sm[i].reshape(4, 2)), ANCH) for i in range(n)]
    return Hcan, status, far


def view_matrix(rect, W):
    x0, x1, y0, y1 = rect
    s = W / (x1 - x0)
    Hh = int(round((y1 - y0) * s)) // 2 * 2
    return np.array([[s, 0, -x0 * s], [0, s, -y0 * s], [0, 0, 1]]), W, Hh


def seen_mask(Hv, src_shape, W, Hh, step=8, min_density=None):
    """1 where the output pixel maps to a well-sampled point inside the source."""
    Hi = np.linalg.inv(Hv)
    ys, xs = np.mgrid[0:Hh + step:step, 0:W + step:step].astype(np.float64)
    pts = np.stack([xs, ys, np.ones_like(xs)], -1) @ Hi.T
    wz = pts[..., 2]
    cz = (Hi @ np.array([W / 2, Hh / 2, 1.0]))[2]           # sign at the screen centre
    front = np.sign(wz) == np.sign(cz)
    with np.errstate(divide='ignore', invalid='ignore'):
        u, v = pts[..., 0] / wz, pts[..., 1] / wz
        ux = np.gradient(u, step, axis=1); vx = np.gradient(v, step, axis=1)
        uy = np.gradient(u, step, axis=0); vy = np.gradient(v, step, axis=0)
        dens = np.sqrt(np.abs(ux * vy - uy * vx))
    h, w = src_shape
    md = MIN_DENSITY if min_density is None else min_density
    m = front & (u >= 0) & (u < w) & (v >= 0) & (v < h) & np.isfinite(dens) & (dens > md)
    dens = np.where(m, dens, 1.0)
    m = cv2.resize(m.astype(np.float32), (W, Hh), interpolation=cv2.INTER_LINEAR)[:Hh, :W]
    dens = cv2.resize(dens.astype(np.float32), (W, Hh), interpolation=cv2.INTER_LINEAR)
    return m, dens


def fill_short_gaps(Hlist, far, maxlen):
    """Interpolate poses (4 anchor points in source px) across runs of unlocked frames
    no longer than maxlen that have locked frames on both sides. Edits Hlist in place."""
    far = far.copy()
    n = len(far); bad = far > HOLD_MAX
    i, filled = 0, 0
    while i < n:
        if bad[i]:
            j = i
            while j < n and bad[j]:
                j += 1
            if i > 0 and j < n and j - i <= maxlen:
                Pa = cv2.perspectiveTransform(ANCH[None], np.linalg.inv(Hlist[i - 1]))[0]
                Pb = cv2.perspectiveTransform(ANCH[None], np.linalg.inv(Hlist[j]))[0]
                for k in range(i, j):
                    w = (k - i + 1) / (j - i + 1)
                    Hlist[k] = cv2.getPerspectiveTransform(((1 - w) * Pa + w * Pb).astype(np.float32), ANCH)
                    far[k] = 0
                filled += j - i
            i = j
        else:
            i += 1
    return far, filled


def extend_fill(img, valid, sigmas=(3, 6, 12, 24, 48, 96, 192)):
    """把 valid 以外的像素用周围有效像素延伸填满：逐级加大高斯半径做归一化卷积，
    每个缺失像素取“能覆盖到它的最小尺度”的结果（近处细、远处糊），只用有效像素，不会混进黑色。"""
    img = img.astype(np.float32)
    v = valid.astype(np.float32)
    out = img.copy()
    todo = ~valid.copy()
    h, w = v.shape
    for s in sigmas:
        if not todo.any():
            break
        f = max(1, int(s // 3))                         # 大尺度在缩小图上算
        vs = cv2.resize(v, (max(1, w // f), max(1, h // f)), interpolation=cv2.INTER_AREA)
        ims = cv2.resize(img * v[..., None], (max(1, w // f), max(1, h // f)), interpolation=cv2.INTER_AREA)
        den = cv2.GaussianBlur(vs, (0, 0), s / f)
        num = cv2.GaussianBlur(ims, (0, 0), s / f)
        den = cv2.resize(den, (w, h), interpolation=cv2.INTER_LINEAR)
        num = cv2.resize(num, (w, h), interpolation=cv2.INTER_LINEAR)
        ok = todo & (den > 0.05)
        out[ok] = num[ok] / den[ok][:, None]
        todo &= ~ok
    if todo.any():
        out[todo] = img[valid].mean(0) if valid.any() else 0
    return out


def unseen_fill(img, m, scale=4):
    """Blurred extension of the seen part (m≈1) into the unseen part, computed at 1/scale size."""
    h, w = m.shape
    sm = cv2.resize(img, (w // scale, h // scale), interpolation=cv2.INTER_AREA)
    sv = cv2.resize(m, (w // scale, h // scale), interpolation=cv2.INTER_AREA) > 0.95
    ext = cv2.GaussianBlur(extend_fill(sm, sv, sigmas=(2, 4, 8, 16, 32, 64)), (0, 0), 3)
    return cv2.resize(ext, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)


def fit_frame(fr, W, Hh):
    """The whole source frame, fitted into the output, over a blurred extension of itself (not darkened)."""
    h, w = fr.shape[:2]
    sc = min(W / w, Hh / h)
    fw, fh = int(w * sc) // 2 * 2, int(h * sc) // 2 * 2
    bg = cv2.GaussianBlur(cv2.resize(fr, (W, Hh)), (0, 0), 25).astype(np.float32)   # 不压暗：只模糊
    fg = cv2.resize(fr, (fw, fh), interpolation=cv2.INTER_AREA)
    x0, y0 = (W - fw) // 2, (Hh - fh) // 2
    bg[y0:y0 + fh, x0:x0 + fw] = fg
    return bg.astype(np.float32)


def main():
    video, npz, out_dir = sys.argv[1:4]
    view = sys.argv[4] if len(sys.argv) > 4 else 'buttons'
    W = int(sys.argv[5]) if len(sys.argv) > 5 else 720
    os.makedirs(out_dir, exist_ok=True)
    d = np.load(npz)
    n, fps = len(d['H']), float(d['fps'])
    rescued = d['rescued'] if 'rescued' in d else np.zeros(n, bool)
    Hcan, status, far = anchor_tracks(d)
    lock_path = sys.argv[6] if len(sys.argv) > 6 else None
    if lock_path:                                  # poses refined by dotlock.py
        Lk = np.load(lock_path)
        Hcan, status, far = list(Lk['Hcan']), Lk['status'], Lk['far']
        print('using locked poses from', lock_path, flush=True)
    # rendering: a held pose (copied from a neighbour across a tracking gap) can be badly
    # wrong when the camera moves, so held frames show the whole original frame instead ...
    far = np.where(np.asarray(status) == 2, np.maximum(far, HOLD_MAX + 1), far).astype(int)
    # ... except short gaps between locked frames: interpolate the pose there (no flicker)
    far_before_fill = far.copy()
    far, n_fill = fill_short_gaps(Hcan, far, SHORT_GAP)
    print(f'short gaps filled by interpolation: {n_fill} frames', flush=True)
    btn_path = sys.argv[7] if len(sys.argv) > 7 else None
    Hcan_b = None
    if btn_path:                                   # separate lock for the button layer
        Hcan_b = list(np.load(btn_path)['Hcan'])
        fill_short_gaps(Hcan_b, far_before_fill, SHORT_GAP)
        print('two layers: buttons from', btn_path, flush=True)
    if lock_path and view != 'screen_only_raw':
        import posefilter                          # 机位不动时，去掉逐帧锁定误差造成的“不必要的回正”
        if posefilter.enabled():
            Hraw = list(Hcan)
            lg_ = lambda s: print(s, flush=True)
            used_ = Lk['used'] if 'used' in Lk.files else None
            if os.environ.get('POSE_FILTER_CAM', '1') != '0':      # 以画面背景量出的相机运动为参照（默认）
                Ccam, cam_ok = posefilter.camera_motion(video, Hcan, log=lg_, ref=os.environ.get('MAIIG_POSE_REF', 'both'))
                if cam_ok.mean() >= 0.8:
                    Hcan = posefilter.smooth_with_camera(Hcan, status, far, Ccam, cam_ok, HOLD_MAX, used=used_, log=lg_)
                else:                              # 背景太少（近拍只有屏幕等）：量不准相机运动，只做时间平滑
                    lg_(f'camera motion measured on only {cam_ok.mean():.0%} of frames: falling back to time-only smoothing')
                    Hcan, _ = posefilter.smooth_poses(Hcan, status, far, HOLD_MAX, log=lg_, used=used_)
            else:
                Hcan, _ = posefilter.smooth_poses(Hcan, status, far, HOLD_MAX, log=lg_, used=used_)
            if Hcan_b is not None:
                Hcan_b = posefilter.apply_to_layer(Hraw, Hcan, Hcan_b)
    A, W, Hh = view_matrix(VIEWS[view], W)
    A_ana, _, _ = view_matrix(VIEWS['screen'], 720)          # analysis space
    RELIEF = None
    if Hcan_b is not None and os.environ.get('RELIEF', 'auto') != '0':
        Lb = np.load(btn_path)
        if 'parallax' in Lb.files or os.environ.get('RELIEF') == '1':
            import jointlock as jl
            import relief as rl
            Gs_all = [np.linalg.inv(h) for h in Hcan]
            okp = np.array([np.isfinite(h).all() for h in Hcan]) & (np.asarray(status) == 0)
            if 'parallax' in Lb.files:
                PAR = np.array(Lb['parallax'], float)
            else:
                PAR = jl.estimate_parallax(np.array(Gs_all), np.array([np.linalg.inv(h) for h in Hcan_b]), okp)[0]
            RELIEF = dict(jl=jl, rl=rl, Gs=Gs_all, w=PAR, ok=okp)
            print('relief rendering: screen / lip / key panel by height (no seam, no EDGE_FIX)', flush=True)
    SA = 720
    print(f'view {view}: {W}x{Hh}; tracked {np.sum(status==0)} (rescued {np.sum(rescued & (status==0))}) '
          f'interpolated {np.sum(status==1)} held {np.sum((status==2)&(far<=HOLD_MAX))} '
          f'not locked {np.sum(far>HOLD_MAX)}', flush=True)

    # canonical coords of analysis pixels and of view pixels
    ya, xa = np.mgrid[0:SA, 0:SA].astype(np.float32)
    ua, va = (xa - A_ana[0, 2]) / A_ana[0, 0], (ya - A_ana[1, 2]) / A_ana[1, 1]
    ra, tha = np.hypot(ua, va), np.arctan2(ua, -va)
    yv, xv = np.mgrid[0:Hh, 0:W].astype(np.float32)
    uv, vv = (xv - A[0, 2]) / A[0, 0], (yv - A[1, 2]) / A[1, 1]
    rv = np.hypot(uv, vv)
    fade = np.clip((GAIN_FADE[1] - rv) / (GAIN_FADE[1] - GAIN_FADE[0]), 0, 1)[..., None]
    seam = ANCHOR_SEAM if ANCHOR else LAYER_SEAM
    wb = np.clip((rv - seam[0]) / (seam[1] - seam[0]), 0, 1).astype(np.float32)[..., None]
    thv = np.arctan2(uv, -vv)
    ux_v, uy_v = uv / np.maximum(rv, 1e-6), vv / np.maximum(rv, 1e-6)
    circ = np.linspace(-np.pi, np.pi, 721)[:-1]
    circ_pts = np.stack([DISPLAY_R * np.sin(circ), -DISPLAY_R * np.cos(circ), np.ones_like(circ)])

    def anchored_maps(i):
        """Source-pixel maps for the button layer, radially re-spaced so that the
        screen edge as the button layer sees it lands exactly on the screen edge
        of the screen layer: no screen content outside the display (no doubled
        edge), no gap; the outer cabinet (r >= ANCHOR_HI) is unchanged."""
        M = Hcan_b[i] @ np.linalg.inv(Hcan[i])          # screen canonical -> button canonical
        q = M @ circ_pts; q = q[:2] / q[2]
        phi = np.arctan2(q[0], -q[1]); rho = np.hypot(q[0], q[1])
        o = np.argsort(phi)
        rho_v = np.interp(thv, phi[o], rho[o], period=2 * np.pi)
        s = np.where(rv >= DISPLAY_R,
                     rho_v + (rv - DISPLAY_R) * (ANCHOR_HI - rho_v) / (ANCHOR_HI - DISPLAY_R),
                     rv * rho_v / DISPLAY_R)
        s = np.where(rv > ANCHOR_HI, rv, s)
        X, Y = ux_v * s, uy_v * s
        Hi = np.linalg.inv(Hcan_b[i])
        w = Hi[2, 0] * X + Hi[2, 1] * Y + Hi[2, 2]
        mx = ((Hi[0, 0] * X + Hi[0, 1] * Y + Hi[0, 2]) / w).astype(np.float32)
        my = ((Hi[1, 0] * X + Hi[1, 1] * Y + Hi[1, 2]) / w).astype(np.float32)
        return mx, my
    # anti-aliased disc of the display (screen_only view)
    disc = np.clip((DISPLAY_R - rv) * A[0, 0] + 0.5, 0, 1).astype(np.float32)[..., None]

    def warp_layers(fr, i, flags=cv2.INTER_LINEAR, need_mask=True):
        """Screen layer inside the display, button layer outside, blended across the bezel."""
        if RELIEF is not None and 'R' in RELIEF:
            G = np.linalg.inv(Hcan[i])
            mx, my = RELIEF['R'].maps(G, RELIEF['w'][i], RELIEF['rc'][i])
            # 画面外复制边缘像素（不用黑色）：插值核碰到原片边界时不会把黑色带进来（成品里那条细黑线）
            out = cv2.remap(fr, mx, my, flags, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
            if not need_mask:
                return out, None, None
            hh, ww = src_shape
            inside = ((mx >= 0) & (mx < ww) & (my >= 0) & (my < hh)).astype(np.float32)
            _, ds = seen_mask(A @ Hcan[i], src_shape, W, Hh)
            return out, inside, ds
        Hs = A @ Hcan[i]
        rs = cv2.warpPerspective(fr, Hs, (W, Hh), flags=flags, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        ms, ds = seen_mask(Hs, src_shape, W, Hh) if need_mask else (None, None)
        if Hcan_b is None:
            return rs, ms, ds
        Hb = A @ Hcan_b[i]
        if ANCHOR:
            mx, my = anchored_maps(i)
            rb = cv2.remap(fr, mx, my, flags, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        else:
            rb = cv2.warpPerspective(fr, Hb, (W, Hh), flags=flags, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        out = rs * (1 - wb) + rb * wb
        if not need_mask:
            return out, None, None
        mb, db = seen_mask(Hb, src_shape, W, Hh)
        w2 = wb[..., 0]
        return out, ms * (1 - w2) + mb * w2, ds * (1 - w2) + db * w2

    # ---- pass 0: reference band for this ring skin
    cap = cv2.VideoCapture(video)
    src_shape = (int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)), int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)))
    pick = set(np.where(status == 0)[0][::max(1, np.sum(status == 0) // 40)])
    lum, cal_fr, cal_i = [], [], []
    for i in range(n):
        okf, fr = cap.read()
        if not okf:
            break
        if i in pick:
            lum.append(cv2.cvtColor(cv2.warpPerspective(fr, A_ana @ Hcan[i], (SA, SA)), cv2.COLOR_BGR2GRAY))
            if RELIEF is not None:
                cal_fr.append(fr); cal_i.append(i)
    lum = np.median(np.array(lum), 0)
    if RELIEF is not None:
        rl_ = RELIEF['rl']
        prof, info = rl_.calibrate(cal_fr, [RELIEF['Gs'][i] for i in cal_i], [RELIEF['w'][i] for i in cal_i],
                                   RELIEF['Gs'], RELIEF['w'], RELIEF['ok'])
        del cal_fr
        RELIEF['R'] = rl_.Relief(VIEWS[view], W, prof)
        RELIEF['rc'] = rl_.crop_radii(RELIEF['Gs'], RELIEF['w'], prof, RELIEF['ok'], fps)
        okr = RELIEF['ok']
        print(f"relief: lip R_L {prof.r_lip:.3f} h {prof.h_lip:.2f} offset {np.round(prof.offset, 3)} "
              f"safety {prof.safety:.3f} ({info.get('note', 'fit resid %.4f' % info.get('resid', 0))}); "
              f"crop radius median {np.median(RELIEF['rc'][okr]) if okr.any() else 1.125:.3f}", flush=True)
        with open(os.path.join(out_dir, 'relief.txt'), 'w') as f:
            f.write(f"r_lip {prof.r_lip:.4f}\nh_lip {prof.h_lip:.4f}\noffset {prof.offset[0]:.4f} {prof.offset[1]:.4f}\n"
                    f"safety {prof.safety:.4f}\ninfo {info}\n")
    best, BAND = -1e9, None
    for a in np.arange(0.88, 1.15, 0.005):
        m = (ra > a) & (ra < a + BAND_WIDTH)
        q = np.array([np.median(lum[m][(tha[m] >= t) & (tha[m] < t + np.pi / 6)])
                      for t in np.arange(-np.pi, np.pi, np.pi / 6)])
        score = np.median(lum[m]) - 50 * np.std(np.log(q + 4))
        if score > best:
            best, BAND = score, (a, a + BAND_WIDTH)
    band = (ra > BAND[0]) & (ra < BAND[1])
    bins = ((tha[band] % (2 * np.pi)) / (2 * np.pi) * NBINS).astype(int)
    ang = (np.arange(NBINS) + 0.5) / NBINS * 2 * np.pi
    AM = np.stack([np.ones(NBINS), np.cos(ang), np.sin(ang)], 1)
    print(f'reference band r = {BAND[0]:.3f}-{BAND[1]:.3f}', flush=True)

    # ---- pass 1: brightness gradient per frame + plate samples in view space
    cap = cv2.VideoCapture(video)
    coef, cw = np.zeros((n, 3, 3)), np.zeros(n)
    sample_at = set(np.where(status == 0)[0][::max(1, np.sum(status == 0) // PLATE_SAMPLES)])
    samples = []
    for i in range(n):
        okf, fr = cap.read()
        if not okf:
            break
        if status[i] != 0:
            continue
        ana = cv2.warpPerspective(fr, A_ana @ Hcan[i], (SA, SA))
        lg = np.log(ana[band].astype(np.float32) + 4.0)
        med = np.full((NBINS, 3), np.nan)
        for b in range(NBINS):
            v = lg[bins == b]
            if len(v) > 10:
                med[b] = np.median(v, 0)
        gb = np.isfinite(med[:, 0])
        if gb.sum() >= NBINS * 0.5:
            for c in range(3):
                sel = gb.copy()
                for _ in range(3):
                    x, *_ = np.linalg.lstsq(AM[sel], med[sel, c], rcond=None)
                    res = np.abs(AM @ x - med[:, c])
                    sel = gb & (res < max(0.12, 2.5 * np.median(res[gb])))
                coef[i, c] = x
            cw[i] = sel.sum() / NBINS
        if i in sample_at and view != 'screen_only':
            rect_s, m, _ = warp_layers(fr, i)
            samples.append((i, np.clip(rect_s, 0, 255).astype(np.uint8), m))
        if i % 1000 == 0:
            print('pass1', i, flush=True)
    sm_coef = gauss_smooth(coef.reshape(n, 9), cw, GAIN_SIGMA, 36).reshape(n, 3, 3)
    lw_ = np.array([0.114, 0.587, 0.299])
    lum_bc = (sm_coef[:, :, 1:] * lw_[None, :, None]).sum(1)
    level = np.exp(np.median(coef[cw > 0, :, 0], 0)) - 4.0
    for c in range(3):
        sm_coef[:, c, 1:] = lum_bc if level[c] < 50 else lum_bc + np.clip(sm_coef[:, c, 1:] - lum_bc, -0.15, 0.15)
    amp = np.hypot(lum_bc[cw > 0, 0], lum_bc[cw > 0, 1])
    print(f'band level (B,G,R) {level.round()}; near/far brightness ratio {np.exp(2*np.median(amp)):.2f}', flush=True)
    rb = (BAND[0] + BAND[1]) / 2

    def gain(i):
        b, c = sm_coef[i, :, 1], sm_coef[i, :, 2]
        f = (b[None, None, :] * (-vv)[..., None] + c[None, None, :] * uv[..., None]) / rb
        return np.exp(-np.clip(f, -0.7, 0.7) * fade).astype(np.float32)

    # plate: weighted median of corrected samples; never-seen areas inpainted
    if not samples:                     # screen_only: no fill from other frames
        samples = []
    stack = np.full((max(1, len(samples)), Hh, W, 3), np.nan, np.float32)
    for k_, (i, rect, m) in enumerate(samples):
        corr = np.clip(rect.astype(np.float32) * gain(i), 0, 255)
        corr[m < 0.99] = np.nan
        stack[k_] = corr
    plate = np.empty((Hh, W, 3), np.float32)
    for y0 in range(0, Hh, 40):
        plate[y0:y0 + 40] = np.nanmedian(stack[:, y0:y0 + 40], 0)
    del stack, samples
    if view == 'screen_only':
        plate[:] = 0.0                  # never used: nothing is filled in this view
    never = ~np.isfinite(plate[..., 0])
    plate = np.nan_to_num(plate, nan=0.0)
    if never.any():
        # 从没拍到的区域：从周围画面自动延伸（多尺度归一化卷积），离边缘越远越模糊；不压暗、不混入黑色
        ext = cv2.GaussianBlur(extend_fill(plate, ~never), (0, 0), 6)    # 再轻微模糊，去掉延伸的条纹
        nm = cv2.GaussianBlur(never.astype(np.float32), (0, 0), 3)[..., None]
        plate = plate * (1 - nm) + ext * nm
    cv2.imwrite(os.path.join(out_dir, 'plate.png'), plate.astype(np.uint8))

    names = ['tracked', 'interpolated', 'held']
    with open(os.path.join(out_dir, 'quality.csv'), 'w') as f:
        f.write('frame,status,rescued,inliers,rms\n')
        for i in range(n):
            st = 'not_locked' if far[i] > HOLD_MAX else names[status[i]]
            f.write(f"{i},{st},{int(rescued[i])},{d['inliers'][i]},{d['rms'][i]:.3f}\n")

    # ---- pass 2: render
    cap = cv2.VideoCapture(video)
    lw = int(round(src_shape[1] * Hh / src_shape[0])) // 2 * 2

    def enc(path, w, h):
        return subprocess.Popen(
            ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24',
             '-s', f'{w}x{h}', '-r', f'{fps}', '-i', '-', '-i', video,
             '-map', '0:v', '-map', '1:a?', *_META, '-c:v', 'libx264', '-preset', 'veryfast',
             '-crf', '20', '-pix_fmt', 'yuv420p', '-color_primaries', 'bt709',
             '-color_trc', 'bt709', '-colorspace', 'bt709', '-c:a', 'aac', '-b:a', '160k',
             '-shortest', path], stdin=subprocess.PIPE)

    e1 = enc(os.path.join(out_dir, 'rectified.mp4'), W, Hh)
    e2 = enc(os.path.join(out_dir, 'compare.mp4'), lw + W, Hh)
    x0, x1, y0, y1 = VIEWS[view]
    box = np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
    circ = np.float32([[np.sin(a), -np.cos(a)] for a in np.linspace(0, 2 * np.pi, 120)])
    col = [(80, 220, 80), (0, 200, 255), (60, 60, 255)]
    last_g = int(np.argmax(cw > 0))
    if view == 'screen_only':
        # a screen that is partly outside the camera picture is not shown at all:
        # those frames fade out like unlocked ones (no half screens)
        dmask = (rv < DISPLAY_R)
        cut = np.zeros(n, bool)
        for i in range(n):
            if far[i] > HOLD_MAX:
                continue
            # only "outside the camera picture" counts; a far side seen at a steep angle is fine
            m, _ = seen_mask(A @ Hcan[i], src_shape, W, Hh, min_density=0.0)
            cut[i] = 1 - m[dmask].mean() > MAX_UNSEEN
        # isolated frames would flicker: only runs of >= 6 frames are faded out
        n_cut, i = 0, 0
        while i < n:
            if cut[i]:
                j = i
                while j < n and cut[j]:
                    j += 1
                if j - i >= 6:
                    far[i:j] = HOLD_MAX + 1; n_cut += j - i
                i = j
            else:
                i += 1
        print(f'screen_only: frames with the screen partly out of picture (faded out): {n_cut}', flush=True)
    nl = np.where(far > HOLD_MAX)[0]
    dist_nl = np.full(n, 99)
    if len(nl):
        dist_nl = np.min(np.abs(np.arange(n)[:, None] - nl[None, :]), axis=1)
    EF = None
    if os.environ.get('EDGE_FIX') and RELIEF is None:
        # symmetric crop of the screen edge for oblique shots (see edgecrop.py)
        from edgecrop import EdgeFix
        EF = EdgeFix(dict(np.load(os.environ['EDGE_FIX'])), view, W, Hh)
        print('edge fix:', os.environ['EDGE_FIX'], flush=True)
    # 亮度增益用的“最近一个有增益的帧”：先算好，这样每帧可以独立渲染（多线程）
    last_g_arr = np.zeros(n, int)
    for i in range(n):
        if far[i] <= HOLD_MAX and cw[i] > 0:
            last_g = i
        last_g_arr[i] = last_g

    def render_one(i, fr):
        if far[i] > HOLD_MAX:
            # cannot place the cabinet: show the whole original frame instead of a placeholder
            rect = fit_frame(fr, W, Hh).astype(np.uint8)
            left = cv2.resize(fr, (lw, Hh), interpolation=cv2.INTER_AREA)
            cv2.putText(left, f'{i}  original', (10, 30), 0, 0.8, (60, 60, 255), 2)
        else:
            rect, m, dens = warp_layers(fr, i, cv2.INTER_LANCZOS4)
            rect *= gain(i if cw[i] > 0 else last_g_arr[i])
            amt = np.clip(0.9 * (1.0 - dens), 0.0, 0.7)[..., None]
            rect = rect + amt * (rect - cv2.GaussianBlur(rect, (0, 0), 1.6))
            if view == 'screen_only':
                # inside the display: what the camera saw; a part it did not see (out of picture)
                # is filled by blurring the visible screen outwards (no black patch). Outside the disc stays black.
                dsk = disc if RELIEF is None else RELIEF['R'].screen_mask(RELIEF['rc'][i])[..., None]
                mm = np.clip(m, 0, 1)
                if (mm[dsk[..., 0] > 0.5] < 0.99).mean() > 0.002:
                    rect = rect * mm[..., None] + unseen_fill(rect, mm) * (1 - mm[..., None])
                rect = rect * dsk
                if EF is not None:
                    rect = EF(rect)
                if dist_nl[i] <= FADE:                  # soft transition to/from the whole original frame
                    a = dist_nl[i] / (FADE + 1)
                    rect = rect * a + fit_frame(fr, W, Hh) * (1 - a)
            else:
                if m.min() < 0.99:
                    a = cv2.GaussianBlur(np.clip(m * 1.15 - 0.15, 0, 1), (0, 0), 5)[..., None]
                    rect = rect * a + plate * (1 - a)
                if EF is not None:
                    rect = EF(rect)
                if dist_nl[i] <= FADE:                      # soft transition to/from the original frame
                    a = dist_nl[i] / (FADE + 1)
                    rect = rect * a + fit_frame(fr, W, Hh) * (1 - a)
            rect = np.clip(rect, 0, 255).astype(np.uint8)
            left = fr.copy()
            Hi = np.linalg.inv(Hcan[i])
            cv2.polylines(left, [cv2.perspectiveTransform(circ[None], Hi)[0].astype(np.int32)], True, col[status[i]], 4)
            bx = cv2.perspectiveTransform(box[None], Hi)[0]
            if np.all(np.isfinite(bx)) and np.abs(bx).max() < 2e4:
                cv2.polylines(left, [bx.astype(np.int32)], True, (255, 255, 255), 2)
            left = cv2.resize(left, (lw, Hh), interpolation=cv2.INTER_AREA)
            cv2.putText(left, f'{i}  {names[status[i]]}', (10, 30), 0, 0.8, col[status[i]], 2)
        return rect, left

    # 逐帧渲染互不依赖：线程池并行（OpenCV / numpy 的重运算会释放 GIL），按帧号顺序写出
    import parallel
    from concurrent.futures import ThreadPoolExecutor
    from collections import deque
    nth = parallel.jobs()
    t_r = time.time()
    with ThreadPoolExecutor(max_workers=nth) as ex:
        q = deque()

        def flush_one():
            i_, fut = q.popleft()
            rect, left = fut.result()
            if livepreview.want():                  # 处理画面（默认关闭）：左原片 + 右成品
                livepreview.save(np.hstack([left, rect]), f'render  frame {i_}')
            e1.stdin.write(rect.tobytes())
            e2.stdin.write(np.hstack([left, rect]).tobytes())
            if i_ % 500 == 0:
                print('render', i_, flush=True)
        for i in range(n):
            okf, fr = cap.read()
            if not okf:
                break
            parallel.progress(i + 1, n, lo=0.3, hi=1.0)
            q.append((i, ex.submit(render_one, i, fr)))
            if len(q) >= 2 * nth:
                flush_one()
        while q:
            flush_one()
    print(f'rendered in {time.time() - t_r:.0f}s ({nth} threads)', flush=True)
    for e in (e1, e2):
        e.stdin.close(); e.wait()
    print('done')


if __name__ == '__main__':
    main()
