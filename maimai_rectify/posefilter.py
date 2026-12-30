"""出片前的位姿时间滤波：画面不怎么动时，不让锁定里逐帧的小误差变成“不必要的回正”。

锁定（dotlock / jointlock）是逐帧独立解的：每帧都有一点测量误差。机位不动时，这点误差原样出现在回正版里，
看起来就是画面在轻微地来回“回正”。这里在出片前，对每帧位姿（4 个规范锚点在原片里的位置）做离线滤波：

1. 去离群：和前后 9 帧的中值差得太远（换算到 720 视图超过 OUT_PX）的帧，当作没测到，由邻居补；
2. 按运动快慢自适应：用中值轨迹估计机位移动速度；几乎不动时用很宽的窗口（最多 ±3·SIG_MAX 帧），
   在动时窗口变窄，跟得上真实运动；
3. 局部线性加权拟合（不是简单平均）：匀速移动时没有滞后，只去掉抖动。
不跨越“看不到机台”的段落；插值帧权重低。设 POSE_FILTER=0 关闭。
"""
import os
import cv2
import numpy as np
from scipy.ndimage import median_filter

ANCH = np.float32([[-1.2, -1.2], [1.2, -1.2], [1.2, 1.2], [-1.2, 1.2]])
OUT_UNIT = 248.4            # 720 视图里判定环半径的像素（和 render3 / dotlock 的统计口径一致）
OUT_PX = 6.0                # 离群阈值（720 视图像素）
SIG_MAX = float(os.environ.get('POSE_SIGMA', 8.0))   # 静止时的高斯宽度（帧）
SIG_MIN = 1.0
V0 = 0.5                    # 速度尺度（720 视图像素 / 帧）：比它慢就当作基本不动


def enabled():
    return os.environ.get('POSE_FILTER', '1') != '0'


def _anchors(Hcan):
    n = len(Hcan)
    P = np.full((n, 8), np.nan)
    for i, H in enumerate(Hcan):
        if H is not None and np.all(np.isfinite(H)):
            try:
                P[i] = cv2.perspectiveTransform(ANCH[None], np.linalg.inv(H).astype(np.float32))[0].ravel()
            except Exception:
                pass
    return P


def _segments(mask):
    idx = np.where(mask)[0]
    if not len(idx):
        return []
    cuts = np.where(np.diff(idx) > 1)[0]
    return np.split(idx, cuts + 1)


def _fit(X, w, sig):
    """按每帧的高斯宽度 sig 做加权局部线性拟合，返回拟合轨迹。"""
    n = len(X)
    t = np.arange(n, dtype=float)
    Y = np.empty_like(X)
    for k in range(n):
        r = int(np.ceil(3 * sig[k]))
        a, b = max(0, k - r), min(n, k + r + 1)
        ww = w[a:b] * np.exp(-0.5 * ((t[a:b] - t[k]) / sig[k]) ** 2)
        if ww.sum() < 1e-6:
            Y[k] = X[k]; continue
        dt = t[a:b] - t[k]
        S0, S1, S2 = ww.sum(), (ww * dt).sum(), (ww * dt * dt).sum()
        Sy, Sty = (ww[:, None] * X[a:b]).sum(0), (ww[:, None] * dt[:, None] * X[a:b]).sum(0)
        det = S0 * S2 - S1 * S1
        Y[k] = (Sy * S2 - Sty * S1) / det if det > 1e-9 * S0 * S0 else Sy / S0
    return Y


