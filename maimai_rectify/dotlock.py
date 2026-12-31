"""8-dot lock: pin the 8 judgement-ring dots to fixed output positions.

After tracking, each frame is warped into the front-on analysis view; each of
the 8 dots is found by normalised cross-correlation against a per-dot template
(median of many frames) with sub-pixel peak refinement. Dots hidden by hands or
effects score low and are skipped. A small correction (homography with >= 6
dots, affine with 4-5, similarity with 2-3) moves the found dots onto their
fixed positions. Corrections are smoothed lightly over time (the correction,
not the camera motion, so fast handheld moves do not lag).

usage: python dotlock.py sdr_video.mp4 track2.npz out.npz [--eval] [--init earlier_lock.npz]
       [--joint parallax.npz [--joint-buttons outB.npz]]
  --joint: 内外圈联合锁定（jointlock.py）。parallax.npz 是带 'parallax' 字段的锁定文件（jointlock.py fuse 的输出），
           每帧用屏幕层找判定点、用“屏幕层 + 视差”找按键，两者一起解同一个屏幕单应；
           --joint-buttons 同时写出严格一致的按键层（= 屏幕层 + 视差），给 render3.py 当 button_lock。
writes out.npz with Hcan (canonical poses) + status/far, and prints the dot
offsets before and (with --eval) after locking.
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
import livepreview
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
from scipy.optimize import least_squares
import render3 as r3
import parallel

S = 720
RO = S / 2.4                       # ring radius in the 'screen' view of width S
HP, SR = 14, 20                    # template half-size, search radius (analysis px)
SR_WIDE = 45                       # retry radius when the pose is far off
DISTINCT_R, DISTINCT_MIN = 5, 0.20  # peak must beat the best match >5 px away by this much
MIN_SCORE = 0.65
CORR_SIGMA = 1.0                   # frames
ANG = np.deg2rad(22.5 + 45 * np.arange(8))
EXP = np.float32(np.stack([S / 2 + RO * np.sin(ANG), S / 2 - RO * np.cos(ANG)], 1))
ANCH_PX = np.float32([[S / 2 - RO * 1.2, S / 2 - RO * 1.2], [S / 2 + RO * 1.2, S / 2 - RO * 1.2],
                      [S / 2 + RO * 1.2, S / 2 + RO * 1.2], [S / 2 - RO * 1.2, S / 2 + RO * 1.2]])


def gray_view(fr, H):
    return cv2.cvtColor(cv2.warpPerspective(fr, H, (S, S), flags=cv2.INTER_LINEAR),
                        cv2.COLOR_BGR2GRAY).astype(np.float32)


def find_dots(g, tpls, SR=SR):
    """Return measured dot centres (8,2) and NCC scores (8,)."""
    pos = np.full((8, 2), np.nan, np.float32)
    sc = np.zeros(8, np.float32)
    for k in range(8):
        cx, cy = int(round(EXP[k, 0])), int(round(EXP[k, 1]))
        reg = g[cy - HP - SR: cy + HP + SR + 1, cx - HP - SR: cx + HP + SR + 1]
        if reg.shape != (2 * (HP + SR) + 1,) * 2:
            continue
        res = cv2.matchTemplate(reg, tpls[k], cv2.TM_CCOEFF_NORMED)
        _, mx, _, (x, y) = cv2.minMaxLoc(res)
        # distinctiveness: a dot gives one clear peak; a stretch of ring line
        # (dot hidden) gives a ridge of near-equal peaks -> reject
        r2 = res.copy()
        cv2.circle(r2, (x, y), DISTINCT_R, -1.0, -1)
        second = r2.max()
        sc[k] = mx if mx - second >= DISTINCT_MIN else min(mx, 0.5)
        dx = dy = 0.0
        if 0 < x < res.shape[1] - 1:
            a, b, c = res[y, x - 1], res[y, x], res[y, x + 1]
            den = a - 2 * b + c
            dx = 0.5 * (a - c) / den if den < 0 else 0.0
        if 0 < y < res.shape[0] - 1:
            a, b, c = res[y - 1, x], res[y, x], res[y + 1, x]
            den = a - 2 * b + c
            dy = 0.5 * (a - c) / den if den < 0 else 0.0
        pos[k] = (cx - SR + x + dx, cy - SR + y + dy)
    return pos, sc


EDGE_R = 1.125                     # display edge, in ring radii (round screen)
EV = 2.9                           # edge view half-width in ring radii
ES = 720
ER = ES / (2 * EV)                 # ring radius px in the edge view
N_ANG = 120
_th = np.linspace(0, 2 * np.pi, N_ANG, endpoint=False)
_rr = np.arange(0.80, 1.60, 0.004)
_MX = (ES / 2 + ER * _rr[None, :] * np.sin(_th)[:, None]).astype(np.float32)
_MY = (ES / 2 - ER * _rr[None, :] * np.cos(_th)[:, None]).astype(np.float32)


def find_edge(fr, H_edge):
    """Fit the round display edge in the edge view. Returns (C, inlier_frac) where
    C is an affine (3x3, edge-view px) taking the fitted ellipse onto the circle
    of radius EDGE_R, or (None, frac)."""
    g = cv2.cvtColor(cv2.warpPerspective(fr, H_edge, (ES, ES)), cv2.COLOR_BGR2GRAY).astype(np.float32)
    g = cv2.GaussianBlur(g, (0, 0), 1.2)
    prof = cv2.remap(g, _MX, _MY, cv2.INTER_LINEAR)               # N_ANG x len(_rr)
    dr = np.diff(prof, axis=1)                                     # outward derivative
    k = np.argmin(dr, axis=1)                                      # strongest bright->dark step
    strength = -dr[np.arange(N_ANG), k]
    inside = prof[np.arange(N_ANG), np.clip(k - 8, 0, None)]
    outside = prof[np.arange(N_ANG), np.clip(k + 9, None, prof.shape[1] - 1)]
    ok = (strength > 6) & (inside - outside > 25) & (k > 2) & (k < len(_rr) - 3)
    # sub-sample peak
    kk = np.clip(k, 1, dr.shape[1] - 2)
    a, b, c = dr[np.arange(N_ANG), kk - 1], dr[np.arange(N_ANG), kk], dr[np.arange(N_ANG), kk + 1]
    den = a - 2 * b + c
    off = np.where(den > 0, 0.5 * (a - c) / np.where(den == 0, 1, den), 0)
    r = _rr[0] + (kk + 0.5 + off) * (_rr[1] - _rr[0])
    pts = np.stack([ES / 2 + ER * r * np.sin(_th), ES / 2 - ER * r * np.cos(_th)], 1).astype(np.float32)
    if ok.sum() < N_ANG * 0.4:
        return None, ok.sum() / N_ANG
    best = None
    idx = np.where(ok)[0]
    rng = np.random.default_rng(0)
    for _ in range(60):                                            # RANSAC ellipse
        sub = rng.choice(idx, 6, replace=False)
        try:
            el = cv2.fitEllipse(pts[sub])
        except cv2.error:
            continue
        inl = idx[ellipse_dist(pts[idx], el) < 2.0]
        if best is None or len(inl) > len(best):
            best = inl
    if best is None or len(best) < N_ANG * 0.4:
        return None, 0 if best is None else len(best) / N_ANG
    (cx, cy), (w, h), ang = cv2.fitEllipse(pts[best])
    # symmetric affine: ellipse axes -> circle of radius EDGE_R*ER, no rotation
    t = np.deg2rad(ang)
    Rm = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])
    Sm = np.diag([EDGE_R * ER / (w / 2), EDGE_R * ER / (h / 2)])
    M = Rm @ Sm @ Rm.T
    C = np.eye(3)
    C[:2, :2] = M
    C[:2, 2] = np.array([ES / 2, ES / 2]) - M @ np.array([cx, cy])
    return C, len(best) / N_ANG


def ellipse_dist(p, el):
    (cx, cy), (w, h), ang = el
    t = np.deg2rad(ang)
    x, y = p[:, 0] - cx, p[:, 1] - cy
    u = x * np.cos(t) + y * np.sin(t)
    v = -x * np.sin(t) + y * np.cos(t)
    a, b = max(w / 2, 1e-3), max(h / 2, 1e-3)
    q = np.sqrt((u / a) ** 2 + (v / b) ** 2)
    return np.abs(q - 1) * min(a, b)


GAME_GAP = 90                      # frames (3 s)
EDGE_MAX_SHIFT = 0.10            # ring radii: bigger edge corrections are distrusted
EDGE_MAX_ANISO = 1.12


def edge_correction(fr, Hc, A_dot):
    """Edge lock (two rounds). Returns a correction in dot-view px, or None."""
    Ae, _, _ = r3.view_matrix((-EV, EV, -EV, EV), ES)
    H = Hc.copy()
    for _ in range(2):
        C, frac = find_edge(fr, Ae @ H)
        if C is None or frac < 0.45:
            return None
        sv = np.linalg.svd(C[:2, :2], compute_uv=False)
        if sv[0] / sv[1] > EDGE_MAX_ANISO:
            return None
        H = np.linalg.inv(Ae) @ C @ Ae @ H
    Cd = A_dot @ H @ np.linalg.inv(Hc) @ np.linalg.inv(A_dot)       # total correction, dot view
    shift = np.abs(cv2.perspectiveTransform(ANCH_PX[None], Cd)[0] - ANCH_PX).max() / RO
    if shift > EDGE_MAX_SHIFT * 1.2 + 0.05:
        return None
    return Cd


PRIOR = 0.08                       # cost per px of anchor movement (keeps unseen side still)


def persp64(src, dst):
    """Homography from 4 point pairs in float64 (OpenCV's version works in
    float32, which kills the tiny steps a numerical Jacobian needs)."""
    M = np.zeros((8, 8)); b = np.zeros(8)
    for k in range(4):
        x, y = src[k]; u, v = dst[k]
        M[2 * k] = [x, y, 1, 0, 0, 0, -u * x, -u * y]; b[2 * k] = u
        M[2 * k + 1] = [0, 0, 0, x, y, 1, -v * x, -v * y]; b[2 * k + 1] = v
    h = np.linalg.solve(M, b)
    return np.append(h, 1.0).reshape(3, 3)


def correction_reg(pos, sc, exp=None, valid=None):
    """Full perspective correction from however many dots are visible.

    Unknowns: displacement of the 4 view anchors (8 numbers). Residuals: each
    visible dot's distance to its fixed position (robust loss, so a false
    match is down-weighted) plus a small prior on the anchor displacements, so
    dots on one side only still give a stable, minimal correction."""
    ok = sc > 0.6 if valid is None else valid
    if ok.sum() < 2:
        ok = sc > 0.9                  # a single, very certain dot still gives a minimal correction
        if ok.sum() != 1:
            return None, 0
    exp = EXP if exp is None else exp
    src, dst, w = pos[ok].astype(np.float64), exp[ok].astype(np.float64), sc[ok]
    A0 = ANCH_PX.astype(np.float64)

    def H_of(x):
        return persp64(A0, A0 + x.reshape(4, 2))

    def res(x):
        H = H_of(x)
        p = src @ H[:2, :2].T + H[:2, 2]
        z = src @ H[2, :2] + H[2, 2]
        r = (p / z[:, None] - dst) * w[:, None]
        return np.concatenate([r.ravel(), PRIOR * x])

    sol = least_squares(res, np.zeros(8), loss='soft_l1', f_scale=1.5, max_nfev=60)
    H = H_of(sol.x)
    p = cv2.perspectiveTransform(src[None].astype(np.float32), H)[0]
    inl = int((np.linalg.norm(p - dst, axis=1) < 2.0).sum())
    return H, inl


USE_BUTTONS = True
BUTTONS_ONLY = False                # lock the button layer: buttons drive the correction, dots only observed
BTN_W = 0.7                         # weight of a button relative to a ring dot
B_V = 1.7                           # button view half-extent (ring radii)
B_S = 720
B_R = B_S / (2 * B_V)
B_RHO, B_HP, B_SR = 1.33, 60, 26
B_MIN, B_DIST = 0.6, 0.12
_BA = np.deg2rad(22.5 + 45 * np.arange(8))
BEXP_B = np.float32(np.stack([B_S / 2 + B_R * B_RHO * np.sin(_BA), B_S / 2 - B_R * B_RHO * np.cos(_BA)], 1))
# the same button points expressed in dot-view pixels
BEXP_D = np.float32(np.stack([S / 2 + RO * B_RHO * np.sin(_BA), S / 2 - RO * B_RHO * np.cos(_BA)], 1))
_A_D = np.array([[RO, 0, S / 2], [0, RO, S / 2], [0, 0, 1.0]])          # canonical -> dot view
_A_B = np.array([[B_R, 0, B_S / 2], [0, B_R, B_S / 2], [0, 0, 1.0]])    # canonical -> button view
B_TO_D = _A_D @ np.linalg.inv(_A_B)


def hp(x):
    return x - cv2.GaussianBlur(x, (0, 0), 6)


def button_view(fr_gray, Hc):
    return hp(cv2.warpPerspective(fr_gray, _A_B @ Hc, (B_S, B_S)).astype(np.float32))


def find_buttons(g, tpls):
    pos = np.full((8, 2), np.nan, np.float32)
    sc = np.zeros(8, np.float32)
    for k in range(8):
        cx, cy = int(round(BEXP_B[k, 0])), int(round(BEXP_B[k, 1]))
        y0, x0 = cy - B_HP - B_SR, cx - B_HP - B_SR
        reg = g[max(0, y0): cy + B_HP + B_SR + 1, max(0, x0): cx + B_HP + B_SR + 1]
        if reg.shape[0] < 2 * B_HP + 3 or reg.shape[1] < 2 * B_HP + 3:
            continue
        res = cv2.matchTemplate(reg, tpls[k], cv2.TM_CCOEFF_NORMED)
        _, mx, _, (x, y) = cv2.minMaxLoc(res)
        r2 = res.copy()
        cv2.circle(r2, (x, y), 6, -1.0, -1)
        if mx - r2.max() < B_DIST:
            mx = min(mx, 0.3)
        dx = dy = 0.0
        if 0 < x < res.shape[1] - 1:
            a, b, c = res[y, x - 1], res[y, x], res[y, x + 1]
            den = a - 2 * b + c
            dx = 0.5 * (a - c) / den if den < 0 else 0.0
        if 0 < y < res.shape[0] - 1:
            a, b, c = res[y - 1, x], res[y, x], res[y + 1, x]
            den = a - 2 * b + c
            dy = 0.5 * (a - c) / den if den < 0 else 0.0
        pos[k] = (max(0, x0) + B_HP + x + dx, max(0, y0) + B_HP + y + dy)
        sc[k] = mx
    return pos, sc


def measure16(fr_gray, Hc, A, tpls, btpls):
    """Dots + buttons for one frame; returns positions and weights in dot-view px."""
    g = cv2.warpPerspective(fr_gray, A @ Hc, (S, S)).astype(np.float32)
    dpos, dsc = find_dots(g, tpls)
    if not USE_BUTTONS or btpls is None:
        return dpos, dsc, EXP, dsc, dpos, np.zeros(8, np.float32), dsc > 0.6
    bpos, bsc = find_buttons(button_view(fr_gray, Hc), btpls)
    bpos_d = cv2.perspectiveTransform(np.nan_to_num(bpos)[None], B_TO_D)[0]
    bw = np.where(bsc > B_MIN, BTN_W * bsc, 0).astype(np.float32)
    if BUTTONS_ONLY:
        bw = np.where(bsc > B_MIN, bsc, 0).astype(np.float32)
    pos = np.concatenate([dpos, bpos_d]); w = np.concatenate([dsc, bw])
    valid = np.concatenate([(dsc > 0.6) & (not BUTTONS_ONLY), bsc > B_MIN])
    return pos, w, np.concatenate([EXP, BEXP_D]), dsc, dpos, bsc, valid


def key_layer(Hc, w):
    """按键层的规范位姿（源像素 -> 按键平面规范坐标）= 屏幕层 + 视差。"""
    import jointlock as jl
    return np.linalg.inv(jl.layer_G(np.linalg.inv(Hc), w))


def joint_step(fg, Hc, w, A, tpls, btpls):
    """一轮联合测量 + 求解。返回 (新 Hc, 用上的观测数, 判定点位置(dot view), 判定点分数, 按键分数)。"""
    import jointlock as jl
    g = cv2.warpPerspective(fg, A @ Hc, (S, S)).astype(np.float32)
    dpos, dsc = find_dots(g, tpls)
    dots = cv2.perspectiveTransform(np.nan_to_num(dpos)[None], np.linalg.inv(A @ Hc))[0].astype(float)
    dots[~((dsc > 0.6) & np.isfinite(dpos[:, 0]))] = np.nan
    Hk = key_layer(Hc, w)
    bpos, bsc = find_buttons(button_view(fg, Hk), btpls)
    keys = cv2.perspectiveTransform(np.nan_to_num(bpos)[None], np.linalg.inv(_A_B @ Hk))[0].astype(float)
    keys[~((bsc > B_MIN) & np.isfinite(bpos[:, 0]))] = np.nan
    G, info = jl.solve_frame(np.linalg.inv(Hc), w, dots=dots, dot_w=np.clip(dsc, 0, 1),
                             keys=keys, key_w=np.clip(bsc, 0, 1), key_weight=BTN_W)
    return np.linalg.inv(G), info.get('n_obs', 0), dpos, dsc, bsc


def correction(pos, sc):
    """Correction homography (analysis px) moving found dots to EXP, and #dots used."""
    ok = sc > MIN_SCORE
    src, dst = pos[ok], EXP[ok]
    n = int(ok.sum())
    if n >= 6:
        C, m = cv2.findHomography(src, dst, cv2.RANSAC, 1.5)
        if C is not None and m.sum() >= 6:
            m = m.ravel().astype(bool)
            C, _ = cv2.findHomography(src[m], dst[m], 0)
            if C is not None:
                return C, int(m.sum())
    if n >= 4:
        M, m = cv2.estimateAffine2D(src, dst, ransacReprojThreshold=1.5)
        if M is not None and m.sum() >= 4:
            return np.vstack([M, [0, 0, 1]]), int(m.sum())
    if n >= 2:
        M, m = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=1.5)
        if M is not None and m.sum() >= 2:
            return np.vstack([M, [0, 0, 1]]), int(m.sum())
    return None, 0


