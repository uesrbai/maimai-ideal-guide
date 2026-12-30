"""精校准：跟踪完成后，在“规范视图中位图”上精确找 8 个判定点，修正规范坐标。

为什么需要：自动初始化（autoinit.py）只给出大致正对的参考帧单应，track.py 以参考帧自身为
模板跟踪，所以整段的规范坐标都带着同一个固定偏差（略斜、略偏、略转）。这个偏差对所有帧
一样，因此可以在整段的中位图上一次量出来、一次修掉。人工标点时也可以跑一遍，消掉手标误差。

做法（纯传统 CV）：
  1. 抽 ~80 帧跟踪最好的帧，变到规范视图（±1.5 环半径），取逐像素中位数：手、特效、
     音符都被去掉，只剩判定环、8 个判定点和屏幕外框。
  2. 透视网格搜索 + 判定环椭圆拟合（r 0.8~1.06，只用屏幕平面上的结构；外面的黑色边沿
     有视差，不在屏幕平面上，不能用）。透视分量取“8 个点按 45° 折叠后最清楚”的那个。
  3. 按 45° 扇区折叠（去掉与角度无关的成分后取 8 个扇区的中位数），8 个判定点叠成一个
     清楚的亮斑，位置给出滚转和半径（各皮肤的点样子不同，折叠不需要预先知道点长什么样）。
     取前 3 个峰各试一次，按点的清晰度和拟合残差选最好的。
  4. 逐点求点对称中心（块和自身 180° 旋转的互相关），RANSAC 单应把 8 个点钉到
     22.5°+45°·k、半径 1 的理想位置，迭代到收敛。
限制：45° 整数倍的滚转无法从 8 个一样的点区分，靠“手机大致竖拍”的先验（粗定位时的滚转
误差需在 ±22.5° 内）。

usage:
  python calibrate.py video.mp4 track.npz track_cal.npz [--frames 80] [--debug cal.jpg]
      输出修正后的 track npz（H、H0 都已修正）和对应的 track_cal_template.png（rescue.py 用）
  python calibrate.py video.mp4 track.npz --lock lockS.npz lockS_cal.npz
      只量修正量并作用到已有的锁定文件（Hcan），用于检查/修正旧结果
"""
import os, sys, time
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np

V = 1.5                            # 中位图覆盖 ±V 环半径
S = 600
K = S / (2 * V)                    # 每环半径的像素
A = np.array([[K, 0, S / 2], [0, K, S / 2], [0, 0, 1.0]])
Ai = np.linalg.inv(A)
ANG = np.deg2rad(22.5 + 45 * np.arange(8))
U = np.stack([np.sin(ANG), -np.cos(ANG)], 1)
NT = 1440                          # 折叠用的角度采样数
RRp = np.arange(0.8, 1.2, 1 / K)
DOT_HW, DOT_SR = 0.07, 0.06        # 点对称中心：块半宽、搜索半径（环半径）
MIN_DOT_SCORE = 0.45
GUARD_STD = 2.0                    # 点对称块的最小标准差（高通后的灰度）
ADAPTIVE_THR = False               # 按上一步修正量自适应收紧 RANSAC 阈值（实测会让 5980 锁错，默认关）
USE_JOINT = True                   # 最后用“点 + 判定环边缘”联合精修
FULL_H_MIN_DOTS = 0                 # 点少于这个数时只更新仿射（实测更差，默认 0 = 总是解完整单应）
PERSP_GRID = ((0.02, 0.08), (0.006, 0.018))   # (步长, 范围)
MIN_CONSISTENCY = 0.3              # 8 个点旋转对齐后两两相关的中位数下限
DOT_ANG_TOL = 14.0                 # 沿环找点：每个点允许偏离均匀分布的角度（°）
_yy, _xx = np.mgrid[0:S, 0:S]
_RMAP = np.hypot(_xx - S / 2, _yy - S / 2)


# ---------------------------------------------------------------- 中位图

def track_hcan(d):
    """track npz -> 每帧 Hcan（源像素 -> 规范坐标），丢失帧为 nan。"""
    T, RT, sc = int(d['T']), float(d['RT']), float(d['scale'])
    Kt = np.array([[RT, 0, T / 2], [0, RT, T / 2], [0, 0, 1.0]])
    D = np.diag([sc, sc, 1.0])
    return np.array([np.linalg.inv(Kt) @ H @ D for H in d['H']]), Kt, D


def pick_frames(ok, quality, n_pick):
    """在有效帧里按时间均匀分段，每段取质量最高的一帧。"""
    idx = np.where(ok)[0]
    if len(idx) == 0:
        return []
    out = []
    for seg in np.array_split(idx, min(n_pick, len(idx))):
        out.append(int(seg[np.argmax(quality[seg])]))
    return sorted(out)


