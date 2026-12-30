"""Render v2: no black frames, left/right brightness + tint correction,
far-side sharpening, and fill of areas the camera did not see.

usage: python render2.py sdr_video.mp4 track.npz out_dir [size]
  sdr_video: same frames as the tracked video, already tone-mapped to SDR
writes rectified.mp4, compare.mp4, quality.csv, plate.png
"""
import os, sys, subprocess
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np

MAX_GAP = 20          # frames; shorter gaps are interpolated, longer ones held
HOLD_MAX = 15         # held this many frames past a good pose; after that show the plate
SIGMA = 1.0           # pose smoothing (frames)
SPIKE_OUT_PX = 8.0
WEAK_INLIERS = 25
BAND = None          # chosen per video: brightest ring band the screen draws (uniform in angle)
BAND_WIDTH = 0.03
NBINS = 72
GAIN_SIGMA = 12.0     # frames, temporal smoothing of the brightness gradient
PLATE_SAMPLES = 160


def gauss_smooth(x, w, sigma, rad):
    k = np.arange(-rad, rad + 1)
    g = np.exp(-0.5 * (k / sigma) ** 2)
    n = len(x)
    out = np.empty_like(x)
    for i in range(n):
        js = np.clip(i + k, 0, n - 1)
        ww = g * w[js]
        out[i] = (x[js] * ww[:, None]).sum(0) / max(ww.sum(), 1e-9)
    return out


def poses(d, S, RO):
    Hs, scale, T, RT = d['H'], float(d['scale']), int(d['T']), float(d['RT'])
    n = len(Hs)
    K = np.array([[RT, 0, T / 2], [0, RT, T / 2], [0, 0, 1]])
    D = np.diag([scale, scale, 1.0])
    anchors = np.float32([[-1.2, -1.2], [1.2, -1.2], [1.2, 1.2], [-1.2, 1.2]])
    P = np.full((n, 4, 2), np.nan)
    for i in range(n):
        if np.isfinite(Hs[i, 0, 0]):
            Hc = np.linalg.inv(K) @ Hs[i] @ D
            P[i] = cv2.perspectiveTransform(anchors[None], np.linalg.inv(Hc))[0]
    raw_ok = np.isfinite(P[:, 0, 0])
    ok = raw_ok.copy()
    flat = P.reshape(n, 8)
    inl = d['inliers']
    size = np.full(n, np.nan)
    size[raw_ok] = np.linalg.norm(P[raw_ok, 1] - P[raw_ok, 0], axis=1)
    to_out = 2.4 * RO / size
    for _ in range(2):
        for i in range(1, n - 1):
            if not ok[i] or inl[i] >= WEAK_INLIERS:
                continue
            nb = [j for j in (i - 1, i + 1) if ok[j]]
            if not nb:
                continue
            dev = np.max(np.linalg.norm((flat[i] - np.mean([flat[j] for j in nb], 0)).reshape(4, 2), axis=1)) * to_out[i]
            if dev > SPIKE_OUT_PX:
                ok[i] = False
    status = np.where(ok, 0, 3)          # 0 tracked 1 interpolated 2 held 3 none
    filled = np.full_like(flat, np.nan)
    good = np.where(ok)[0]
    filled[good] = flat[good]
    for a, b in zip(good[:-1], good[1:]):
        if 1 < b - a <= MAX_GAP + 1:
            w = (np.arange(a + 1, b) - a) / (b - a)
            filled[a + 1:b] = flat[a] * (1 - w[:, None]) + flat[b] * w[:, None]
            status[a + 1:b] = 1
    # long gaps and the ends: hold the nearest good pose (never a black frame)
    far = np.zeros(n, int)
    for i in np.where(status == 3)[0]:
        j = good[np.argmin(np.abs(good - i))]
        filled[i] = flat[j]
        status[i] = 2
        far[i] = abs(j - i)
    w_all = np.where(status == 0, np.clip(inl / 40.0, 0.15, 1.0), 0.1)
    w_all[status == 2] = 1.0
    sm = filled.copy()
    k = np.arange(-4, 5)
    g = np.exp(-0.5 * (k / SIGMA) ** 2)
    # smooth inside runs of (tracked|interpolated); held frames stay as they are
    live = status < 2
    segs = np.split(np.arange(n), np.where(np.diff(live.astype(int)) != 0)[0] + 1)
    for seg in segs:
        if not live[seg[0]] or len(seg) < 3:
            continue
        for i in seg:
            js = np.clip(i + k, seg[0], seg[-1])
            w = g * w_all[js]
            sm[i] = (filled[js] * w[:, None]).sum(0) / w.sum()
    dst = np.float32(S / 2 + RO * anchors)
    Hout = [cv2.getPerspectiveTransform(np.float32(sm[i].reshape(4, 2)), dst) for i in range(n)]
    return Hout, status, ok, raw_ok, far