REPAIR_MAX_GAP = 75                # frames (2.5 s): longest untrusted run we bridge
REPAIR_DEV_PX = 25.0               # analysis px: only clearly wrong runs are replaced


def repair_untrusted(Hc, used, inliers, status, live):
    """Bridge runs of untrusted frames whose pose disagrees with their trusted
    neighbours (typically: body covering the ring, tracker locked on the wrong
    thing). Trusted = >= 3 dots locked, or a display-edge lock, or a strong
    tracker match. Replacement = cubic Hermite interpolation of the 4 anchor
    points in source pixels between the trusted frames."""
    n = len(Hc)
    ANC = r3.ANCH                                     # canonical anchors (+-1.2)
    P = np.array([cv2.perspectiveTransform(ANC[None], np.linalg.inv(Hc[i]))[0] for i in range(n)])
    trusted = live & ((used >= 3) | (used == -1) | ((status == 0) & (inliers >= 45)))
    tr = np.where(trusted)[0]
    out = Hc.copy()
    n_rep = 0
    for a, b in zip(tr[:-1], tr[1:]):
        if b - a < 2 or b - a > REPAIR_MAX_GAP:
            continue
        idx = np.arange(a + 1, b)
        if not live[idx].all():
            continue
        # tangents from trusted neighbours (finite differences), else zero
        def vel(k, side):
            j = k + side
            return (P[k] - P[j]) * (-side) if 0 <= j < n and trusted[j] else np.zeros_like(P[k])
        m0, m1 = vel(a, -1) * (b - a), vel(b, 1) * (b - a)
        t = ((idx - a) / (b - a))[:, None, None]
        h00, h10, h01, h11 = 2*t**3 - 3*t**2 + 1, t**3 - 2*t**2 + t, -2*t**3 + 3*t**2, t**3 - t**2
        Q = h00 * P[a] + h10 * m0 + h01 * P[b] + h11 * m1
        dev = []
        for q, i in zip(Q, idx):                        # interpolated anchors seen through own pose
            c = cv2.perspectiveTransform(q[None].astype(np.float32), Hc[i])[0]
            dev.append(np.abs(c - ANC).max() * RO)
        if max(dev) > REPAIR_DEV_PX and (used[idx] <= 0).all():
            for q, i in zip(Q, idx):
                out[i] = cv2.getPerspectiveTransform(q.astype(np.float32), ANC)
            n_rep += len(idx)
    return out, n_rep