VIEW_PCTS = (50, 75)               # 中位数去手和特效；75 分位让被手臂常挡的亮点也留下来


def stack_views(stack, valid, pcts=VIEW_PCTS):
    st = np.where(valid, stack.astype(np.float32), np.nan)
    out = []
    for q in pcts:
        with np.errstate(all='ignore'):
            m = np.nanpercentile(st, q, 0)
        out.append(np.where(np.isfinite(m), m, np.nanmedian(m)).astype(np.float32))
    return out


def calibrate_views(views, verbose=False):
    """对几种分位数视图各校准一次，取质量最高的。返回 (C, info, 用的视图下标)。"""
    best = (None, dict(quality=-9.0, reason='判定点不够清楚'), -1)
    for prefix in (False, True):
        for j, M in enumerate(views):
            if verbose:
                print(f' 视图 {j}（{VIEW_PCTS[j] if j < len(VIEW_PCTS) else "?"} 分位）' + ('，宽范围预校正' if prefix else ''))
            C, info = calibrate(M, verbose=verbose, prefix=prefix)
            if C is not None and info['quality'] > best[1]['quality']:
                best = (C, info, j)
    return best


def median_view(video, Hcan, frames):
    """流式读视频，只保留选中帧的规范视图（uint8，600x600），返回各分位数视图的列表。"""
    want = set(frames)
    views, valid = [], []
    cap = cv2.VideoCapture(video)
    i = 0
    last = max(want)
    while i <= last:
        if not cap.grab():
            break
        if i in want:
            ok, fr = cap.retrieve()
            if ok:
                g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
                W = A @ Hcan[i]
                views.append(cv2.warpPerspective(g, W, (S, S), flags=cv2.INTER_LINEAR))
                valid.append(cv2.warpPerspective(np.full_like(g, 255), W, (S, S), flags=cv2.INTER_NEAREST) > 0)
        i += 1
    return stack_views(np.array(views), np.array(valid)), len(views)


# ---------------------------------------------------------------- 校准

def hp(x, s):
    return x - cv2.GaussianBlur(x, (0, 0), s)


def warp(M, C):
    return cv2.warpPerspective(M, A @ C @ Ai, (S, S), flags=cv2.INTER_LINEAR)


def deradial(Mk):
    """去掉与角度无关的成分（环、圆边），只留下随角度变化的东西（点、按键……）。"""
    th = np.deg2rad(np.arange(720) * 0.5)
    rr = np.arange(0, S / 2 * 1.42)
    X = S / 2 + rr[None] * np.sin(th)[:, None]
    Y = S / 2 - rr[None] * np.cos(th)[:, None]
    P = cv2.remap(Mk, X.astype(np.float32), Y.astype(np.float32), cv2.INTER_LINEAR, borderValue=np.nan)
    with np.errstate(all='ignore'):
        prof = np.nan_to_num(np.nanmedian(P, 0))
    return Mk - np.interp(_RMAP, rr, prof).astype(np.float32)