def smooth_poses(Hcan, status, far=None, hold_max=15, log=print, used=None):
    """返回 (新的 Hcan 列表, 统计 dict)。status: 0 锁定 / 1 插值 / 2 保持；far 大于 hold_max 的帧不动。"""
    n = len(Hcan)
    status = np.asarray(status)
    far = np.zeros(n, int) if far is None else np.asarray(far)
    P = _anchors(Hcan)
    usable = np.isfinite(P[:, 0]) & (status <= 1) & (far <= hold_max)
    w0 = np.where(status == 0, 1.0, 0.3) * usable
    if used is not None:                       # 这一帧锁定时用上的判定点越少越不可信
        w0 = w0 * np.clip(np.asarray(used, float) / 8.0, 0.1, 1.0) ** 2
    sc = np.linalg.norm(P[:, 2:4] - P[:, 0:2], axis=1) / 2.4          # 原片像素 / 规范单位
    to_out = OUT_UNIT / np.where(sc > 1e-6, sc, np.nan)
    Pn = P.copy()
    stats = dict(frames=int(usable.sum()), outliers=0, sigma_med=0.0, changed_p95=0.0)
    out = list(Hcan)
    sig_all, moved = [], []
    for seg in _segments(usable):
        if len(seg) < 5:
            continue
        X = P[seg]
        med = median_filter(X, size=(9, 1), mode='nearest')
        dev = np.max(np.linalg.norm((X - med).reshape(-1, 4, 2), axis=2), axis=1) * to_out[seg]
        w = w0[seg].copy()
        bad = dev > OUT_PX
        w[bad] = 0.0
        stats['outliers'] += int(bad.sum())
        # 速度：中值轨迹的中心差分，再取 15 帧中值，换成 720 视图像素 / 帧
        m2 = median_filter(med, size=(15, 1), mode='nearest')
        v = np.zeros(len(seg))
        if len(seg) >= 3:
            dv = np.gradient(m2, axis=0)
            v = np.max(np.linalg.norm(dv.reshape(-1, 4, 2), axis=2), axis=1) * to_out[seg]
        v = median_filter(np.nan_to_num(v), size=15, mode='nearest')
        sig = np.clip(SIG_MAX / (1.0 + (v / V0) ** 2), SIG_MIN, SIG_MAX)
        sig_all.append(sig)
        # 稳健迭代：和平滑轨迹差得多的帧逐步降权（连续几帧一起错时，单靠中值去不掉）
        Y = _fit(X, w, sig)
        for _ in range(3):
            r = np.max(np.linalg.norm((X - Y).reshape(-1, 4, 2), axis=2), axis=1) * to_out[seg]
            r = np.nan_to_num(r, nan=99.0)
            wr = w / (1.0 + (r / 2.0) ** 2)
            wr[r > OUT_PX] = 0.0
            Y = _fit(X, wr, sig)
        stats['outliers'] += int((np.max(np.linalg.norm((X - Y).reshape(-1, 4, 2), axis=2), axis=1) * to_out[seg] > OUT_PX).sum())
        Pn[seg] = Y
        moved.append(np.max(np.linalg.norm((Y - X).reshape(-1, 4, 2), axis=2), axis=1) * to_out[seg])
        for k, i in enumerate(seg):
            out[i] = cv2.getPerspectiveTransform(np.float32(Y[k].reshape(4, 2)), ANCH).astype(np.float64)
    if sig_all:
        stats['sigma_med'] = float(np.median(np.concatenate(sig_all)))
        stats['changed_p95'] = float(np.percentile(np.concatenate(moved), 95))
    log(f"pose filter: {stats['frames']} frames, outliers replaced {stats['outliers']}, "
        f"median window sigma {stats['sigma_med']:.1f} frames, change p95 {stats['changed_p95']:.2f} px (720 view)")
    return out, stats


def apply_to_layer(Hcan_raw, Hcan_new, Hlayer):
    """把屏幕层的滤波修正原样用到另一层（按键层）：G_new = G_s' · G_s⁻¹ · G_layer（G = H⁻¹，规范 -> 原片）。"""
    res = list(Hlayer)
    for i in range(min(len(Hcan_raw), len(Hlayer))):
        a, b, c = Hcan_raw[i], Hcan_new[i], Hlayer[i]
        if a is None or c is None or not (np.all(np.isfinite(a)) and np.all(np.isfinite(b)) and np.all(np.isfinite(c))):
            continue
        if np.allclose(a, b):
            continue
        Gs, Gs2, Gl = np.linalg.inv(a), np.linalg.inv(b), np.linalg.inv(c)
        res[i] = np.linalg.inv(Gs2 @ np.linalg.inv(Gs) @ Gl)
    return res

# ---------------------------------------------------------------- 用画面背景量出的相机运动做参照

SONG_RECT = np.float32([[-1.7, -3.05], [1.7, -3.05], [1.7, -1.9], [-1.7, -1.9]])   # 上方歌曲屏（副屏），规范坐标（判定环半径 = 1）


