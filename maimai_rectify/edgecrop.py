"""Symmetric crop of the screen edge for oblique shots.

Seen at an angle, the black lip around the maimai display hides a strip of the
screen on the near side and exposes the dark inner wall on the far side, so
after rectification one side of the screen looks cut and the other has an
extra black band. Geometrically the lip edge is a circle seen off-centre: in
the rectified picture (polar coords) it is a sinusoid  r_lip(t) = a + b sin t - c cos t.

measure: find r_lip(t) on the median of a cabinet render (dark -> light step
         from screen/wall to the lip, r 1.00-1.30), fit the sinusoid robustly.
compose: per output pixel (static per clip)
         r < r_c                : rectified picture (screen), r_c = min r_lip - margin
         r_c .. R_B=r_c+RING_W  : thin uniform black bezel ring (feathered)
         R_B .. R_HI            : outer picture re-spaced so the lip edge (or
                                  the display edge where the lip is inside it)
                                  starts at R_B: the far-side wall disappears
         r >= R_HI              : unchanged
         screen_only view       : disc of radius r_c, black outside.

usage: python edgecrop.py measure cabinet_render.mp4 out.npz [debug_polar.jpg]
       python edgecrop.py post in.mp4 view fix.npz out.mp4     (re-encode a render)
render3 applies it in-line when EDGE_FIX=fix.npz.
"""
import os, sys, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np

RING_W, R_HI, MARGIN, FEATHER = float(os.environ.get("EDGE_RING_W", 0.0)), 1.75, 0.012, 0.010   # optional black bezel ring width (default none: the outer picture starts right at the crop)
MIN_OFF = 0.03     # the skin's own border rings are concentric; a lip seen at an angle is not
MIN_COVER = 0.20
DARK_PCT = 30      # 'dark' = below this percentile of the polar strip   # below this angular support the fit is not trusted -> no crop
RS = np.arange(1.00, 1.30, 0.002)
TH = np.radians(np.arange(0, 360, 1.0))


def views():
    import render3 as r3
    return r3.VIEWS


