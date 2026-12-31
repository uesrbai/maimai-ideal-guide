"""自动初始化：不用人工标点，从画面里找出机台屏幕，给出 track.py 需要的参考帧和 8 个判定点。

纯传统 CV，CPU 可跑，不依赖任何学习型模型。分两步，各管一件事：

  1. 本模块（粗定位，单帧）：
     a. 霍夫投票找椭圆：屏幕在斜拍下是椭圆。对每一组椭圆形状（大小、压缩比、压缩方向），
        每个 Canny 边缘点按梯度方向反推“椭圆中心应在哪”，在累加器里投票（广义霍夫变换）。
        用两条同心圆：判定环内缘（r≈0.92，向外变亮）和屏幕显示区边缘（r≈1.08，向外变暗）。
     b. 径向剖面验证：候选椭圆沿径向取亮度中位剖面（对数半径），与资产里的标准剖面做互相关，
        同时求出尺度（解决“找到的是哪一圈”）。
     c. 整段抽帧取共识：每帧一个假设，挑被最多其它帧支持、剖面相关最高的一帧做参考帧。
     粗定位只要“大致正对”：track.py 以参考帧自身为模板跟踪，粗定位的误差不会造成跟丢，
     只会让规范坐标整体带一个固定偏差，由下一步消掉。
  2. calibrate.py（精校准，整段）：跟踪完后，把很多帧变到规范视图取中位图（手和特效被去掉），
     在中位图上精确找 8 个判定点（按 45° 扇区折叠找点、逐点点对称中心），求出修正单应。

规范坐标：屏幕圆心为原点，判定环半径 = 1，y 向下；判定点在 22.5°+45°·k（从正上方顺时针）。
假设：机台竖直、手机大致竖着拍（滚转在 ±20° 左右以内）。

用法：
  python autoinit.py frame IMAGE                   # 单张图：打印 8 个判定点（源像素）
  python autoinit.py video VIDEO [--samples 30]    # 整段：挑参考帧，打印 track.py 命令
"""
import os, sys, time
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, 'assets')
ANG = np.deg2rad(22.5 + 45 * np.arange(8))
STAR = np.stack([np.sin(ANG), -np.cos(ANG)], 1).astype(np.float32)

CW = 270                           # 粗定位时画面缩放到的宽度
BIN = 2                            # 霍夫累加器的格子（粗定位像素）
# (半径, 沿外法线方向的梯度符号, 权重)：判定环内缘向外变亮，显示区边缘向外变暗
RINGS = ((1.08, -1.0, 1.0), (0.92, +1.0, 0.6))
RING_PX = (40, 100)                # 粗定位画面里判定环半径的搜索范围（像素，CW=270 时）
RING_PX_CLOSE = (108, 150)         # 近拍（只拍了中间屏幕）：判定环几乎占满画面
CLOSE_SEL = (0.55, 1.12)           # 近拍时径向剖面只比判定环以内（外面出了画面，或者没拍到按键）
TOPN = 8                           # 霍夫结果里保留的候选数
# 径向剖面
PROF_R = np.geomspace(0.4, 3.2, 160)
PROF_SEL = (0.6, 2.6)
LAM_MAX = 2.2                      # 尺度搜索范围 1/LAM_MAX..LAM_MAX


def view_A(S, ext):
    k = S / (2 * ext)
    return np.array([[k, 0, S / 2], [0, k, S / 2], [0, 0, 1]], float)