def camera_motion(video, Hcan, scale=0.5, log=print, ref='both'):
    """量每帧的相机运动，累积成 C[i]：第 0 帧坐标 -> 第 i 帧坐标（原片像素）。量不出来的帧当作没动，ok[i]=False。

    ref='both'（默认）：背景 + 上方歌曲屏一起，相似变换。
    ref='background'：只用背景（机台侧面、墙；避开屏幕、按键圈和歌曲屏）。
    ref='song'：只用歌曲屏，单应；歌曲屏不在画面里或特征太少的帧退回背景。
    实测（滤波后判定环和“8 个判定点都看到”的锁定帧比，p95）：新视频 背景 1.47 / 只用歌曲屏 4.14 / 两者 1.39 px；
    IMG_5142 1.45 / 3.12 / 1.50 px —— 只用歌曲屏明显更差（不同平面、画面内容在变），所以默认两者一起，不单独作为开关。
    歌曲屏和主屏幕不在一个平面上，只是辅助参照；精确对齐仍然靠内框（判定环）和外框（按键）的锁定。"""
    cap = cv2.VideoCapture(video)
    n = len(Hcan)
    C = np.tile(np.eye(3), (n, 1, 1))
    ok = np.zeros(n, bool)
    used_song = 0
    prev, prev_bg, prev_song = None, None, None
    S = np.diag([scale, scale, 1.0]); Si = np.linalg.inv(S)
    circ = np.float32([[np.cos(a) * 1.6, np.sin(a) * 1.6] for a in np.linspace(0, 2 * np.pi, 48, endpoint=False)])
    last_H = None

    def lk(p0, g0, g1):
        if p0 is None or len(p0) < 8:
            return None, None
        p1, st, _ = cv2.calcOpticalFlowPyrLK(g0, g1, p0, None, winSize=(21, 21), maxLevel=3)
        good = st.ravel() == 1
        return p0[good], p1[good]

    for i in range(n):
        okf, fr = cap.read()
        if not okf:
            break
        g = cv2.cvtColor(cv2.resize(fr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        h, w = g.shape
        H = Hcan[i] if Hcan[i] is not None and np.all(np.isfinite(Hcan[i])) else last_H
        bg_mask = np.full(g.shape, 255, np.uint8)
        song_mask = np.zeros(g.shape, np.uint8)
        song_in = 0.0
        if H is not None:
            last_H = H
            try:
                G = (S @ np.linalg.inv(H)).astype(np.float32)
                cv2.fillPoly(bg_mask, [np.round(cv2.perspectiveTransform(circ[None], G)[0]).astype(np.int32)], 0)
                sp = cv2.perspectiveTransform(SONG_RECT[None], G)[0]
                cv2.fillPoly(bg_mask, [np.round(sp).astype(np.int32)], 0)        # 歌曲屏画面会变，背景里不要
                cv2.fillPoly(song_mask, [np.round(sp).astype(np.int32)], 255)
                area = abs(cv2.contourArea(sp))
                song_in = (song_mask > 0).sum() / area if area > 1 else 0.0       # 歌曲屏有多少在画面里
            except Exception:
                pass
        if prev is not None:
            step = None
            if ref in ('song', 'both') and song_in > 0.6:
                a0, a1 = lk(prev_song, prev, g)
                if ref == 'song' and a0 is not None and len(a0) >= 12:
                    M, inl = cv2.findHomography(a0, a1, cv2.RANSAC, 1.5)
                    if M is not None and inl is not None and inl.sum() >= 10:
                        step = Si @ M @ S; used_song += 1
                elif ref == 'both':
                    b0, b1 = lk(prev_bg, prev, g)
                    parts = [(x0, x1) for x0, x1 in ((a0, a1), (b0, b1)) if x0 is not None and len(x0)]
                    if parts:
                        x0 = np.concatenate([p[0] for p in parts]); x1 = np.concatenate([p[1] for p in parts])
                        if len(x0) >= 12:
                            M, inl = cv2.estimateAffinePartial2D(x0, x1, method=cv2.RANSAC, ransacReprojThreshold=1.5)
                            if M is not None and inl is not None and inl.sum() >= 10:
                                step = Si @ np.vstack([M, [0, 0, 1]]) @ S; used_song += 1
            if step is None:                                  # 背景（默认，或歌曲屏用不了时）
                b0, b1 = lk(prev_bg, prev, g)
                if b0 is not None and len(b0) >= 12:
                    M, inl = cv2.estimateAffinePartial2D(b0, b1, method=cv2.RANSAC, ransacReprojThreshold=1.5)
                    if M is not None and inl is not None and inl.sum() >= 10:
                        step = Si @ np.vstack([M, [0, 0, 1]]) @ S
            if step is not None:
                C[i] = step @ C[i - 1]; ok[i] = True
            else:
                C[i] = C[i - 1]
        prev = g
        prev_bg = cv2.goodFeaturesToTrack(g, 300, 0.01, 8, mask=bg_mask)
        prev_song = cv2.goodFeaturesToTrack(g, 200, 0.005, 5, mask=song_mask) if ref != 'background' and song_in > 0.6 else None
        if i % 1000 == 0:
            log(f'camera motion {i}/{n}')
    log(f'camera motion ({ref}): measured on {ok.sum()}/{max(1, n - 1)} frame pairs'
        + (f', song screen used on {used_song}' if ref != 'background' else ''))
    return C, ok


def smooth_with_camera(Hcan, status, far, C, cam_ok, hold_max=15, used=None, log=print, sigma=12.0):
    """机台本身不动：把每帧位姿换到“扣掉相机运动”的坐标里（应当几乎不变），在那里做稳健平滑，再按相机运动放回去。
    这样成品跟着相机的真实运动走（没有滞后），锁定逐帧的误差、连续几帧锁错都被压掉。"""
    n = len(Hcan)
    status = np.asarray(status); far = np.asarray(far)
    P = _anchors(Hcan)
    usable = np.isfinite(P[:, 0]) & (status <= 1) & (far <= hold_max)
    w0 = np.where(status == 0, 1.0, 0.3) * usable
    if used is not None:
        w0 = w0 * np.clip(np.asarray(used, float) / 8.0, 0.1, 1.0) ** 2
    Ci = np.linalg.inv(C)
    Q = np.full_like(P, np.nan)                     # 扣掉相机运动后的锚点
    for i in np.where(usable)[0]:
        Q[i] = cv2.perspectiveTransform(P[i].reshape(1, 4, 2).astype(np.float64), Ci[i]).ravel()
    sc = np.linalg.norm(P[:, 2:4] - P[:, 0:2], axis=1) / 2.4
    to_out = OUT_UNIT / np.where(sc > 1e-6, sc, np.nan)
    out = list(Hcan)
    moved, nbad = [], 0
    for seg in _segments(usable):
        if len(seg) < 5:
            continue
        X = Q[seg]; w = w0[seg].copy()
        sig = np.full(len(seg), sigma)
        Y = _fit(X, w, sig)
        for _ in range(4):
            r = np.nan_to_num(np.max(np.linalg.norm((X - Y).reshape(-1, 4, 2), axis=2), axis=1) * to_out[seg], nan=99.0)
            wr = w / (1.0 + (r / 1.5) ** 2)
            wr[r > OUT_PX] = 0.0
            Y = _fit(X, wr, sig)
        r = np.nan_to_num(np.max(np.linalg.norm((X - Y).reshape(-1, 4, 2), axis=2), axis=1) * to_out[seg], nan=99.0)
        nbad += int((r > OUT_PX).sum())
        for k, i in enumerate(seg):
            Yi = cv2.perspectiveTransform(Y[k].reshape(1, 4, 2).astype(np.float64), C[i])[0]
            moved.append(np.max(np.linalg.norm(Yi - P[i].reshape(4, 2), axis=1)) * to_out[i])
            out[i] = cv2.getPerspectiveTransform(np.float32(Yi), ANCH).astype(np.float64)
    log(f'pose filter (camera-referenced): {int(usable.sum())} frames, frames disagreeing with camera motion {nbad}, '
        f'change p95 {np.percentile(moved, 95) if moved else 0:.2f} px (720 view)')
    return out