def polar(med, view='cabinet'):
    x0, x1, y0, y1 = views()[view]
    H, W = med.shape[:2]
    R = W / (x1 - x0); c = (-x0 * R, -y0 * R)
    X = (c[0] + np.outer(np.sin(TH), RS) * R).astype(np.float32)
    Y = (c[1] - np.outer(np.cos(TH), RS) * R).astype(np.float32)
    g = cv2.cvtColor(med, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return cv2.remap(g, X, Y, cv2.INTER_LINEAR)


def candidates(P, k=3, rmin=1.0, rmax=1.3):
    """per angle: radii of the strongest dark->light steps."""
    Ps = cv2.GaussianBlur(P, (0, 0), sigmaX=2.0, sigmaY=6.0)   # x = radius, y = angle (6 deg: washes out zigzag skin borders)
    G = np.gradient(Ps, axis=1)
    dark = np.percentile(Ps, DARK_PCT)
    inner = cv2.blur(Ps, (13, 1))          # mean over ~0.026 ring radii
    out = []
    for i, row in enumerate(G):
        # the lip edge is where a *dark* band (wall / unlit screen rim) turns into the lit lip
        pk = [j for j in range(9, len(row) - 2) if row[j] > 0 and row[j] >= row[j - 1] and row[j] >= row[j + 1]
              and inner[i, j - 8] < dark]
        pk = [j for j in pk if rmin <= RS[j] <= rmax]
        pk = sorted(pk, key=lambda j: -row[j])[:k]
        out += [(i, RS[j], row[j]) for j in pk]
    return np.array(out)


def crescent(P):
    """per angle: outer end of the dark band (inner wall) that starts at the display
    edge; this band only exists on the far side. Returns (angle_idx, r_end, strength)."""
    Ps = cv2.GaussianBlur(P, (0, 0), sigmaX=1.5, sigmaY=4.0)
    dark = np.percentile(Ps, DARK_PCT)
    out = []
    j0 = np.searchsorted(RS, 1.115); j1 = np.searchsorted(RS, 1.145)
    for i, row in enumerate(Ps):
        starts = [j for j in range(j0, j1) if row[j] < dark]
        if not starts:
            continue
        j = starts[0]
        while j < len(row) - 1 and row[j] < dark:
            j += 1
        if RS[j] - 1.125 < 0.012:
            continue
        step = row[min(j + 6, len(row) - 1)] - row[max(j - 6, 0)]
        out.append((i, RS[j], max(step, 1.0)))
    return np.array(out) if out else np.zeros((0, 3))


def fit_sinusoid(C, iters=600, tol=0.012, seed=0):
    rng = np.random.default_rng(seed)
    t = TH[C[:, 0].astype(int)]; r = C[:, 1]; w = C[:, 2]
    A = np.column_stack([np.ones_like(t), np.sin(t), -np.cos(t)])
    best = (-1, None)
    for _ in range(iters):
        s = rng.choice(len(C), 3, replace=False)
        try:
            p = np.linalg.solve(A[s], r[s])
        except np.linalg.LinAlgError:
            continue
        off = np.hypot(p[1], p[2])
        # off-centre, and on the far side it must reach past the display edge (that is where the wall shows)
        if not (1.0 < p[0] < 1.3 and MIN_OFF <= off < 0.2 and p[0] + off >= 1.14):
            continue
        inl = np.abs(A @ p - r) < tol
        # count distinct angles supporting it, weighted by edge strength
        # one vote per angle (the strongest supporting step there), weighted by step strength:
        # the wall->lip step is a big dark-to-light jump, skin decorations are weaker
        per = np.zeros(360); np.maximum.at(per, C[inl, 0].astype(int), w[inl])
        score = (per ** 2).sum()
        if score > best[0]:
            best = (score, inl)
    inl = best[1]
    p, *_ = np.linalg.lstsq(A[inl] * w[inl, None], r[inl] * w[inl], rcond=None)
    cover = len(np.unique(C[inl, 0])) / 360
    return p, cover


def r_lip(p, t):
    return p[0] + p[1] * np.sin(t) - p[2] * np.cos(t)


def cmd_measure(a):
    from concentric import median_image
    med = median_image(a[0])
    P = polar(med)
    C = crescent(P)
    print(f'  wall visible (dark band) at {len(C)} of 360 angles')
    if len(C) < 180:      # wall not clearly darker than the rest: use dark->light steps just outside the display
        E = candidates(P, k=2, rmin=1.135, rmax=1.24)
        C = E if len(C) == 0 else np.vstack([C, E])
    if len(C) >= 30:
        p, cover = fit_sinusoid(C, tol=0.015)
        cover = max(cover, 0.5) if cover >= 0.25 else cover   # only the far side can show it
    else:
        p, cover = np.array([1.125, 0.0, 0.0]), 0.0
    if cover < MIN_COVER:
        print('  lip edge not found reliably (frontal shot?) -> no crop')
        p = np.array([1.125, 0.0, 0.0])
    rl = r_lip(p, TH)
    r_c = min(1.125, rl.min()) - MARGIN
    print(f'{a[0]}: lip edge r = {p[0]:.3f} {p[1]:+.3f}*x {p[2]:+.3f}*y  (off-centre {np.hypot(p[1], p[2]):.3f},'
          f' range {rl.min():.3f}-{rl.max():.3f}, angular coverage {cover:.0%})  -> screen crop radius {r_c:.3f}')
    np.savez(a[1], lip=p, r_c=r_c, cover=cover)
    if len(a) > 2:
        im = cv2.cvtColor(np.clip(P, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
        im = cv2.resize(im, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)
        for i, r, _ in C:
            cv2.circle(im, (int((r - 1.0) / 0.002 * 2), int(i * 2)), 1, (0, 0, 255), -1)
        for i in range(360):
            cv2.circle(im, (int((rl[i] - 1.0) / 0.002 * 2), i * 2), 1, (0, 255, 0), -1)
        x = int((r_c - 1.0) / 0.002 * 2); cv2.line(im, (x, 0), (x, im.shape[0]), (0, 255, 255), 1)
        x = int((1.125 - 1.0) / 0.002 * 2); cv2.line(im, (x, 0), (x, im.shape[0]), (255, 255, 0), 1)
        cv2.imwrite(a[2], im)


class EdgeFix:
    """static per-clip compositor in output pixel space"""

    def __init__(self, fix, view, W, H):
        x0, x1, y0, y1 = views()[view]
        R = W / (x1 - x0)
        p = fix['lip']; r_c = float(fix['r_c'])
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        X = xx / R + x0; Y = yy / R + y0
        r = np.hypot(X, Y); t = np.arctan2(X, -Y)
        ux, uy = X / np.maximum(r, 1e-6), Y / np.maximum(r, 1e-6)
        self.screen_only = view == 'screen_only'
        R_B = r_c + RING_W
        w_scr = np.clip((r_c - r) / FEATHER + 0.5, 0, 1)
        if self.screen_only:
            self.w_img = w_scr[..., None].astype(np.float32)
            self.mx = self.my = None
            return
        start = np.maximum(r_lip(p, t), 1.125)          # where the outer picture really starts
        s = start + (r - R_B) * (R_HI - start) / (R_HI - R_B)
        s = np.where(r >= R_HI, r, s)
        s = np.where(r < R_B, r, s)
        self.mx = ((ux * s - x0) * R).astype(np.float32)
        self.my = ((uy * s - y0) * R).astype(np.float32)
        w_out = np.clip((r - R_B) / FEATHER + 0.5, 0, 1)
        self.w_img = w_scr[..., None].astype(np.float32)          # screen part, unchanged pixels
        self.w_out = w_out[..., None].astype(np.float32)          # re-spaced outer part
        self.bezel = np.array([12, 10, 14], np.float32)            # near-black, slightly cool

    def __call__(self, frame):
        """uint8 in -> uint8 out; float32 in -> float32 out"""
        is_u8 = frame.dtype == np.uint8
        f = frame.astype(np.float32)
        if self.screen_only:
            o = f * self.w_img
        else:
            outer = cv2.remap(f, self.mx, self.my, cv2.INTER_LINEAR)
            ring = np.clip(1 - self.w_img - self.w_out, 0, 1)
            o = f * self.w_img + outer * self.w_out + self.bezel * ring
        return np.clip(o, 0, 255).astype(np.uint8) if is_u8 else o


def cmd_post(a):
    src, view, fix, dst = a[0], a[1], dict(np.load(a[2])), a[3]
    cap = cv2.VideoCapture(src); fps = cap.get(cv2.CAP_PROP_FPS)
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    ef = EdgeFix(fix, view, W, H)
    ff = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24',
                           '-s', f'{W}x{H}', '-r', str(fps), '-i', '-', '-i', src, '-map', '0:v', '-map', '1:a?',
                           '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p',
                           '-c:a', 'copy', dst], stdin=subprocess.PIPE)
    n = 0
    while True:
        ok, f = cap.read()
        if not ok:
            break
        ff.stdin.write(ef(f).tobytes()); n += 1
    ff.stdin.close(); ff.wait()
    print('wrote', dst, n, 'frames')


if __name__ == '__main__':
    {'measure': cmd_measure, 'post': cmd_post}[sys.argv[1]](sys.argv[2:])