def folded_peaks(Mk, n=3, rr=None, win=0.15):
    """按 45° 扇区折叠，返回前 n 个峰 (扇区内角度°, 半径, 清晰度)。rr：采样半径（默认 0.8~1.2），win：只在 |r-1|<win 内找峰。"""
    RRp_ = RRp if rr is None else rr
    th = np.deg2rad(np.arange(NT) * 360 / NT)
    X = S / 2 + K * RRp_[None] * np.sin(th)[:, None]
    Y = S / 2 - K * RRp_[None] * np.cos(th)[:, None]
    P = cv2.remap(Mk, X.astype(np.float32), Y.astype(np.float32), cv2.INTER_LINEAR)
    P = P - np.median(P, 0, keepdims=True)
    P = P - cv2.GaussianBlur(P, (0, 0), sigmaX=0.1, sigmaY=NT / 72)
    T = np.median(P.reshape(8, NT // 8, -1), 0)
    E = cv2.GaussianBlur(np.abs(T), (0, 0), 3)
    E[:, np.abs(RRp_ - 1) > win] = 0
    base = np.median(E[E > 0]) + 1e-6
    out = []
    for _ in range(n):
        ti, ri = np.unravel_index(np.argmax(E), E.shape)
        out.append((ti * 360 / NT, RRp_[ri], E[ti, ri] / base))
        w = int(4 * NT / 360)
        E[np.arange(ti - w, ti + w + 1) % E.shape[0]] = 0
    return out


def ell_dist(p, el):
    (cx, cy), (w, h), ang = el
    t = np.deg2rad(ang)
    x, y = p[:, 0] - cx, p[:, 1] - cy
    u = x * np.cos(t) + y * np.sin(t)
    v = -x * np.sin(t) + y * np.cos(t)
    a, b = max(w / 2, 1e-6), max(h / 2, 1e-6)
    return np.abs(np.sqrt((u / a) ** 2 + (v / b) ** 2) - 1) * min(a, b)


def ring_fit(Mk, r_rng=(0.8, 1.06), n=180, return_points=False):
    """判定环附近最清楚的同心边（RANSAC 椭圆）-> 把它变正、保持平均半径的仿射。"""
    th = np.linspace(0, 2 * np.pi, n, endpoint=False)
    rr = np.arange(r_rng[0], r_rng[1], 0.5 / K)
    X = S / 2 + K * rr[None] * np.sin(th)[:, None]
    Y = S / 2 - K * rr[None] * np.cos(th)[:, None]
    P = cv2.remap(cv2.GaussianBlur(Mk, (0, 0), 1.5), X.astype(np.float32), Y.astype(np.float32), cv2.INTER_LINEAR)
    d = np.abs(P[:, 2:] - P[:, :-2])
    r = rr[np.argmax(d, 1) + 1]
    pts = np.stack([r * np.sin(th), -r * np.cos(th)], 1).astype(np.float32)
    rng = np.random.default_rng(0)
    best = None
    for _ in range(150):
        try:
            el = cv2.fitEllipse(pts[rng.choice(n, 6, replace=False)])
        except cv2.error:
            continue
        inl = np.where(ell_dist(pts, el) < 0.008)[0]
        if best is None or len(inl) > len(best):
            best = inl
    if best is None or len(best) < n * 0.3:
        return (np.eye(3), 0.0, None) if return_points else (np.eye(3), 0.0)
    if return_points:
        return None, len(best) / n, pts[best]
    (cx, cy), (w, h), ang = cv2.fitEllipse(pts[best])
    t = np.deg2rad(ang)
    R = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])
    m = np.sqrt(w * h) / 2
    Mx = R @ np.diag([m / (w / 2), m / (h / 2)]) @ R.T
    C = np.eye(3)
    C[:2, :2] = Mx
    C[:2, 2] = -Mx @ np.array([cx, cy])
    return C, len(best) / n


def subpix(res, x, y):
    dx = dy = 0.0
    if 0 < x < res.shape[1] - 1:
        a, b, c = res[y, x - 1], res[y, x], res[y, x + 1]
        den = a - 2 * b + c
        dx = 0.5 * (a - c) / den if den < 0 else 0.0
    if 0 < y < res.shape[0] - 1:
        a, b, c = res[y - 1, x], res[y, x], res[y + 1, x]
        den = a - 2 * b + c
        dy = 0.5 * (a - c) / den if den < 0 else 0.0
    return x + dx, y + dy


def sym_centre(img, e, hw, sr):
    """以 e 为中心、半宽 hw 的块，在 ±sr 内求点对称中心。返回 (中心, 相关峰值)。"""
    xi, yi = int(round(e[0])), int(round(e[1]))
    R = img[yi - hw - sr: yi + hw + sr + 1, xi - hw - sr: xi + hw + sr + 1]
    if R.shape != (2 * (hw + sr) + 1,) * 2:
        return None, 0.0
    inner = R[sr: sr + 2 * hw + 1, sr: sr + 2 * hw + 1][::-1, ::-1].copy()
    if inner.std() < GUARD_STD:                      # 纹理太弱（画面外的填充区、平坦区）：不可信
        return None, 0.0
    r = cv2.matchTemplate(R.astype(np.float32), inner.astype(np.float32), cv2.TM_CCOEFF_NORMED)
    _, mx, _, (x, y) = cv2.minMaxLoc(r)
    x, y = subpix(r, x, y)
    return np.array([xi + (x - sr) / 2, yi + (y - sr) / 2]), float(mx)


