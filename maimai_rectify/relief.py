"""按高度取样的回正渲染（替代两层拼接 + 径向重排 + 固定 edgecrop）。

模型（见 jointlock.py）：规范坐标 (x,y) 处、高度 h 的点在画面里是 G_s·(x,y,1) + h·w
（G_s 屏幕单应，G_s[2,2]=1；w 按键层视差向量；h 以按键高度为 1）。机台正面近似为旋转对称的“高度剖面” h(r)：
    r < 1.125              屏幕（显示区）   h = 0
    1.125 ~ R_L            黑边内壁（斜面，不取样）
    R_L(≈1.15) ~ LIP_OUT   黑色边沿顶面     h = h_lip（默认 0.35；有 edgefix.npz 时由实测正弦拟合 R_L 和 h_lip）
    LIP_OUT ~ PANEL_IN     过渡到按键面     线性
    ≥ PANEL_IN             按键面和外壳     h = 1
输出每个像素一次 remap 回原片：没有拼缝，也没有重影（屏幕边缘的内容只在 h=0 处取一次）。

斜拍的“一边多一边少”：
  - 远侧露出的黑边内壁：剖面在 R_L 处直接从 0 跳到 h_lip，内壁（0<h<h_lip 的竖直面）不会被取样，自然消失。
  - 近侧被黑边挡住的一圈屏幕：用几何算出每帧屏幕的可见半径 r_vis(θ)（黑边内沿投回屏幕平面），
    取最小值减余量得到对称裁切半径 r_c(t)，时间上平滑；输出里屏幕显示到 r_c，外面从黑边顶面开始，
    [r_c, R_HI] 线性对应到 [R_L, R_HI]（按键环略微内收补上，R_HI 外不动）。不画黑框。
  - 侧壁等真正 3D 的东西仍会有少量偏离（单一高度剖面表达不了），这是平面回正的极限。

用法（库）：
    R = Relief(view_rect, W, profile=Profile(h_lip=0.2))
    r_c = crop_radii(G_list, w_list, profile)          # 整段，平滑后
    mx, my = R.maps(G_s, w, r_c[i])                     # 每帧
    out = cv2.remap(frame, mx, my, cv2.INTER_LANCZOS4)
命令行：
    python relief.py lip lockS.npz lockB.npz edgefix.npz   # 由 edgecrop 量到的黑边正弦拟合黑边位置和高度
"""
import sys
import numpy as np
from scipy.ndimage import gaussian_filter1d, minimum_filter1d
import jointlock as jl

DISPLAY_R = 1.125           # 屏幕显示区边缘
R_L = 1.15                  # 黑边顶面内沿（遮挡屏幕的那条边）；实测 1.145~1.16
LIP_OUT = 1.21              # 黑边顶面外沿
PANEL_IN = 1.27             # 按键面开始
R_HI = 1.75                 # 裁切重排的外界（再往外不动）
CROP_MARGIN = 0.006         # 裁切余量（环半径）
CROP_SMOOTH_S = 1.0         # 裁切半径的时间平滑（秒）
DEFAULT_HLIP = 0.35
_TH = np.linspace(0, 2 * np.pi, 360, endpoint=False)


MIN_SAFETY = 0.01                  # 模型误差余量下限（环半径）


class Profile:
    """safety: 黑边模型的误差余量（环半径）。屏幕多裁 safety，黑边从 r_lip + safety 开始取样：
    宁可吃掉一点黑边，也不让屏幕内容（尤其是白色菜单）漏进黑边带、或内壁露出来。"""
    def __init__(self, h_lip=DEFAULT_HLIP, h_panel=1.0, r_lip=R_L, safety=MIN_SAFETY, offset=(0.0, 0.0)):
        self.h_lip, self.h_panel, self.r_lip = float(h_lip), float(h_panel), float(r_lip)
        self.safety = max(float(safety), MIN_SAFETY)
        self.offset = np.asarray(offset, float)      # 黑边层的整段平移修正（规范坐标），吸收按键视差估计的固定偏差

    def offset_weight(self, r):
        """黑边处全量，到按键面渐变为 0（按键层以锁定为准）；屏幕为 0。"""
        r = np.asarray(r, np.float64)
        k = np.clip((PANEL_IN - r) / (PANEL_IN - LIP_OUT), 0, 1)
        return np.where(r < self.r_lip, 0.0, k)

    def __call__(self, r):
        r = np.asarray(r, np.float64)
        h = np.where(r < self.r_lip, 0.0, self.h_lip)
        ramp = np.clip((r - LIP_OUT) / (PANEL_IN - LIP_OUT), 0, 1)
        return np.where(r < LIP_OUT, h, self.h_lip + ramp * (self.h_panel - self.h_lip))


