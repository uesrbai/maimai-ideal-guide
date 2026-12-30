"""GPU 路线的检测步骤：模型逐帧找 16 个点 -> 每帧屏幕单应 -> 写成和 CPU 路线一样的 work/track2.npz。

替代 CPU 路线的 track（自动找机台 + 跟踪）、calibrate、rescue 三步，后面的锁定、联合求解、渲染两条路线共用。

  python kp_detect.py sdr.mp4 track2.npz [--model kpnet.onnx] [--conf 0.35] [--batch 16]

每帧：
  1. 模型出 16 个点和置信度（热力图峰值）
  2. 判定点 >= 4 个可信 -> 屏幕层单应；按键 >= 4 个可信 -> 按键层单应；两层都有的帧估视差，整段平滑
  3. jointlock.solve_frame 用判定点 + 按键（经视差模型）联合求屏幕单应；点少时自动降自由度
同时存 work/kp_points.npz（每帧 16 个点和置信度），给分析包和对比用。
"""
import argparse, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
import kpnet as kn
import jointlock as jl
from track import SCALE, T, RT


def to_track_H(G):
    """规范 -> 原图 的 G 换成 track.npz 的 H（跟踪分辨率原图像素 -> 模板像素）。"""
    Hc = np.linalg.inv(G); Hc /= Hc[2, 2]
    K = np.array([[RT, 0, T / 2], [0, RT, T / 2], [0, 0, 1]])
    D = np.diag([SCALE, SCALE, 1.0])
    H = K @ Hc @ np.linalg.inv(D)
    return H / H[2, 2]


def fit_layer(pts, ok, ref):
    """ok 个点（>= 4）拟合 规范 -> 画面 的单应，RANSAC 去掉错点。"""
    if ok.sum() < 4:
        return None
    G, inl = cv2.findHomography(ref[ok].astype(np.float64), pts[ok].astype(np.float64),
                                cv2.RANSAC if ok.sum() >= 5 else 0, 0.04 * np.linalg.norm(np.ptp(pts[ok], 0)) + 3)
    if G is None:
        return None
    return jl.norm_G(G)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('video'); ap.add_argument('out')
    ap.add_argument('--model', default=None)
    ap.add_argument('--conf', type=float, default=0.35)
    ap.add_argument('--batch', type=int, default=16)
    ap.add_argument('--provider', default=None)
    ap.add_argument('--detector', default='kpnet', choices=['kpnet', 'yolo'])
    a = ap.parse_args()
    if a.detector == 'yolo':
        import kp_yolo
        mp = a.model or kp_yolo.default_yolo_path()
        if not mp:
            sys.exit('没有 YOLO 模型：先训练（maiig model yolo-train），或换别的路线')
        det = kp_yolo.YoloDetector(mp)
    else:
        mp = a.model or kn.default_model_path()
        if not mp:
            sys.exit('没有关键点模型：先训练（maiig model train），或用 --backend cpu')
        det = kn.Detector(mp, a.provider)
    print(f'模型 {mp}，推理：{det.provider}', flush=True)
    cap = cv2.VideoCapture(a.video)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)); fps = cap.get(cv2.CAP_PROP_FPS) or 29.97
    P = np.full((n, 16, 2), np.nan); C = np.zeros((n, 16), np.float32)
    t0 = time.time()
    i, buf, idx = 0, [], []
    while True:
        ok, fr = cap.read()
        if ok:
            buf.append(fr); idx.append(i); i += 1
        if buf and (len(buf) == a.batch or not ok):
            for j, (p, c) in zip(idx, det.detect_batch(buf)):
                P[j], C[j] = p, c
            import parallel
            parallel.progress(i, n, lo=0.0, hi=0.9)
            buf, idx = [], []
            if i % 500 < a.batch:
                print(f'detect {i}/{n}  ({time.time() - t0:.0f}s)', flush=True)
        if not ok:
            break
    n = i
    P, C = P[:n], C[:n]
    t_det = time.time() - t0
    print(f'模型推理 {n} 帧 {t_det:.0f}s（{n / max(t_det, 1e-6):.1f} 帧/秒）', flush=True)

    good = C >= a.conf
    Gs = np.full((n, 3, 3), np.nan); Gb = np.full((n, 3, 3), np.nan)
    for f in range(n):
        g = fit_layer(P[f, :8], good[f, :8], jl.DOTS)
        if g is not None:
            Gs[f] = g
        g = fit_layer(P[f, 8:], good[f, 8:], jl.KEYS)
        if g is not None:
            Gb[f] = g
    both = np.isfinite(Gs[:, 0, 0]) & np.isfinite(Gb[:, 0, 0])
    W, _ = jl.estimate_parallax(Gs, Gb, both, fps) if both.any() else (np.zeros((n, 3)), None)
    print(f'判定点够 4 个的帧 {np.isfinite(Gs[:, 0, 0]).sum()}，按键够 4 个的帧 {np.isfinite(Gb[:, 0, 0]).sum()}，两层都有 {both.sum()}', flush=True)

    H = np.full((n, 3, 3), np.nan); inl = np.zeros(n, int); rms = np.full(n, np.inf)
    prev = None
    for f in range(n):
        if np.isfinite(Gs[f, 0, 0]):
            G0 = Gs[f]
        elif np.isfinite(Gb[f, 0, 0]):
            G0 = Gb[f].copy(); G0[:, 2] -= W[f]             # 按键层减去视差 -> 屏幕层
        elif prev is not None:
            G0 = prev
        else:
            continue
        nd, nk = good[f, :8].sum(), good[f, 8:].sum()
        if nd + nk < 4:
            continue
        dots = np.where(good[f, :8, None], P[f, :8], np.nan)
        keys = np.where(good[f, 8:, None], P[f, 8:], np.nan)
        G, info = jl.solve_frame(G0, W[f], dots=dots, dot_w=C[f, :8], keys=keys, key_w=C[f, 8:])
        if G is None or not np.isfinite(G).all():
            continue
        prev = G
        H[f] = to_track_H(G)
        inl[f] = int(8 * (nd + 0.7 * nk))                    # 给后面锁定挑模板帧用（>= 40 算好帧）
        rms[f] = 1.0
    ok = np.isfinite(H[:, 0, 0])
    ref = int(np.argmax(np.where(ok, C.sum(1), -1)))
    np.savez(a.out, H=H, inliers=inl, rms=rms, scale=SCALE, T=T, RT=RT, fps=fps, ref_idx=ref,
             H0=H[ref], calib=np.eye(3), rescued=np.zeros(n, bool), backend='gpu-model')
    np.savez(os.path.join(os.path.dirname(os.path.abspath(a.out)), 'kp_points.npz'), pts=P, conf=C, model=mp)
    cap = cv2.VideoCapture(a.video); cap.set(cv2.CAP_PROP_POS_FRAMES, ref)
    okr, fr = cap.read()
    if okr and ok[ref]:                                    # 参考模板（和 track.py 的一样：跟踪分辨率灰度图按参考位姿转正）
        g = cv2.resize(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)
        cv2.imwrite(a.out.replace('.npz', '_template.png'), cv2.warpPerspective(g, H[ref], (T, T)))
    print(f'done: {ok.sum()}/{n} 帧有位姿，{time.time() - t0:.0f}s', flush=True)


if __name__ == '__main__':
    main()