def ring_dot_search(Mk):
    """沿判定环找 8 个点：每个角度上取径向最强的“随角度变化”的响应，
    再找一个起始角 θ0，使 θ0+45k±DOT_ANG_TOL 内的峰之和最大。允许透视造成的角度不均。
    返回 [(θ0, 8 个点的规范坐标 (8,2), 得分)]，按得分降序。"""
    th = np.arange(0, 360, 0.25)
    rr = np.arange(0.82, 1.18, 0.5 / K)
    D = cv2.GaussianBlur(np.abs(Mk), (0, 0), 0.015 * K)
    X = S / 2 + K * rr[None] * np.sin(np.deg2rad(th))[:, None]
    Y = S / 2 - K * rr[None] * np.cos(np.deg2rad(th))[:, None]
    P = cv2.remap(D, X.astype(np.float32), Y.astype(np.float32), cv2.INTER_LINEAR)
    ri = np.argmax(P, 1)
    a = P[np.arange(len(th)), ri]
    a = a / (np.median(a) + 1e-6)
    n = len(th)
    tol = int(DOT_ANG_TOL / 0.25)
    out = []
    for t0 in np.arange(0, 45, 0.5):
        idx, tot = [], 0.0
        for k in range(8):
            c = int(round((t0 + 45 * k) / 0.25))
            win = np.arange(c - tol, c + tol + 1) % n
            j = win[np.argmax(a[win])]
            idx.append(j)
            tot += a[j]
        out.append((tot, t0, idx))
    out.sort(key=lambda o: -o[0])
    res, seen = [], []
    for tot, t0, idx in out:
        key = tuple(sorted(idx))
        if any(len(set(key) & set(s_)) >= 6 for s_ in seen):
            continue
        seen.append(key)
        t = np.deg2rad(th[idx])
        r = rr[ri[idx]]
        res.append((t0, np.stack([r * np.sin(t), -r * np.cos(t)], 1), tot / 8))
        if len(res) >= 3:
            break
    return res


def ring_peaks_ordered(Mk, min_sep=20.0):
    """强透视时 8 个点的角度间隔可以从 35° 到 55° 不等。沿环带取 8 个最强、彼此至少隔 min_sep 度的峰，
    按角度顺序编号（不假设均匀分布），整体编号起点取使滚转最接近 0 的那个。返回 [(8 个点规范坐标, 得分, 滚转°)]。"""
    th = np.arange(0, 360, 0.25)
    rr = np.arange(0.85, 1.3, 0.5 / K)
    D = cv2.GaussianBlur(np.abs(Mk), (0, 0), 0.015 * K)
    X = S / 2 + K * rr[None] * np.sin(np.deg2rad(th))[:, None]
    Y = S / 2 - K * rr[None] * np.cos(np.deg2rad(th))[:, None]
    P = cv2.remap(D, X.astype(np.float32), Y.astype(np.float32), cv2.INTER_LINEAR)
    # 环带所在半径：各角度最强响应半径的中位数，只在它 ±0.08 内找点
    rb = np.median(rr[np.argmax(P, 1)])
    band = np.abs(rr - rb) < 0.08
    a = P[:, band].max(1)
    ri = np.where(band)[0][np.argmax(P[:, band], 1)]
    a = np.convolve(np.r_[a[-8:], a, a[:8]], np.ones(5) / 5, 'same')[8:-8]
    order = np.argsort(-a)
    cand = []
    for i in order:                                    # 候选：前 16 个、彼此至少隔 12°
        if all(min(abs(th[i] - th[j]), 360 - abs(th[i] - th[j])) >= 12 for j in cand):
            cand.append(i)
        if len(cand) == 16:
            break
    if len(cand) < 8:
        return []
    cand = sorted(cand, key=lambda i: th[i])
    an = a[cand] / (a[cand].max() + 1e-9)
    import itertools
    best_pick, best_score = None, -1e9
    for comb in itertools.combinations(range(len(cand)), 8):
        t8 = th[[cand[c] for c in comb]]
        gaps = np.diff(np.r_[t8, t8[0] + 360])
        if gaps.min() < min_sep or gaps.max() > 75:
            continue
        smooth = np.abs(np.diff(np.r_[gaps, gaps[0]])).mean() / 45     # 透视造成的间隔变化是平滑的
        score = an[list(comb)].mean() - 1.5 * smooth
        if score > best_score:
            best_pick, best_score = [cand[c] for c in comb], score
    if best_pick is None:
        return []
    picks = best_pick
    ang = np.deg2rad(th[picks]); r = rr[ri[picks]]
    pts = np.stack([r * np.sin(ang), -r * np.cos(ang)], 1)
    best = None
    for s in range(8):                                 # 第 picks[s] 个点编号为 0
        idx = (np.arange(8) - s) % 8
        d = (np.degrees(ang) - (22.5 + 45 * idx) + 180) % 360 - 180
        roll = float(np.degrees(np.angle(np.mean(np.exp(1j * np.deg2rad(d))))))
        if best is None or abs(roll) < abs(best[1]):
            best = (idx, roll)
    idx, roll = best
    exp = np.zeros((8, 2)); exp[idx] = pts
    score = float(np.median(a[picks]) / (np.median(a) + 1e-6))
    return [(exp, score, roll)]