def lip_curve(Gs, w, h_lip, r_lip=R_L, offset=(0.0, 0.0)):
    """黑边顶面内沿（半径 r_lip、高度 h_lip）沿视线投回屏幕平面的曲线半径（按 _TH 各方向）。
    斜拍时它是偏心的圆：近侧压进屏幕，远侧离开屏幕（露出内壁）。edgecrop 量的就是这条曲线。"""
    Gs = jl.norm_G(Gs)
    P = np.stack([r_lip * np.sin(_TH), -r_lip * np.cos(_TH)], 1) + np.asarray(offset, float)
    q = jl.proj(np.linalg.inv(Gs), jl.proj(jl.layer_G(Gs, w, h_lip), P))
    ang = np.mod(np.arctan2(q[:, 0], -q[:, 1]), 2 * np.pi)
    rad = np.hypot(q[:, 0], q[:, 1])
    o = np.argsort(ang)
    return np.interp(_TH, ang[o], rad[o], period=2 * np.pi)


def visible_radius(Gs, w, h_lip, r_lip=R_L, offset=(0.0, 0.0)):
    """屏幕在每个方向上没被黑边挡住的最大半径 r_vis(θ)。"""
    return np.minimum(lip_curve(Gs, w, h_lip, r_lip, offset), DISPLAY_R)


def crop_radii(G_list, w_list, profile, valid=None, fps=29.97):
    """整段的对称裁切半径 r_c(t)：每帧 min_θ r_vis − 余量；先取 ±0.5 s 内的最小值（宁可多裁一点，
    不让内壁露出来），再高斯平滑（不呼吸）。"""
    n = len(G_list)
    valid = np.ones(n, bool) if valid is None else np.asarray(valid, bool)
    rc = np.full(n, np.nan)
    for i in range(n):
        if valid[i]:
            rc[i] = (visible_radius(G_list[i], w_list[i], profile.h_lip, profile.r_lip, profile.offset).min()
                     - CROP_MARGIN - profile.safety)
    if not np.isfinite(rc).any():
        return np.full(n, DISPLAY_R)
    idx = np.where(np.isfinite(rc))[0]
    rc = np.interp(np.arange(n), idx, rc[idx])
    rc = minimum_filter1d(rc, int(fps) | 1, mode='nearest')
    return np.minimum(gaussian_filter1d(rc, CROP_SMOOTH_S * fps, mode='nearest'), DISPLAY_R)


class Relief:
    def __init__(self, rect, W, profile=None):
        x0, x1, y0, y1 = rect
        s = W / (x1 - x0)
        self.W = W
        self.H = int(round((y1 - y0) * s)) // 2 * 2
        yv, xv = np.mgrid[0:self.H, 0:self.W].astype(np.float64)
        self.u = xv / s + x0                          # 与 render3.view_matrix 同一约定
        self.v = yv / s + y0
        self.r = np.hypot(self.u, self.v)
        self.du = self.u / np.maximum(self.r, 1e-9)
        self.dv = self.v / np.maximum(self.r, 1e-9)
        self.profile = profile or Profile()

    def source_radius(self, r_c):
        """输出半径 -> 规范半径（对称裁切的径向重排）。"""
        r = self.r
        rl_ = self.profile.r_lip + self.profile.safety
        inner = r <= r_c
        mid = (r > r_c) & (r < R_HI)
        rs = r.copy()
        rs[mid] = rl_ + (r[mid] - r_c) * (R_HI - rl_) / (R_HI - r_c)      # 跳过内壁：裁切线外直接是黑边顶面
        rs[inner] = r[inner]
        return rs

    def maps(self, Gs, w, r_c=DISPLAY_R):
        """每个输出像素回到原片的位置（float32 maps）。"""
        Gs = jl.norm_G(Gs)
        rs = self.source_radius(r_c)
        X, Y = self.du * rs, self.dv * rs
        if np.any(self.profile.offset):
            k = self.profile.offset_weight(rs)
            X = X + k * self.profile.offset[0]
            Y = Y + k * self.profile.offset[1]
        h = self.profile(rs)
        hx, hy, hz = h * w[0], h * w[1], h * w[2]
        z = Gs[2, 0] * X + Gs[2, 1] * Y + Gs[2, 2] + hz
        mx = (Gs[0, 0] * X + Gs[0, 1] * Y + Gs[0, 2] + hx) / z
        my = (Gs[1, 0] * X + Gs[1, 1] * Y + Gs[1, 2] + hy) / z
        return mx.astype(np.float32), my.astype(np.float32)

    def screen_mask(self, r_c):
        """纯屏幕版：可见的圆盘（抗锯齿）。"""
        s = self.W / (self.u.max() - self.u.min())
        return np.clip((r_c - self.r) * s + 0.5, 0, 1).astype(np.float32)


