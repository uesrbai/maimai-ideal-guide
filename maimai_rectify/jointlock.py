"""内外圈联合锁定：屏幕（判定点）、按键、（可选）音符一起解同一个画面位姿。

物理模型（不需要相机内参，所以不受 iPhone EIS 改内参的影响）：
  屏幕平面 z=0 上的点 (x,y) 在画面里是 G_s·(x,y,1)。高度为 h 的平面（按键凸出、黑色边沿也凸出）上的同一 (x,y)：
      G_h = G_s + h · v · e3ᵀ        v = K·r3（屏幕法线方向的消失点，随相机姿态缓慢变化）
  即“屏幕单应 + 秩 1 视差”。把 h_key·v 记为 w（按键层的视差向量，3 维齐次，G_s 归一化为 G_s[2,2]=1）。
  实测（data/ 三段全部帧，屏幕层和按键层是两套独立锁定）：按键位置 = 屏幕单应 + w，w 按 1 秒平滑后误差
  中位 0.4~1.5 px；黑色边沿的偏心方向与 w 一致，高度约为按键的 0.33~0.39 倍。
  所以：按键每帧的抖动完全由屏幕单应决定，w 只是慢变量。

每帧求解（屏幕单应 8 个自由度，w 给定）：
  残差 = 判定点（屏幕平面）+ 按键（经 w）+ 音符轨道约束（音符中心必须在 8 条轨道线上：只约束垂直于轨道的方向）
         + 对先验位姿的小正则（点很少时保持稳定），soft_l1 稳健损失。

用法：
  python jointlock.py analyze lockS.npz lockB.npz              # 看视差模型在这段素材上的吻合度
  python jointlock.py fuse lockS.npz lockB.npz outS.npz outB.npz [--sigma 1.0] [--key-w 0.7]
      两套独立锁定融合成一致的两层：屏幕层由 8 点 + 8 键共同决定，按键层 = 屏幕层 + 平滑视差。
      输出可直接给 render3.py / stabilize.py。
"""
import sys
import cv2
import numpy as np
from scipy.optimize import least_squares

ANG = np.deg2rad(22.5 + 45 * np.arange(8))
U = np.stack([np.sin(ANG), -np.cos(ANG)], 1)
DOTS = U * 1.0                      # 判定点（屏幕平面）
KEY_RHO = 1.33
KEYS = U * KEY_RHO                  # 按键参考点（按键平面，规范坐标）
ANCH = np.float64([[-1.2, -1.2], [1.2, -1.2], [1.2, 1.2], [-1.2, 1.2]])
PRIOR_W = 0.02                      # 先验正则：每 px 锚点位移的代价（相对 1 px 观测残差）
F_SCALE = 2.0                       # soft_l1 的拐点（px）


# ---------------------------------------------------------------- 基础

def proj(G, P):
    P = np.asarray(P, float)
    q = P @ G[:, :2].T + G[:, 2]
    return q[:, :2] / q[:, 2:3]


def norm_G(G):
    return G / G[2, 2]


def layer_G(Gs, w, scale=1.0):
    """高度为 scale·h_key 的平面的单应（scale=1 是按键，≈0.35 是黑色边沿）。"""
    G = norm_G(Gs).copy()
    G[:, 2] = G[:, 2] + scale * w
    return G


def parallax_of(Gs, Gb):
    """由两层单应求 w：a·Gb ≈ Gs + w e3ᵀ（前两列对齐求 a，第三列之差就是 w）。"""
    gs = norm_G(Gs)
    a = np.sum(gs[:, :2] * Gb[:, :2]) / np.sum(Gb[:, :2] ** 2)
    return a * Gb[:, 2] - gs[:, 2]


def robust_smooth(X, valid, sigma, med=15):
    """先滑动中位数去野值，再高斯平滑；无效帧插值。X: (n, d)。"""
    n = len(X)
    idx = np.where(valid)[0]
    Y = np.empty_like(X)
    for j in range(X.shape[1]):
        Y[:, j] = np.interp(np.arange(n), idx, X[idx, j])
    from scipy.ndimage import median_filter, gaussian_filter1d
    Y = median_filter(Y, size=(med, 1), mode='nearest')
    return gaussian_filter1d(Y, sigma, axis=0, mode='nearest')