def blob_ransac(Mk, per_sector=4, iters=4000, tol=0.05):
    """透视大时用：环带（0.65~1.4）里取“随角度变化”响应的局部极大作候选点，按所在 45° 扇区
    给编号（允许整体错一格），RANSAC 4 点单应，内点最多者胜。返回 [(8 个点的当前规范坐标, 内点数, 滚转°)]。"""
    D = cv2.GaussianBlur(np.abs(Mk), (0, 0), 0.02 * K)
    r = _RMAP / K
    D[(r < 0.65) | (r > 1.4)] = 0
    k = int(0.05 * K) * 2 + 1
    peaks = (D == cv2.dilate(D, np.ones((k, k), np.uint8))) & (D > 0)
    ys, xs = np.nonzero(peaks)
    P = np.stack([(xs - S / 2) / K, (ys - S / 2) / K], 1).astype(np.float32)
    ang = np.degrees(np.arctan2(P[:, 0], -P[:, 1])) % 360
    keep = []                                      # 每个 45° 扇区只留最强的几个
    for sct in range(8):
        j = np.where(np.floor(ang / 45) == sct)[0]
        keep += list(j[np.argsort(-D[ys[j], xs[j]])[:per_sector]])
    P, ang = P[keep], ang[keep]
    if len(P) < 6:
        return []
    rng = np.random.default_rng(0)
    out = []
    for shift in (0, 1, -1):
        idx = (np.floor(ang / 45).astype(int) + shift) % 8
        best = (0, None)
        for _ in range(iters):
            pick = rng.choice(len(P), 4, replace=False)
            if len(set(idx[pick])) < 4:
                continue
            Hh = cv2.getPerspectiveTransform(P[pick], U[idx[pick]].astype(np.float32))
            q = cv2.perspectiveTransform(P[None], Hh)[0]
            d = np.linalg.norm(q - U[idx], axis=1)
            inl = d < tol
            # 每个编号只算最近的一个
            n_in = len(set(idx[inl]))
            if n_in > best[0]:
                best = (n_in, Hh, inl)
        if best[1] is None or best[0] < 5:
            continue
        inl = best[2]
        Hh, _ = cv2.findHomography(P[inl], U[idx[inl]].astype(np.float32), 0)
        if Hh is None:
            continue
        exp = cv2.perspectiveTransform(U[None].astype(np.float32), np.linalg.inv(Hh))[0]
        dang = (np.degrees(np.arctan2(exp[:, 0], -exp[:, 1]) - ANG) + 180) % 360 - 180
        out.append((exp, best[0], float(np.median(dang))))
    out.sort(key=lambda o: (-o[1], abs(o[2])))
    return out


def refine_dots(Mh, C, exp, iters=12, verbose=False):
    """exp: 8 个点在当前规范坐标里的起始位置（顺序 k=0..7）。"""
    hw, sr = int(DOT_HW * K), int(DOT_SR * K)
    res, step = 9.0, 1.0
    for it in range(iters):
        Mk = warp(Mh, C)
        meas, w = [], []
        for e in exp * K + S / 2:
            c, mx = sym_centre(Mk, e, hw, sr)
            meas.append(c if c is not None else (np.nan, np.nan))
            w.append(mx)
        meas, w, exp = np.array(meas, float), np.array(w), U
        ok = (w > MIN_DOT_SCORE) & np.isfinite(meas[:, 0])
        if ok.sum() < 5:
            return None, w, 9.0
        mc = ((meas - S / 2) / K).astype(np.float32)
        coarse = ADAPTIVE_THR and step > 0.01         # 还在大步收敛：放宽内点阈值、解完整单应
        thr = 0.03 if coarse else 0.012
        Cn, inl = cv2.findHomography(mc[ok], U[ok].astype(np.float32), cv2.RANSAC, thr)
        if Cn is None or inl.sum() < 5:
            return None, w, 9.0
        sel = np.where(ok)[0][inl.ravel() > 0]
        if len(sel) >= FULL_H_MIN_DOTS or coarse:
            Cn, _ = cv2.findHomography(mc[sel], U[sel].astype(np.float32), 0)
        else:                                        # 点少且常集中在一侧：只更新仿射，透视沿用前面的估计
            Ma, _ = cv2.estimateAffine2D(mc[sel], U[sel].astype(np.float32), method=cv2.LMEDS)
            if Ma is None:
                return None, w, 9.0
            Cn = np.vstack([Ma, [0, 0, 1]])
        C = Cn @ C
        C /= C[2, 2]
        res = float(np.abs(cv2.perspectiveTransform(mc[sel][None], Cn)[0] - U[sel]).max())
        step = float(np.abs(cv2.perspectiveTransform(U[None].astype(np.float32), Cn)[0] - U).max())
        if verbose:
            print(f'    iter {it}: dots {len(sel)}  scores {np.round(w, 2)}  resid {res:.4f}  step {step:.4f}')
        if step < 0.0005:
            break
    return C, w, res