def stats(name, off, sc, live):
    good = (sc > MIN_SCORE) & live[:, None]
    err = np.linalg.norm(off, axis=2)
    per_frame = np.array([err[i][good[i]].max() if good[i].any() else np.nan for i in range(len(err))])
    # frame-to-frame jump of the mean offset vector = what the eye sees as shake
    mo = np.array([off[i][good[i]].mean(0) if good[i].sum() >= 3 else [np.nan, np.nan] for i in range(len(off))])
    jump = np.linalg.norm(np.diff(mo, axis=0), axis=1)
    pf, jp = per_frame[np.isfinite(per_frame)], jump[np.isfinite(jump)]
    if len(pf) == 0 or len(jp) == 0:                  # 一个判定点都没找到（规范坐标偏太多 / 全是选歌结算）：不统计，照常往下走
        print(f'{name}: no judgement dots found in any frame', flush=True)
        return per_frame
    print(f'{name}: dots seen per frame {good.sum(1)[live].mean():.1f}/8 | '
          f'worst-dot offset px p50 {np.percentile(pf,50):.2f} p95 {np.percentile(pf,95):.2f} '
          f'p99 {np.percentile(pf,99):.2f} max {pf.max():.2f} | '
          f'frame-to-frame shake p50 {np.percentile(jp,50):.2f} p95 {np.percentile(jp,95):.2f} '
          f'p99 {np.percentile(jp,99):.2f} max {jp.max():.2f}  (px of a {S} view)', flush=True)
    return per_frame