# ---------------------------------------------------------------- 单帧联合求解

def persp64(src, dst):
    """4 点单应，float64（cv2.getPerspectiveTransform 是 float32，数值求导的小步长会被吃掉）。"""
    M = np.zeros((8, 8)); b = np.zeros(8)
    for k in range(4):
        x, y = src[k]; u, v = dst[k]
        M[2 * k] = [x, y, 1, 0, 0, 0, -u * x, -u * y]; b[2 * k] = u
        M[2 * k + 1] = [0, 0, 0, x, y, 1, -v * x, -v * y]; b[2 * k + 1] = v
    return np.append(np.linalg.solve(M, b), 1.0).reshape(3, 3)


def _H_of(x, G0, src=None):
    """参数 x：4 个锚点在画面里的位移（8 个数），相对先验 G0。"""
    src = proj(G0, ANCH) if src is None else src
    return norm_G(persp64(src, src + x.reshape(4, 2)) @ G0)


def _D_of(x, model, c0):
    """画面空间的修正 D（作用在先验 G0 前面），按自由度分级：
    full 8（4 锚点位移）/ affine 6 / similarity 4 / translation 2；c0 为观测点重心（去相关）。"""
    T = np.array([[1, 0, c0[0]], [0, 1, c0[1]], [0, 0, 1.0]])
    Ti = np.array([[1, 0, -c0[0]], [0, 1, -c0[1]], [0, 0, 1.0]])
    if model == 'affine':
        A = np.array([[1 + x[0] / 300, x[1] / 300, x[4]], [x[2] / 300, 1 + x[3] / 300, x[5]], [0, 0, 1.0]])
    elif model == 'similarity':
        s, th = 1 + x[0] / 300, x[1] / 300
        A = np.array([[s * np.cos(th), -s * np.sin(th), x[2]], [s * np.sin(th), s * np.cos(th), x[3]], [0, 0, 1.0]])
    else:                                            # translation
        A = np.array([[1, 0, x[0]], [0, 1, x[1]], [0, 0, 1.0]])
    return T @ A @ Ti


N_PARAM = dict(full=8, affine=6, similarity=4, translation=2)


LOWER = dict(full='affine', affine='similarity', similarity='translation', translation='translation')


def angular_span(a):
    """一组角度覆盖的范围（弧度）= 2π − 最大空档。"""
    a = np.sort(np.mod(a, 2 * np.pi))
    gaps = np.diff(np.concatenate([a, [a[0] + 2 * np.pi]]))
    return 2 * np.pi - gaps.max()


def pick_model(n_constraints):
    """有效约束（标量方程）越少，放开的自由度越少，避免过拟合。"""
    if n_constraints >= 14:
        return 'full'
    if n_constraints >= 10:
        return 'affine'
    if n_constraints >= 6:                           # 少于 3 个点：只敢平移（点都在一侧时转动/缩放外推不稳）
        return 'similarity'
    return 'translation'