def joint_refine(M, Mh, C, rounds=2, ring_w=0.5):
    """可见判定点 + 判定环边缘一起解单应：点钉到理想位置，环边缘点必须落在同一个圆上（半径自由）。
    点只在一侧时，透视主要由整圈的环边缘约束。"""
    from scipy.optimize import least_squares
    A0 = np.float64([[-1.2, -1.2], [1.2, -1.2], [1.2, 1.2], [-1.2, 1.2]])
    hw, sr = int(DOT_HW * K), int(DOT_SR * K)
    for _ in range(rounds):
        Mk = warp(Mh, C)
        meas, w = [], []
        for e in U * K + S / 2:
            c, mx = sym_centre(Mk, e, hw, sr)
            meas.append(c if c is not None else (np.nan, np.nan))
            w.append(mx)
        meas, w = np.array(meas, float), np.array(w)
        ok = (w > MIN_DOT_SCORE) & np.isfinite(meas[:, 0])
        _, frac, E = ring_fit(warp(M, C), return_points=True)
        if ok.sum() < 4 or E is None:
            return C
        P = (meas[ok] - S / 2) / K
        Q = U[ok]
        E = E.astype(np.float64)
        we = ring_w * np.sqrt(len(P) / len(E))

        def H_of(x):
            return cv2.getPerspectiveTransform(A0.astype(np.float32), (A0 + x[:8].reshape(4, 2)).astype(np.float32)).astype(np.float64)

        def proj(H, X):
            z = X @ H[2, :2] + H[2, 2]
            return (X @ H[:2, :2].T + H[:2, 2]) / z[:, None]

        def res(x):
            H = H_of(x)
            r1 = (proj(H, P) - Q).ravel()
            r2 = (np.linalg.norm(proj(H, E), axis=1) - x[8]) * we
            return np.concatenate([r1, r2])

        x0 = np.zeros(9)
        x0[8] = float(np.median(np.linalg.norm(E, axis=1)))
        sol = least_squares(res, x0, loss='soft_l1', f_scale=0.01, max_nfev=200)
        C = H_of(sol.x) @ C
        C /= C[2, 2]
    return C


def dot_consistency(Mh, C):
    """修正后 8 个点的块旋转到同一朝向后的两两相关：每个点取与其它点相关的中位数，再取最好 6 个点的平均。真判定点长得一样，值高；
    锁错到螺丝、按键边等别的对称结构时值低。"""
    Mk = warp(Mh, C)
    hw = int(0.08 * K)
    pats = []
    for k, (x, y) in enumerate(U * K + S / 2):
        xi, yi = int(round(x)), int(round(y))
        p = Mk[yi - hw: yi + hw + 1, xi - hw: xi + hw + 1]
        if p.shape != (2 * hw + 1,) * 2:
            continue
        R = cv2.getRotationMatrix2D((hw, hw), 45 * k, 1.0)       # 第 k 个点转到第 0 个点的朝向
        q = cv2.warpAffine(p, R, p.shape[::-1])[hw // 3: -hw // 3, hw // 3: -hw // 3]
        pats.append((q - q.mean()) / (q.std() + 1e-6))
    if len(pats) < 5:
        return 0.0
    n = len(pats)
    cm = np.array([[float((a * b).mean()) for b in pats] for a in pats])
    per_dot = np.sort([np.median(np.delete(cm[i], i)) for i in range(n)])[::-1]
    return float(np.mean(per_dot[:6]))           # 允许 2 个点被手臂常年挡住


SCALE_RR = np.arange(0.7, 1.45, 1 / K)   # 粗定位尺度可能差 ±30%：先在这个范围里找判定点的真实半径


def wide_ring_prefix(M, verbose=False):
    """斜拍很厉害时，粗定位的规范视图离正面很远（环偏心、尺度差 15% 以上），后面的同心假设都失效。
    先在宽范围（0.7~1.45）里拟合最清楚的那条环边（RANSAC 椭圆），把它变成以原点为圆心、半径 1 的正圆。
    返回 (C, 内点比例)；拟合不好时返回单位阵。"""
    C = np.eye(3)
    frac = 0.0
    for _ in range(3):
        Cr, frac, pts = ring_fit(warp(M, C), r_rng=(0.7, 1.45), return_points=True)
        if pts is None or frac < 0.45:
            return np.eye(3), frac
        (cx, cy), (w, h), ang = cv2.fitEllipse(pts)
        t = np.deg2rad(ang)
        R = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])
        Mx = R @ np.diag([1 / (w / 2), 1 / (h / 2)]) @ R.T        # 椭圆 -> 单位圆（不保留半径：判定环附近最清楚的边就当作 1）
        Cn = np.eye(3); Cn[:2, :2] = Mx; Cn[:2, 2] = -Mx @ np.array([cx, cy])
        C = Cn @ C
        if np.abs(Cn - np.eye(3)).max() < 0.01:
            break
    if verbose:
        print(f'  宽范围环拟合：内点 {frac:.0%}，修正量 {correction_size(C):.3f}')
    return C, frac