def _eval_range(start, end, video, Hcan, Hnew, JW, live, A, tpls, btpls):
    """--eval 的逐帧复测（锁定前后），处理 [start, end)。"""
    m = end - start
    off1 = np.full((m, 8, 2), np.nan, np.float32); sc1 = np.zeros((m, 8), np.float32)
    offb0 = np.full((m, 8, 2), np.nan, np.float32); scb0 = np.zeros((m, 8), np.float32)
    offb1 = np.full((m, 8, 2), np.nan, np.float32); scb1 = np.zeros((m, 8), np.float32)
    for i, fr in parallel.read_range(video, start, end):
        j = i - start
        parallel.progress(j + 1, end - start, wid=f'e{start}', lo=0.65, hi=1.0)
        if live[i]:
            pos, sc = find_dots(gray_view(fr, A @ Hnew[i]), tpls)
            off1[j], sc1[j] = pos - EXP, sc
            fg = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
            for Hm, ob_, sb_ in ((Hcan[i], offb0, scb0), (Hnew[i], offb1, scb1)):
                bp, bs = find_buttons(button_view(fg, Hm if JW is None else key_layer(Hm, JW[i])), btpls)
                ob_[j], sb_[j] = bp - BEXP_B, np.where(bs > B_MIN, 0.99, 0)
    return off1, sc1, offb0, scb0, offb1, scb1