def density_map(Hout, S, step=24):
    """Source px per output px (geometric mean of the two axes), coarse grid."""
    Hi = np.linalg.inv(Hout)
    ys, xs = np.mgrid[0:S:step, 0:S:step].astype(np.float32)
    p = np.stack([xs.ravel(), ys.ravel()], 1)[None]
    q0 = cv2.perspectiveTransform(p, Hi)[0]
    qx = cv2.perspectiveTransform(p + np.float32([1, 0]), Hi)[0]
    qy = cv2.perspectiveTransform(p + np.float32([0, 1]), Hi)[0]
    a = np.linalg.norm(qx - q0, axis=1) * np.linalg.norm(qy - q0, axis=1)
    m = np.sqrt(a).reshape(xs.shape)
    return cv2.resize(m, (S, S), interpolation=cv2.INTER_LINEAR)


def main():
    video, npz, out_dir = sys.argv[1], sys.argv[2], sys.argv[3]
    S = int(sys.argv[4]) if len(sys.argv) > 4 else 720
    RO = S * 0.345
    os.makedirs(out_dir, exist_ok=True)
    d = np.load(npz)
    n, fps = len(d['H']), float(d['fps'])
    Hout, status, ok, raw_ok, far = poses(d, S, RO)
    rescued = d['rescued'] if 'rescued' in d else np.zeros(n, bool)
    print(f'tracked {np.sum(status==0)} (rescued {np.sum(rescued & (status==0))}) '
          f'interpolated {np.sum(status==1)} held {np.sum((status==2)&(far<=HOLD_MAX))} '
          f'not locked {np.sum(far>HOLD_MAX)}', flush=True)

    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    ux, uy = (xx - S / 2) / RO, (yy - S / 2) / RO
    r = np.hypot(ux, uy)

    # ---- pass 0: pick the reference band for this video's ring skin
    cap = cv2.VideoCapture(video)
    pick = set(np.where(status == 0)[0][::max(1, np.sum(status == 0) // 40)])
    lum = []
    for i in range(n):
        okf, fr = cap.read()
        if not okf:
            break
        if i in pick:
            rect = cv2.warpPerspective(fr, Hout[i], (S, S))
            lum.append(cv2.cvtColor(rect, cv2.COLOR_BGR2GRAY))
    lum = np.median(np.array(lum), 0)
    best, BAND = -1, None
    for a in np.arange(0.88, 1.15, 0.005):
        m = (r > a) & (r < a + BAND_WIDTH)
        th0 = np.arctan2(ux[m], -uy[m])
        # brightness, minus a penalty for patchiness around the ring
        q = np.array([np.median(lum[m][(th0 >= t) & (th0 < t + np.pi / 6)])
                      for t in np.arange(-np.pi, np.pi, np.pi / 6)])
        score = np.median(lum[m]) - 0.5 * np.std(np.log(q + 4)) * 100
        if score > best:
            best, BAND = score, (a, a + BAND_WIDTH)
    print(f'reference band r = {BAND[0]:.3f}-{BAND[1]:.3f}', flush=True)
    th = np.arctan2(ux, -uy)                      # clockwise from top
    band = (r > BAND[0]) & (r < BAND[1])
    bins = ((th[band] % (2 * np.pi)) / (2 * np.pi) * NBINS).astype(int)
    cos_b = np.cos((np.arange(NBINS) + 0.5) / NBINS * 2 * np.pi)
    sin_b = np.sin((np.arange(NBINS) + 0.5) / NBINS * 2 * np.pi)
    A = np.stack([np.ones(NBINS), cos_b, sin_b], 1)

    # ---- pass 1: brightness gradient per frame + background plate samples
    cap = cv2.VideoCapture(video)
    coef = np.zeros((n, 3, 3))       # per channel: a, b (cos), c (sin) in log space
    cw = np.zeros(n)
    sample_at = set(np.linspace(0, n - 1, PLATE_SAMPLES * 2).astype(int))
    samples = []
    for i in range(n):
        okf, fr = cap.read()
        if not okf:
            break
        if status[i] != 0:
            continue
        rect = cv2.warpPerspective(fr, Hout[i], (S, S), flags=cv2.INTER_LINEAR)
        lg = np.log(rect[band].astype(np.float32) + 4.0)
        med = np.full((NBINS, 3), np.nan)
        for b in range(NBINS):
            v = lg[bins == b]
            if len(v) > 10:
                med[b] = np.median(v, 0)
        good_b = np.isfinite(med[:, 0])
        if good_b.sum() < NBINS * 0.5:
            continue
        for c in range(3):
            y = med[:, c]
            sel = good_b.copy()
            for _ in range(3):                    # robust: drop bins far off the fit
                x, *_ = np.linalg.lstsq(A[sel], y[sel], rcond=None)
                res = np.abs(A @ x - y)
                sel = good_b & (res < max(0.12, 2.5 * np.median(res[good_b])))
            coef[i, c] = x
        cw[i] = sel.sum() / NBINS
        if i in sample_at and len(samples) < PLATE_SAMPLES:
            valid = cv2.warpPerspective(np.full(fr.shape[:2], 255, np.uint8), Hout[i], (S, S),
                                        flags=cv2.INTER_NEAREST)
            samples.append((i, rect, valid))
        if i % 1000 == 0:
            print('pass1', i, flush=True)
    sm_coef = gauss_smooth(coef.reshape(n, 9), cw, GAIN_SIGMA, 36).reshape(n, 3, 3)
    # a channel that is dim in the band (e.g. blue on an orange ring) gives a
    # noisy gradient: use the luminance gradient there, and keep every
    # channel's gradient within a margin of the luminance gradient
    lw_ = np.array([0.114, 0.587, 0.299])
    lum_bc = (sm_coef[:, :, 1:] * lw_[None, :, None]).sum(1)          # n x 2
    level = np.exp(np.median(coef[cw > 0, :, 0], 0)) - 4.0            # per channel
    for c in range(3):
        if level[c] < 50:
            sm_coef[:, c, 1:] = lum_bc
        else:
            sm_coef[:, c, 1:] = lum_bc + np.clip(sm_coef[:, c, 1:] - lum_bc, -0.15, 0.15)
    print('band level per channel (B,G,R):', level.round(), flush=True)
    for c, name in enumerate('BGR'):
        amp = np.hypot(sm_coef[cw > 0, c, 1], sm_coef[cw > 0, c, 2])
        print(f'{name}: brightness ratio near/far side median {np.exp(2*np.median(amp)):.2f}')

    def gain(i):
        """Per-channel gain field that flattens the first-harmonic gradient."""
        b, c = sm_coef[i, :, 1], sm_coef[i, :, 2]
        # on the band, cos(th) = -uy/r and sin(th) = ux/r with r ~ band radius
        rb = (BAND[0] + BAND[1]) / 2
        f = (b[None, None, :] * (-uy)[..., None] + c[None, None, :] * ux[..., None]) / rb
        f = np.clip(f, -0.7, 0.7)
        # neutralise the colour tint the gradient carries, keep mean brightness
        return np.exp(-f).astype(np.float32)

    # plate: median of gain-corrected samples, valid pixels only
    stack = np.full((len(samples), S, S, 3), np.nan, np.float32)
    for k_, (i, rect, valid) in enumerate(samples):
        corr = np.clip(rect.astype(np.float32) * gain(i), 0, 255)
        corr[valid < 128] = np.nan
        stack[k_] = corr
    plate = np.empty((S, S, 3), np.float32)
    for y0 in range(0, S, 60):
        plate[y0:y0 + 60] = np.nanmedian(stack[:, y0:y0 + 60], 0)
    plate = np.nan_to_num(plate, nan=0.0)
    del stack, samples
    cv2.imwrite(os.path.join(out_dir, 'plate.png'), plate.astype(np.uint8))

    with open(os.path.join(out_dir, 'quality.csv'), 'w') as f:
        f.write('frame,status,rescued,inliers,rms\n')
        for i in range(n):
            f.write(f"{i},{'not_locked' if far[i] > HOLD_MAX else ['tracked','interpolated','held'][status[i]]},{int(rescued[i])},"
                    f"{d['inliers'][i]},{d['rms'][i]:.3f}\n")

    # ---- pass 2: render
    cap = cv2.VideoCapture(video)
    W0, H0 = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    lw = int(round(W0 * S / H0)) // 2 * 2

    def enc(path, w, h):
        return subprocess.Popen(
            ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24',
             '-s', f'{w}x{h}', '-r', f'{fps}', '-i', '-', '-i', video,
             '-map', '0:v', '-map', '1:a?', '-c:v', 'libx264', '-preset', 'veryfast',
             '-crf', '20', '-pix_fmt', 'yuv420p', '-color_primaries', 'bt709',
             '-color_trc', 'bt709', '-colorspace', 'bt709', '-c:a', 'aac', '-b:a', '160k',
             '-shortest', path], stdin=subprocess.PIPE)

    e1 = enc(os.path.join(out_dir, 'rectified.mp4'), S, S)
    e2 = enc(os.path.join(out_dir, 'compare.mp4'), lw + S, S)
    ring = np.float32([[np.sin(a), -np.cos(a)] for a in np.deg2rad(22.5 + 45 * np.arange(8))])
    circ = np.float32([[np.sin(a), -np.cos(a)] for a in np.linspace(0, 2 * np.pi, 120)])
    col = [(80, 220, 80), (0, 200, 255), (60, 60, 255)]
    label = ['tracked', 'interpolated', 'held']
    last_gain_i = int(np.argmax(cw > 0))
    for i in range(n):
        okf, fr = cap.read()
        if not okf:
            break
        if far[i] > HOLD_MAX:
            # camera is elsewhere: show the static cabinet, clearly marked
            rect = (plate * 0.55).astype(np.uint8)
            cv2.putText(rect, 'NOT LOCKED', (S // 2 - 110, S // 2 + 12), 0, 1.2, (230, 230, 230), 3)
            e1.stdin.write(rect.tobytes())
            left = cv2.resize(fr, (lw, S), interpolation=cv2.INTER_AREA)
            cv2.putText(left, f'{i}  not locked', (10, 30), 0, 0.8, (60, 60, 255), 2)
            e2.stdin.write(np.hstack([left, rect]).tobytes())
            continue
        rect = cv2.warpPerspective(fr, Hout[i], (S, S), flags=cv2.INTER_LANCZOS4).astype(np.float32)
        if cw[i] > 0:
            last_gain_i = i
        rect *= gain(i if cw[i] > 0 else last_gain_i)
        # sharpen where the source was sampled sparsely (far side)
        dens = density_map(Hout[i], S)
        amt = np.clip(0.9 * (1.0 - dens), 0.0, 0.7)[..., None]
        blur = cv2.GaussianBlur(rect, (0, 0), 1.6)
        rect = rect + amt * (rect - blur)
        # fill what the camera did not see from the background plate
        valid = cv2.warpPerspective(np.full(fr.shape[:2], 255, np.uint8), Hout[i], (S, S),
                                    flags=cv2.INTER_NEAREST)
        if valid.min() < 255:
            a = cv2.GaussianBlur(cv2.erode(valid, np.ones((7, 7), np.uint8)).astype(np.float32) / 255,
                                 (0, 0), 4)[..., None]
            rect = rect * a + plate * (1 - a)
        rect = np.clip(rect, 0, 255).astype(np.uint8)
        e1.stdin.write(rect.tobytes())
        left = fr.copy()
        Hi = np.linalg.inv(Hout[i])
        c = cv2.perspectiveTransform((S / 2 + RO * circ)[None], Hi)[0]
        cv2.polylines(left, [c.astype(np.int32)], True, col[status[i]], 4)
        for p in cv2.perspectiveTransform((S / 2 + RO * ring)[None], Hi)[0]:
            cv2.circle(left, tuple(int(v) for v in p), 12, col[status[i]], 3)
        left = cv2.resize(left, (lw, S), interpolation=cv2.INTER_AREA)
        cv2.putText(left, f'{i}  {label[status[i]]}', (10, 30), 0, 0.8, col[status[i]], 2)
        e2.stdin.write(np.hstack([left, rect]).tobytes())
        if i % 500 == 0:
            print('render', i, flush=True)
    for e in (e1, e2):
        e.stdin.close(); e.wait()
    print('done')


if __name__ == '__main__':
    main()