def scale_prefix(Mh, verbose=False):
    """粗定位尺度不准时（真实素材斜拍很厉害，可差 15% 以上）：在宽半径范围里按 45° 折叠，找 8 个点最清楚的半径 r0，
    整体缩放 1/r0。返回 (C, r0, 清晰度)；不确定时返回单位阵。"""
    pk = folded_peaks(deradial(Mh), n=1, rr=SCALE_RR, win=0.4)
    th0, r0, sharp = pk[0]
    if sharp < 6 or abs(r0 - 1) < 0.03:
        return np.eye(3), 1.0, sharp
    if verbose:
        print(f'  尺度预校正：判定点在半径 {r0:.3f}（清晰度 {sharp:.1f}），整体缩放 {1 / r0:.3f}')
    return np.diag([1 / r0, 1 / r0, 1.0]), float(r0), sharp


def calibrate(M, verbose=False, prefix=True):
    """M: 规范视图中位图（A 坐标）。返回 (C, info)：真实规范 = C · 当前规范；失败时 C=None。
    prefix：先做宽范围环拟合 + 折叠定尺度（强斜拍、粗定位偏得多时需要；手臂常挡一侧时反而可能坏事，所以两种都试）。"""
    Mh = hp(M, 0.05 * K)
    Cs = np.eye(3)
    if prefix:
        Cs, _ = wide_ring_prefix(M, verbose)              # 先定中心和形状
        Csc, r0, _ = scale_prefix(warp(Mh, Cs), verbose)  # 再按 8 个点折叠定尺度
        Cs = Csc @ Cs

    def affine_fix(C):
        frac = 0.0
        for _ in range(2):
            Cr, frac = ring_fit(warp(M, C))
            C = Cr @ C
        return C, frac

    C0, res = Cs, []
    for step, span in PERSP_GRID:                        # 透视分量：由粗到细的网格
        base, res = C0, []
        for p in np.arange(-span, span + 1e-9, step):
            for q in np.arange(-span, span + 1e-9, step):
                C, frac = affine_fix(np.array([[1, 0, 0], [0, 1, 0], [p, q, 1.0]]) @ base)
                if frac < 0.3:
                    continue
                pk = folded_peaks(deradial(warp(Mh, C)))
                res.append((pk[0][2], C, frac, pk))
        if not res:
            return None, dict(quality=-9.0, reason='判定环拟合失败')
        res.sort(key=lambda r: -r[0])
        C0 = res[0][1]
    sharp, C, frac, peaks = res[0]
    if verbose:
        print(f'  透视搜索：折叠清晰度 {sharp:.1f}，环拟合内点 {frac:.0%}')
    hyps = []
    for th0, r0, sh in peaks:                      # 折叠给出的假设：均匀 45°
        t = np.deg2rad(th0 + 45 * np.arange(8))
        hyps.append((f'折叠 扇区角 {th0:.2f}° 半径 {r0:.3f} 清晰度 {sh:.1f}', np.stack([np.sin(t), -np.cos(t)], 1) * r0))
    for t0, pts, sc in ring_dot_search(deradial(warp(Mh, C))):   # 沿环逐点：允许透视造成的角度不均
        hyps.append((f'沿环 起始角 {t0:.1f}° 得分 {sc:.1f}', pts))
    for exp, sc, roll in ring_peaks_ordered(deradial(warp(Mh, Cs))):   # 强透视：沿环按顺序取 8 个峰
        hyps.append((f'沿环顺序 得分 {sc:.1f} 滚转 {roll:+.1f}°', exp, Cs))
    for exp, n_in, roll in blob_ransac(deradial(warp(Mh, C))):   # 透视大时：候选点 + RANSAC
        hyps.append((f'RANSAC 内点 {n_in} 滚转 {roll:+.1f}°', exp))
    best = None
    for h in hyps:
        name, exp = h[0], h[1]
        base = h[2] if len(h) > 2 else C
        # 起始角要接近 22.5°（滚转先验 ±22.5°），且第 0 个点要在右上
        a0 = np.degrees(np.arctan2(exp[0, 0], -exp[0, 1])) % 360
        if not (0 <= a0 < 45):
            if verbose:
                print(f'  假设 {name}：第 0 点角度 {a0:.1f}° 不在 0~45°，跳过')
            continue
        Cf, w, r = refine_dots(Mh, base, exp, verbose=verbose)
        cons = dot_consistency(Mh, Cf) if Cf is not None else 0.0
        q = float(np.mean(np.sort(w)[-6:]) + cons - 3 * r) if Cf is not None and cons > MIN_CONSISTENCY else -9.0
        if verbose:
            print(f'  假设 {name} -> 一致性 {cons:.2f} 质量 {q:.3f}')
        if Cf is not None and q > -9.0 and (best is None or q > best[1]):
            best = (Cf, q, w, r, cons)
    if best is None:
        return None, dict(quality=-9.0, reason='判定点不够清楚')
    Cj = joint_refine(M, Mh, best[0]) if USE_JOINT else best[0]
    if dot_consistency(Mh, Cj) >= best[4] - 0.05:   # 联合精修不能把点弄糊
        best = (Cj,) + best[1:]
    return best[0], dict(quality=best[1], dot_scores=best[2], resid=best[3], consistency=best[4],
                        fold_sharpness=sharp, ring_frac=frac)