def to_gray(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return g.astype(np.float32)


def radial_profile(gray, Hc, radii, n_ang=120):
    """以规范坐标圆心为中心，各半径上一圈的亮度中位数。画面外的点不计。"""
    th = np.linspace(0, 2 * np.pi, n_ang, endpoint=False)
    X = (radii[None] * np.sin(th)[:, None]).astype(np.float32)
    Y = (-radii[None] * np.cos(th)[:, None]).astype(np.float32)
    P = cv2.perspectiveTransform(np.stack([X.ravel(), Y.ravel()], 1)[None], np.linalg.inv(Hc))[0]
    p = cv2.remap(gray, P[:, 0].reshape(X.shape), P[:, 1].reshape(X.shape), cv2.INTER_LINEAR,
                  borderMode=cv2.BORDER_CONSTANT, borderValue=np.nan)
    with np.errstate(all='ignore'):
        return np.nanmedian(p, 0), np.isfinite(p).mean(0)


# ---------------------------------------------------------------- 霍夫椭圆

def _shapes():
    out = []
    sizes = list(np.geomspace(RING_PX[0], RING_PX[1], 14)) + list(np.geomspace(RING_PX_CLOSE[0], RING_PX_CLOSE[1], 4))
    for s in sizes:
        for a in np.arange(0.48, 1.001, 0.065):
            for td in (np.deg2rad(np.arange(0, 180, 15)) if a < 0.99 else [0.0]):
                c, d = np.cos(td), np.sin(td)
                R = np.array([[c, -d], [d, c]])
                L = s * R @ np.diag([a, 1.0]) @ R.T          # 单位圆 -> 椭圆（对称，无滚转）
                per = np.pi * (3 * (1 + a) - np.sqrt((3 + a) * (1 + 3 * a))) * s
                out.append((L, per))
    return out


_SHAPES = None


def hough_ellipses(g, topn=TOPN):
    """g: 宽 CW 的灰度图。返回 [(票数, 中心(x,y), L)]，按票数降序、互不重复。"""
    global _SHAPES
    if _SHAPES is None:
        _SHAPES = _shapes()
    gb = cv2.GaussianBlur(g, (0, 0), 1.2)
    gx = cv2.Sobel(gb, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gb, cv2.CV_32F, 0, 1, ksize=3)
    e = cv2.Canny(np.clip(gb, 0, 255).astype(np.uint8), 25, 70) > 0
    ys, xs = np.nonzero(e)
    P = np.stack([xs, ys], 1).astype(np.float32)
    mag = np.hypot(gx[ys, xs], gy[ys, xs]) + 1e-6
    G = np.stack([gx[ys, xs], gy[ys, xs]], 1) / mag[:, None]
    W = np.minimum(mag, 200) / 200
    h, w = g.shape
    nb = (w // BIN + 1, h // BIN + 1)
    res = []
    for L, per in _SHAPES:
        acc = np.zeros(nb[0] * nb[1])
        for rho, sg, wt in RINGS:
            u = (sg * G) @ L                                   # 椭圆上法线为 n 的点对应的单位圆参数 ∝ Lᵀn
            u /= np.linalg.norm(u, axis=1, keepdims=True) + 1e-9
            C = P - rho * (u @ L.T)
            ix, iy = (C[:, 0] / BIN).astype(int), (C[:, 1] / BIN).astype(int)
            ok = (ix >= 0) & (ix < nb[0]) & (iy >= 0) & (iy < nb[1])
            acc += np.bincount(iy[ok] * nb[0] + ix[ok], W[ok] * wt, minlength=acc.size)
        acc = cv2.GaussianBlur(acc.reshape(nb[1], nb[0]).astype(np.float32), (0, 0), 1.0)
        _, mx, _, (x, y) = cv2.minMaxLoc(acc)
        res.append((mx / np.sqrt(per), ((x + .5) * BIN, (y + .5) * BIN), L))
    res.sort(key=lambda r: -r[0])
    out = []
    for sc, c, L in res:
        s = np.sqrt(abs(np.linalg.det(L)))
        if any(np.hypot(c[0] - o[1][0], c[1] - o[1][1]) < 8 and
               abs(np.log(s / np.sqrt(abs(np.linalg.det(o[2]))))) < 0.15 for o in out):
            continue
        out.append((sc, c, L))
        if len(out) >= topn:
            break
    return out


# ---------------------------------------------------------------- 剖面验证

_PROF = None


def _ref_profile():
    global _PROF
    if _PROF is None:
        _PROF = np.load(os.path.join(ASSETS, 'radial_profile.npy'))
    return _PROF


def profile_scale(g, Hc, band=PROF_SEL, lam_max=LAM_MAX):
    """候选的规范坐标（以找到的椭圆为单位圆）下取径向剖面，和标准剖面做对数尺度上的互相关。
    返回 (相关, λ)：真实判定环半径 = λ × 当前单位。band：比较哪一段半径（判定环半径的倍数）。"""
    ref = _ref_profile()
    dl = np.log(PROF_R[1] / PROF_R[0])
    sel = (PROF_R > band[0]) & (PROF_R < band[1])
    nsh = int(np.log(lam_max) / dl)
    wide = PROF_R[0] * np.exp(dl * np.arange(-nsh, len(PROF_R) + nsh))
    pm, cover = radial_profile(g, Hc, wide)
    i0 = nsh + np.argmax(sel)
    m = sel.sum()
    r = ref[sel]
    best = (-2.0, 1.0)
    for sh in range(-nsh, nsh + 1):
        seg, cv = pm[i0 + sh: i0 + sh + m], cover[i0 + sh: i0 + sh + m]
        if len(seg) < m or np.isnan(seg).any() or cv.min() < 0.3:
            continue
        c = np.corrcoef(seg, r)[0, 1]
        if c > best[0]:
            best = (c, float(np.exp(sh * dl)))
    return best


def detect(img, topn=TOPN):
    """单帧粗定位。返回候选列表 [dict(Hc, corr, votes)]（Hc: 源像素 -> 规范坐标），按 corr 降序。"""
    gray = to_gray(img)
    h, w = gray.shape
    f = CW / w
    g = cv2.resize(gray, (CW, int(round(h * f))), interpolation=cv2.INTER_AREA)
    gb = cv2.GaussianBlur(g, (0, 0), 1.0)
    out = []
    allc = hough_ellipses(g, topn * 8)
    size = lambda L: np.sqrt(abs(np.linalg.det(L)))
    cands = allc[:topn] + [x for x in allc[topn:] if size(x[2]) >= RING_PX_CLOSE[0] * 0.95][:3]   # 近拍的大环票数偏低，也要看
    for votes, c, L in cands:
        Hi = np.eye(3); Hi[:2, :2] = L; Hi[:2, 2] = c
        corr, lam = profile_scale(gb, np.linalg.inv(Hi))
        if size(L) >= RING_PX_CLOSE[0] * 0.95:   # 近拍的大环：外面出了画面或没拍到按键，只比判定环以内（只有内屏和判定点也能定位）
            c2, l2 = profile_scale(gb, np.linalg.inv(Hi), band=CLOSE_SEL, lam_max=1.3)
            if c2 - 0.05 > corr:                 # 同样相关时优先“看得到整台机台”的解释
                corr, lam = c2 - 0.05, l2
        Hi[:2, :2] = L * lam
        Hc = np.linalg.inv(Hi) @ np.diag([f, f, 1.0])
        out.append(dict(Hc=Hc / Hc[2, 2], corr=corr, votes=votes))
    out.sort(key=lambda d: -d['corr'])
    return out


def stars_of(Hc):
    return cv2.perspectiveTransform(STAR[None], np.linalg.inv(Hc))[0]


# ---------------------------------------------------------------- 整段挑参考帧

def _desc(Hc):
    """几何描述：圆心位置、判定环大小（源像素）。"""
    Hi = np.linalg.inv(Hc)
    p = cv2.perspectiveTransform(np.float32([[[0, 0], [1, 0], [0, 1]]]), Hi)[0]
    u, v = p[1] - p[0], p[2] - p[0]
    size = np.sqrt(abs(u[0] * v[1] - u[1] * v[0]))
    return p[0], size


def choose_reference(hyps, window=None):
    """hyps: [(帧号, 候选 dict)]。共识：同一机台在相邻抽样帧里位置/大小相近；
    返回被支持最多（其次 corr 最高）的那一个。window: 只和前后多少个抽样比（镜头会慢慢移动）。"""
    if not hyps:
        return None
    D = [_desc(h['Hc']) for _, h in hyps]
    best, best_key = None, None
    for i, (fi, h) in enumerate(hyps):
        c, s = D[i]
        sup = 0
        for j, (fj, h2) in enumerate(hyps):
            if j == i or (window and abs(i - j) > window):
                continue
            c2, s2 = D[j]
            if np.linalg.norm(c - c2) < 0.35 * s and abs(np.log(s / s2)) < 0.15:
                sup += 1
        key = (sup, h['corr'])
        if best_key is None or key > best_key:
            best, best_key = (fi, h, sup), key
    return best


def scan_video(video, samples=30, verbose=True):
    """整段均匀抽帧（流式 grab，不整段读进内存），每帧粗定位，返回 [(帧号, 最好的候选)]。"""
    cap = cv2.VideoCapture(video)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    want = set(np.linspace(n * 0.03, n * 0.97, samples).astype(int).tolist())
    hyps = []
    i = 0
    t0 = time.time()
    while i <= max(want):
        if not cap.grab():
            break
        if i in want:
            ok, fr = cap.retrieve()
            if ok:
                c = detect(fr)
                if c:
                    hyps.append((i, c[0]))
                    if verbose:
                        print(f'  frame {i}: corr {c[0]["corr"]:.3f}  ({time.time()-t0:.0f}s)', flush=True)
        i += 1
    return hyps


def auto_reference(video, samples=30, verbose=True):
    """返回 (参考帧号, 8 个判定点源像素 (8,2), 信息)。找不到返回 None。"""
    hyps = scan_video(video, samples, verbose)
    b = choose_reference(hyps, window=max(3, samples // 5))
    if b is None:
        return None
    fi, h, sup = b
    return fi, stars_of(h['Hc']), dict(corr=h['corr'], support=sup, sampled=len(hyps))


def from_marks(marks_json):
    """用画面框定位器的标注初始化：返回 (参考帧号, 8 个判定点源像素, 说明)；没有可用标注返回 None。
    优先用判定点（>=4 个，按内框椭圆上的角度顺序编号），其次用内框椭圆（判定环，规范半径 1）。"""
    import json, os
    if not os.path.exists(marks_json):
        return None
    m = json.load(open(marks_json, encoding='utf-8'))
    best = None
    for kf in m.get('keyframes', []):
        inner = kf.get('inner') or {}
        dots = kf.get('dots') or []
        score = (len(dots) >= 4) * 10 + (inner.get('ellipse') is not None) * 5 + len(inner.get('points', [])) * 0.1
        if score > 0 and (best is None or score > best[0]):
            best = (score, kf)
    if best is None:
        return None
    kf = best[1]
    inner = kf.get('inner') or {}
    el = inner.get('ellipse')
    dots = np.float32(kf.get('dots') or [])
    if el is None and len(dots) >= 5:
        (cx, cy), (w, h), ang = cv2.fitEllipse(dots)
        el = [cx, cy, w / 2, h / 2, ang]
    if el is None:
        return None
    cx, cy, a, b, ang = el
    t = np.deg2rad(ang)
    R = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])
    L = R @ np.diag([a, b]) @ R.T                      # 单位圆 -> 椭圆（对称，不含滚转：机台竖直、手机大致竖拍）
    Hi = np.eye(3); Hi[:2, :2] = L; Hi[:2, 2] = (cx, cy)
    Hc = np.linalg.inv(Hi)
    note = f'用标注初始化：帧 {kf["frame"]}，内框椭圆'
    if len(dots) >= 4:
        q = cv2.perspectiveTransform(dots[None], Hc)[0]          # 在内框归一化坐标里按角度给编号
        ang_d = np.degrees(np.arctan2(q[:, 0], -q[:, 1])) % 360
        # 透视会让角度不均匀：试一组整体滚转，取编号不重复、离理想角度最近的那个
        best_idx = None
        for roll in np.arange(-30, 30.5, 1.0):
            k = np.round((ang_d - roll - 22.5) / 45).astype(int) % 8
            if len(set(k.tolist())) < len(k):
                continue
            err = np.abs((ang_d - roll - 22.5 - 45 * k + 180) % 360 - 180).max()
            if best_idx is None or err < best_idx[1]:
                best_idx = (k, err)
        idx = best_idx[0] if best_idx is not None else np.zeros(len(dots), int)
        if best_idx is not None and len(set(idx.tolist())) == len(idx):
            Hd, _ = cv2.findHomography(dots, STAR[idx] * 1.0, 0)
            if Hd is not None:
                Hc = Hd
                note += f' + {len(dots)} 个判定点'
    return int(kf['frame']), stars_of(Hc / Hc[2, 2]), note


def fmt_points(stars):
    return ';'.join(f'{x:.1f},{y:.1f}' for x, y in stars)


def main():
    mode = sys.argv[1]
    if mode == 'frame':
        img = cv2.imread(sys.argv[2])
        c = detect(img)
        if not c:
            print('没找到机台')
            sys.exit(1)
        print(f'corr {c[0]["corr"]:.3f}\n{fmt_points(stars_of(c[0]["Hc"]))}')
    elif mode == 'video':
        samples = int(sys.argv[sys.argv.index('--samples') + 1]) if '--samples' in sys.argv else 30
        r = auto_reference(sys.argv[2], samples)
        if r is None:
            print('整段都没找到机台')
            sys.exit(1)
        fi, stars, info = r
        print(f'参考帧 {fi}（corr {info["corr"]:.3f}，{info["support"]}/{info["sampled"]} 个抽样帧支持）')
        print(f'python track.py {sys.argv[2]} {fi} "{fmt_points(stars)}" track.npz')
        print('跟踪完后再跑：python calibrate.py <视频> track.npz track_cal.npz')
    else:
        print(__doc__)


if __name__ == '__main__':
    main()