def solve_frame(G0, w, dots=None, dot_w=None, keys=None, key_w=None, hits=None, notes=None,
                prior_w=PRIOR_W, key_weight=0.7, hit_weight=1.0, note_weight=0.5, model=None):
    """联合求屏幕单应 G_s（规范 -> 画面）。
      G0: 先验（上一轮或跟踪结果），w: 按键视差向量（3,）
      dots: (8,2) 画面像素，nan = 没看到；dot_w: (8,) 置信度 0..1
      keys: (8,2) 同上（按键参考点 r=1.33 在画面里的位置）
      hits: [(x, y, k)] 判定时刻的音符中心（由谱面 + 音频对点知道它此刻正好在第 k 个判定点上），等同一个判定点观测
      notes: [(x, y, lane)] 行进中的音符，只约束“在第 lane 条轨道线上”（lane=-1 取最近）。仿真显示单帧用处不大，默认不用
      model: 强制自由度（full/affine/similarity/translation），默认按约束数自动选
    返回 (G_s, info)。"""
    G0 = norm_G(G0)
    obs = []                                         # (规范点, 观测, 权重, 层)
    if dots is not None:
        for k in range(8):
            if np.isfinite(dots[k]).all() and (dot_w is None or dot_w[k] > 0):
                obs.append((DOTS[k], dots[k], 1.0 if dot_w is None else dot_w[k], 0.0))
    if keys is not None:
        for k in range(8):
            if np.isfinite(keys[k]).all() and (key_w is None or key_w[k] > 0):
                obs.append((KEYS[k], keys[k], key_weight * (1.0 if key_w is None else key_w[k]), 1.0))
    for x, y, k in (hits or []):
        obs.append((DOTS[int(k)], np.array([x, y], float), hit_weight, 0.0))
    nl = [(np.array([x, y], float), int(lane), note_weight) for x, y, lane in (notes or [])]
    n_c = 2 * len(obs) + len(nl)
    if n_c == 0:
        return G0, dict(n_obs=0, model='none')
    if model is None:
        model = pick_model(n_c)
        # 观测点都挤在一侧（角度覆盖 < 180°）：另一侧要外推，再降一级自由度
        angs = [np.arctan2(o[0][0], -o[0][1]) for o in obs] + [ANG[l] for _, l, _ in nl if l >= 0]
        if len(angs) >= 2 and angular_span(np.array(angs)) < np.pi:
            model = LOWER[model]
    Pc = np.array([o[0] for o in obs]) if obs else np.zeros((0, 2))
    Pi = np.array([o[1] for o in obs]) if obs else np.zeros((0, 2))
    Wt = np.array([o[2] for o in obs]) if obs else np.zeros(0)
    Lh = np.array([o[3] for o in obs]) if obs else np.zeros(0)
    src = proj(G0, ANCH)
    c0 = Pi.mean(0) if len(Pi) else src.mean(0)
    Gb0 = layer_G(G0, w)

    def G_of(x):
        if model == 'full':
            return _H_of(x, G0, src)
        return norm_G(_D_of(x, model, c0) @ G0)

    def residual(x):
        Gs = G_of(x)
        r = []
        if len(Pc):
            pred = np.empty_like(Pi)
            m0 = Lh == 0
            if m0.any():
                pred[m0] = proj(Gs, Pc[m0])
            if (~m0).any():
                pred[~m0] = proj(layer_G(Gs, w), Pc[~m0])
            r.append(((pred - Pi) * Wt[:, None]).ravel())
        if nl:
            Hs = np.linalg.inv(Gs)
            for p, lane, wt in nl:
                q = proj(Hs, p[None])[0]
                k = lane if lane >= 0 else int(np.argmin(np.abs(np.angle(np.exp(1j * (np.arctan2(q[0], -q[1]) - ANG))))))
                perp = q[0] * U[k, 1] - q[1] * U[k, 0]      # 到轨道线的有符号距离（规范单位）
                s = np.linalg.norm(proj(Gs, (q + U[k] * 0.01)[None])[0] - proj(Gs, q[None])[0]) / 0.01
                r.append(np.array([perp * s * wt]))
        # 先验：锚点位移（所有模型统一用锚点位移衡量，单位 px）
        r.append(prior_w * (proj(Gs, ANCH) - src).ravel())
        return np.concatenate(r)

    sol = least_squares(residual, np.zeros(N_PARAM[model]), loss='soft_l1', f_scale=F_SCALE,
                        max_nfev=200, diff_step=1e-3)
    Gs = G_of(sol.x)
    return Gs, dict(n_obs=len(obs), n_notes=len(nl), model=model, cost=float(sol.cost))


# ---------------------------------------------------------------- 整段

def load_G(path):
    L = np.load(path)
    G = np.array([np.linalg.inv(h) if np.isfinite(h).all() else np.full((3, 3), np.nan) for h in L['Hcan']])
    valid = np.isfinite(G[:, 0, 0])
    if 'status' in L.files:
        valid &= L['status'] == 0
    return L, G, valid