def fit_lip(G_list, w_list, lip_abc, valid=None, with_offset=True):
    """用量到的黑边正弦 r_lip(θ)=a+b·sinθ−c·cosθ 拟合黑边顶面内沿半径 R_L、高度 h_lip，
    以及（with_offset）一个整段平移修正 (dx, dy)。返回 (r_lip, h_lip, offset, 残差 RMS)。
    残差小说明“屏幕 + 高度 × 视差”的模型在这段素材上成立；建议 Profile(safety=1.5×残差)。"""
    a, b, c = lip_abc
    target = a + b * np.sin(_TH) - c * np.cos(_TH)
    idx = np.where(np.ones(len(G_list), bool) if valid is None else valid)[0]
    idx = idx[:: max(1, len(idx) // 60)]
    S_, C_ = np.sin(_TH), -np.cos(_TH)
    best = (np.inf, R_L, DEFAULT_HLIP, np.zeros(2))
    for h in np.arange(0.0, 1.01, 0.02):
        base = np.median([lip_curve(G_list[i], w_list[i], h, 1.15) for i in idx], 0) - 1.15
        # 半径 R_L 与小平移对曲线近似是线性的：r(θ) ≈ R_L + base(θ) + dx·sinθ − dy·cosθ（dy 沿 y 向下）
        e = target - base
        if with_offset:
            M = np.column_stack([np.ones_like(_TH), S_, C_])
            sol, *_ = np.linalg.lstsq(M, e, rcond=None)
            r_lip, off = sol[0], np.array([sol[1], sol[2]])
        else:
            r_lip, off = float(np.mean(e)), np.zeros(2)
        if not (1.125 <= r_lip <= 1.22):
            continue
        cur = np.median([lip_curve(G_list[i], w_list[i], h, r_lip, off) for i in idx], 0)
        err = float(np.sqrt(np.mean((cur - target) ** 2)))
        if err < best[0]:
            best = (err, float(r_lip), float(h), off)
    return best[1], best[2], best[3], best[0]


def measure_lip_curve(frames, G_list, view_W=720):
    """在“单平面（只用屏幕单应）”的 cabinet 渲染中位图上量黑边正弦（复用 edgecrop 的测量）。
    这样量到的曲线就在屏幕平面规范坐标里，正是 lip_curve 预测的那条。frames: 灰度或彩色帧的可迭代对象。
    返回 (a, b, c, 角度覆盖率)。"""
    import cv2
    import render3 as r3
    import edgecrop as ec
    A, W, Hh = r3.view_matrix(r3.VIEWS['cabinet'], view_W)
    st = []
    for fr, G in zip(frames, G_list):
        st.append(cv2.warpPerspective(fr, A @ np.linalg.inv(jl.norm_G(G)), (W, Hh)))
    med = np.median(np.array(st), 0).astype(np.uint8)
    P = ec.polar(med)
    C = ec.crescent(P)
    if len(C) < 180:
        E = ec.candidates(P, k=2, rmin=1.135, rmax=1.24)
        C = E if len(C) == 0 else np.vstack([C, E])
    if len(C) < 30:
        return 1.125, 0.0, 0.0, 0.0
    p, cover = ec.fit_sinusoid(C, tol=0.015)
    return float(p[0]), float(p[1]), float(p[2]), float(cover)


def calibrate(frames, G_sample, w_sample, G_all, w_all, valid=None):
    """整段标定：返回 Profile（黑边位置、高度、余量）和说明。没量到黑边（正面拍）时用默认值、不裁。"""
    a, b, c, cover = measure_lip_curve(frames, G_sample)
    if cover < 0.2:
        return Profile(h_lip=0.0, r_lip=DISPLAY_R), dict(cover=cover, note='没量到黑边（正面拍？），不做黑边处理')
    r_lip, h, off, e = fit_lip(G_all, w_all, (a, b, c), valid)
    return (Profile(h_lip=h, r_lip=r_lip, safety=1.5 * e, offset=off),
            dict(lip=(a, b, c), cover=cover, r_lip=r_lip, h_lip=h, offset=off, resid=e))


def main():
    a = sys.argv[1:]
    if a and a[0] == 'lip':
        _, Gs, vs = jl.load_G(a[1])
        LB = np.load(a[2])
        W = LB['parallax'] if 'parallax' in LB.files else jl.estimate_parallax(Gs, jl.load_G(a[2])[1], vs)[0]
        r_lip, h, off, e = fit_lip(Gs, W, np.load(a[3])['lip'], vs)
        rc = np.median(crop_radii(Gs, W, Profile(h, r_lip=r_lip, safety=1.5 * e, offset=off), vs)[vs])
        print(f'黑边顶面内沿 R_L = {r_lip:.3f}，高度 h_lip = {h:.2f}（按键高度 = 1），拟合残差 {e:.4f} 环半径；'
              f'对称裁切半径中位 {rc:.3f}')
    else:
        print(__doc__)


if __name__ == '__main__':
    main()