def debug_image(M, C, path):
    out = []
    for Cx in (np.eye(3), C):
        v = cv2.cvtColor(np.clip(warp(M, Cx), 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
        cv2.circle(v, (S // 2, S // 2), int(K), (0, 0, 255), 1, cv2.LINE_AA)
        for x, y in U * K + S / 2:
            cv2.drawMarker(v, (int(round(x)), int(round(y))), (0, 255, 0), cv2.MARKER_CROSS, 18, 1)
        out.append(v)
    cv2.imwrite(path, np.hstack(out))


def correction_size(C):
    """修正量：8 个判定点移动的最大值（环半径）。"""
    return float(np.abs(cv2.perspectiveTransform(U[None].astype(np.float32), C)[0] - U).max())


def main():
    a = sys.argv[1:]
    video, track_npz = a[0], a[1]
    n_pick = int(a[a.index('--frames') + 1]) if '--frames' in a else 80
    dbg = a[a.index('--debug') + 1] if '--debug' in a else None
    d = dict(np.load(track_npz))
    Hcan, Kt, D = track_hcan(d)
    ok = np.isfinite(Hcan[:, 0, 0])
    q = d['inliers'].astype(float) - 10 * np.nan_to_num(d['rms'], posinf=9)
    frames = pick_frames(ok, q, n_pick)
    if len(frames) < 10:
        print('跟踪成功的帧太少，无法校准')
        sys.exit(1)
    t0 = time.time()
    views, n_used = median_view(video, Hcan, frames)
    print(f'中位图：{n_used} 帧，{time.time()-t0:.0f}s', flush=True)
    C, info, j = calibrate_views(views, verbose=True)
    M = views[max(j, 0)]
    if C is None:
        print('校准失败：', info.get('reason'), '（保持原规范坐标）')
        sys.exit(2)
    print(f'修正量 {correction_size(C):.3f} 环半径；质量 {info["quality"]:.3f}；'
          f'点清晰度 {np.round(info["dot_scores"], 2)}；一致性 {info["consistency"]:.2f}；残差 {info["resid"]:.4f}', flush=True)
    if dbg:
        debug_image(M, C, dbg)
    if '--lock' in a:
        lin, lout = a[a.index('--lock') + 1], a[a.index('--lock') + 2]
        L = dict(np.load(lin))
        L['Hcan'] = np.array([C @ h for h in L['Hcan']])
        L['calib'] = C
        np.savez(lout, **L)
        print('写出', lout)
        return
    out = a[2]
    G = Kt @ C @ np.linalg.inv(Kt)                    # 旧模板像素 -> 新模板像素
    d['H'] = np.array([G @ h if np.isfinite(h[0, 0]) else h for h in d['H']])
    d['H0'] = G @ d['H0']
    d['calib'] = C
    np.savez(out, **d)
    # 重做参考帧模板（rescue.py 要用），从原帧按新 H0 变形，避免二次插值
    ref = int(d['ref_idx'])
    cap = cv2.VideoCapture(video)
    cap.set(cv2.CAP_PROP_POS_FRAMES, ref)
    okf, fr = cap.read()
    if okf:
        sc = float(d['scale'])
        g = cv2.resize(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
        T = int(d['T'])
        cv2.imwrite(out.replace('.npz', '_template.png'), cv2.warpPerspective(g, d['H0'], (T, T)))
    print('写出', out)


if __name__ == '__main__':
    main()