def _measure_range(start, end, video, Hcan, JW, live, A, tpls, btpls, buttons_only):
    """锁定的逐帧测量（帧与帧互不依赖），处理 [start, end) 这一段。parallel.map_ranges 会把整段切开并行跑。"""
    global BUTTONS_ONLY
    BUTTONS_ONLY = buttons_only
    m = end - start
    off0 = np.full((m, 8, 2), np.nan, np.float32)
    sc0 = np.zeros((m, 8), np.float32)
    disp = np.full((m, 4, 2), np.nan, np.float32)
    used = np.zeros(m, int)
    disp_edge = np.full((m, 4, 2), np.nan, np.float32)
    nbtn = np.zeros(m, int)
    for i, fr in parallel.read_range(video, start, end):
        j = i - start
        parallel.progress(j + 1, end - start, wid=start, lo=0.05, hi=0.6)
        if not live[i]:
            continue
        fg = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        if JW is not None:
            Hc1, u, pos, sc, bsc = joint_step(fg, Hcan[i], JW[i], A, tpls, btpls)
            Hc2, u2, _, _, _ = joint_step(fg, Hc1, JW[i], A, tpls, btpls)     # 第二轮
            if u2 >= u:
                Hc1, u = Hc2, u2
            off0[j], sc0[j] = pos - EXP, sc
            nbtn[j] = (bsc > B_MIN).sum()
            if livepreview.want(primary=(start == 0)):     # 处理画面（默认关闭）
                livepreview.save(livepreview.draw_pose(fr, np.linalg.inv(Hc1)), f'lock  frame {i}  dots {u}  buttons {nbtn[j]}')
            if u > 0:
                C = A @ Hc1 @ np.linalg.inv(Hcan[i]) @ np.linalg.inv(A)
                disp[j] = cv2.perspectiveTransform(ANCH_PX[None], C.astype(np.float32))[0] - ANCH_PX
                used[j] = min(u, 8)
            if u < 4:
                Ce = edge_correction(fr, Hcan[i], A)
                if Ce is not None:
                    disp_edge[j] = cv2.perspectiveTransform(ANCH_PX[None], Ce)[0] - ANCH_PX
            if i % 1000 == 0:
                print('measure', i, flush=True)
            continue
        pos16, w16, exp16, sc, pos, bsc, v16 = measure16(fg, Hcan[i], A, tpls, btpls)
        off0[j], sc0[j] = pos - EXP, sc
        nbtn[j] = (bsc > B_MIN).sum()
        C, u = correction_reg(pos16, w16, exp16, v16)
        if C is not None:
            # second round from the corrected view: large errors converge
            Hci = np.linalg.inv(A) @ C @ A @ Hcan[i]
            pos2, w2, exp2, _, _, _, v2 = measure16(fg, Hci, A, tpls, btpls)
            C2, u2 = correction_reg(pos2, w2, exp2, v2)
            if C2 is not None and u2 >= u:
                C, u = C2 @ C, u2
            disp[j] = cv2.perspectiveTransform(ANCH_PX[None], C)[0] - ANCH_PX
            used[j] = u
        if livepreview.want(primary=(start == 0)):     # 处理画面（默认关闭）：锁定后的位置
            Hshow = np.linalg.inv(A) @ C @ A @ Hcan[i] if C is not None else Hcan[i]
            livepreview.save(livepreview.draw_pose(fr, np.linalg.inv(Hshow)), f'lock  frame {i}  dots {u}  buttons {nbtn[j]}')
        if u < 4 and not BUTTONS_ONLY:
            # maybe a menu / result screen: measure the round display edge too;
            # whether to use it is decided per segment below
            Ce = edge_correction(fr, Hcan[i], A)
            if Ce is not None:
                disp_edge[j] = cv2.perspectiveTransform(ANCH_PX[None], Ce)[0] - ANCH_PX
        if i % 1000 == 0:
            print('measure', i, flush=True)
    return off0, sc0, disp, used, disp_edge, nbtn