def estimate_parallax(Gs, Gb, valid, fps=29.97, sigma_s=1.0):
    W = np.zeros((len(Gs), 3))
    for i in np.where(valid)[0]:
        W[i] = parallax_of(Gs[i], Gb[i])
    return robust_smooth(W, valid, sigma_s * fps), W


def analyze(lockS, lockB):
    LS, Gs, vs = load_G(lockS)
    LB, Gb, vb = load_G(lockB)
    valid = vs & vb
    Ws, Wraw = estimate_parallax(Gs, Gb, valid)
    e0, e1, e2 = [], [], []
    for i in np.where(valid)[0]:
        kb = proj(Gb[i], KEYS)
        e0.append(np.abs(proj(norm_G(Gs[i]), KEYS) - kb).max())
        e1.append(np.abs(proj(layer_G(Gs[i], Wraw[i]), KEYS) - kb).max())
        e2.append(np.abs(proj(layer_G(Gs[i], Ws[i]), KEYS) - kb).max())
    f = lambda e: f'p50 {np.median(e):.2f} p95 {np.percentile(e, 95):.2f}'
    print(f'{valid.sum()} 帧（两层都有效）')
    print(f'  按键直接用屏幕单应投影：{f(e0)} px')
    print(f'  屏幕单应 + 逐帧视差：  {f(e1)} px')
    print(f'  屏幕单应 + 平滑视差：  {f(e2)} px   <- 联合锁定的模型误差上限')
    return Ws


def fuse(lockS, lockB, outS, outB, sigma_s=1.0, key_weight=0.7):
    """把两套独立锁定融合成一致的两层。观测 = 两套锁定各自给出的 8 点、8 键位置（画面像素）。"""
    LS, Gs, vs = load_G(lockS)
    LB, Gb, vb = load_G(lockB)
    both = vs & vb
    Ws, _ = estimate_parallax(Gs, Gb, both, sigma_s=sigma_s)
    n = len(Gs)
    HcS = np.array(LS['Hcan'], float).copy()
    HcB = np.array(LB['Hcan'], float).copy()
    moved = []
    finite = np.isfinite(np.array(LS['Hcan'], float)).all((1, 2))
    for i in range(n):
        if not vs[i]:
            if finite[i]:                            # 插值/沿用帧：屏幕层不动，按键层也由同一模型给出，保证两层一致
                HcB[i] = np.linalg.inv(layer_G(np.linalg.inv(HcS[i]), Ws[i]))
            continue
        dots = proj(Gs[i], DOTS)
        keys = proj(Gb[i], KEYS) if vb[i] else None
        G, _ = solve_frame(Gs[i], Ws[i], dots=dots, keys=keys, key_weight=key_weight)
        moved.append(np.abs(proj(G, DOTS) - dots).max())
        HcS[i] = np.linalg.inv(G)
        HcB[i] = np.linalg.inv(layer_G(G, Ws[i]))
    S = dict(LS); S['Hcan'] = HcS; S['parallax'] = Ws
    B = dict(LB); B['Hcan'] = HcB; B['parallax'] = Ws
    np.savez(outS, **S)
    np.savez(outB, **B)
    m = np.array(moved)
    print(f'融合 {len(m)} 帧：判定点相对原屏幕锁定移动 p50 {np.median(m):.2f} p95 {np.percentile(m, 95):.2f} px；'
          f'按键层 = 屏幕层 + 平滑视差（两层严格一致）')


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__); return
    if a[0] == 'analyze':
        analyze(a[1], a[2])
    elif a[0] == 'fuse':
        sig = float(a[a.index('--sigma') + 1]) if '--sigma' in a else 1.0
        kw = float(a[a.index('--key-w') + 1]) if '--key-w' in a else 0.7
        fuse(a[1], a[2], a[3], a[4], sig, kw)
    else:
        print(__doc__)


if __name__ == '__main__':
    main()