def main():
    video, npz, out = sys.argv[1:4]
    do_eval = '--eval' in sys.argv
    global BUTTONS_ONLY
    BUTTONS_ONLY = '--buttons-only' in sys.argv
    if BUTTONS_ONLY:
        print('button-layer lock: correction from the 8 buttons only', flush=True)
    d = np.load(npz)
    n = len(d['H'])
    Hcan, status, far = r3.anchor_tracks(d)
    if '--init' in sys.argv:                       # start from an earlier lock (second iteration)
        L0 = np.load(sys.argv[sys.argv.index('--init') + 1])
        Hcan, status, far = list(L0['Hcan']), L0['status'], L0['far']
        print('starting from', sys.argv[sys.argv.index('--init') + 1], flush=True)
    A, _, _ = r3.view_matrix(r3.VIEWS['screen'], S)
    live = far <= r3.HOLD_MAX
    JW = None
    if '--joint' in sys.argv:
        JW = np.load(sys.argv[sys.argv.index('--joint') + 1])['parallax'][:n]
        print('joint lock: dots + keys solve one screen pose (keys through the parallax model)', flush=True)

    # templates: median dot patch over well-tracked frames
    good_frames = np.where((status == 0) & (d['inliers'] >= 40))[0]
    pick = set(good_frames[::max(1, len(good_frames) // 120)])
    patches = [[] for _ in range(8)]
    bpatches = [[] for _ in range(8)]
    cap = cv2.VideoCapture(video)
    for i in sorted(pick):                          # 只读需要的帧（跳帧是逐帧精确的）
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(i))
        okf, fr = cap.read()
        if not okf:
            break
        if True:
            g = gray_view(fr, A @ Hcan[i])
            for k in range(8):
                cx, cy = int(round(EXP[k, 0])), int(round(EXP[k, 1]))
                patches[k].append(g[cy - HP: cy + HP + 1, cx - HP: cx + HP + 1])
            gb = button_view(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY),
                             Hcan[i] if JW is None else key_layer(Hcan[i], JW[i]))
            for k in range(8):
                cx, cy = int(round(BEXP_B[k, 0])), int(round(BEXP_B[k, 1]))
                bpatches[k].append(gb[cy - B_HP: cy + B_HP + 1, cx - B_HP: cx + B_HP + 1])
    tpls = [np.median(np.array(p), 0).astype(np.float32) for p in patches]
    btpls = [np.median(np.array(p), 0).astype(np.float32) for p in bpatches] if USE_BUTTONS else None
    # re-centre: use the templates to measure the same frames, average the
    # offset, shift templates so a perfect frame reads zero
    print(f'templates from {len(pick)} frames', flush=True)
    mont = np.hstack([cv2.resize(t, (87, 87), interpolation=cv2.INTER_NEAREST) for t in tpls])
    cv2.imwrite(out.replace('.npz', '_templates.png'), np.clip(mont, 0, 255).astype(np.uint8))

    # pass: measure, correct（逐帧独立，多核并行）
    off0 = np.full((n, 8, 2), np.nan, np.float32)
    sc0 = np.zeros((n, 8), np.float32)
    disp = np.full((n, 4, 2), np.nan, np.float32)    # correction at the 4 anchors
    used = np.zeros(n, int)
    disp_edge = np.full((n, 4, 2), np.nan, np.float32)
    nbtn = np.zeros(n, int)
    t_meas = time.time()
    res = parallel.map_ranges(_measure_range, n, (video, np.asarray(Hcan), JW, live, A, tpls, btpls, BUTTONS_ONLY))
    for s0, e0, r in res:
        off0[s0:e0], sc0[s0:e0], disp[s0:e0], used[s0:e0], disp_edge[s0:e0], nbtn[s0:e0] = r
    print(f'measured {n} frames in {time.time() - t_meas:.0f}s ({len(res)} processes)', flush=True)
    stats('before lock', off0, sc0, live)
    print(f'buttons found per live frame {nbtn[live].mean():.1f}/8', flush=True)

    # gameplay = within GAME_GAP frames of a frame that shows >= 3 ring dots.
    # Edge locks are only used outside gameplay (menus, results); during play
    # a hidden ring is better left to the tracker than to edge guessing.
    dots_seen = (sc0 > MIN_SCORE).sum(1) >= 3
    k = np.ones(2 * GAME_GAP + 1)
    gameplay = np.convolve(dots_seen.astype(float), k, 'same') > 0
    use_edge = ~gameplay & np.isfinite(disp_edge[:, 0, 0]) & live & (used < 4)   # buttons first
    disp[use_edge] = disp_edge[use_edge]
    used[use_edge] = -1
    print(f'gameplay frames {gameplay.sum()} / {n}; edge-locked (outside gameplay) {use_edge.sum()}', flush=True)

    # smooth the correction over time; fill frames without enough dots
    flat = disp.reshape(n, 8)
    have = np.isfinite(flat[:, 0])
    idx = np.where(have)[0]
    filled = flat.copy()
    for c in range(8):
        filled[~have, c] = np.interp(np.where(~have)[0], idx, flat[idx, c])
    w = np.where(have, np.where(used < 0, 0.3, np.clip(used / 8.0, 0.25, 1.0)), 0.05)
    sm = r3.gauss_smooth(filled, w, CORR_SIGMA, 4)
    Hnew = []
    for i in range(n):
        C = cv2.getPerspectiveTransform(ANCH_PX, ANCH_PX + sm[i].reshape(4, 2).astype(np.float32))
        Hnew.append(np.linalg.inv(A) @ C @ A @ Hcan[i] if live[i] else Hcan[i])
    Hnew = np.array(Hnew)
    Hnew, n_rep = repair_untrusted(Hnew, used, d['inliers'], status, live)
    print(f'untrusted frames replaced by interpolation from trusted neighbours: {n_rep}', flush=True)
    print(f'frames locked on >=6 dots {np.sum(used>=6)}, 4-5 {np.sum((used>=4)&(used<6))}, '
          f'2-3 {np.sum((used>=2)&(used<4))}, none {np.sum(live & (used<2))} (of {live.sum()} live)', flush=True)
    np.savez(out, Hcan=Hnew, status=status, far=far, used=used, off_before=off0, score_before=sc0, nbtn=nbtn, live=live)
    if JW is not None:
        HB = np.array([key_layer(Hnew[i], JW[i]) for i in range(n)])
        if '--joint-buttons' in sys.argv:
            ob = sys.argv[sys.argv.index('--joint-buttons') + 1]
            np.savez(ob, Hcan=HB, status=status, far=far, used=used, parallax=JW)
            print('joint button layer ->', ob, flush=True)

    if do_eval:
        off1 = np.full((n, 8, 2), np.nan, np.float32)
        sc1 = np.zeros((n, 8), np.float32)
        offb0 = np.full((n, 8, 2), np.nan, np.float32); scb0 = np.zeros((n, 8), np.float32)
        offb1 = np.full((n, 8, 2), np.nan, np.float32); scb1 = np.zeros((n, 8), np.float32)
        res = parallel.map_ranges(_eval_range, n, (video, np.asarray(Hcan), np.asarray(Hnew), JW, live, A, tpls, btpls))
        for s0, e0, r in res:
            off1[s0:e0], sc1[s0:e0], offb0[s0:e0], scb0[s0:e0], offb1[s0:e0], scb1[s0:e0] = r
        pf = stats('after lock ', off1, sc1, live)
        stats('buttons before', offb0, scb0, live)
        stats('buttons after ', offb1, scb1, live)
        worst = np.argsort(-np.nan_to_num(pf))[:8]
        print('worst frames after:', [(int(i), round(float(pf[i]), 1), int(used[i])) for i in worst])
        np.savez(out, Hcan=Hnew, status=status, far=far, used=used, off_before=off0,
                 score_before=sc0, off_after=off1, score_after=sc1, nbtn=nbtn, live=live)


if __name__ == '__main__':
    main()
