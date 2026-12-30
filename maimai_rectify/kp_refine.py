"""GPU 路线第 3 步：以模型（经校准）的位姿为起点，逐帧用 SIFT 对准参考模板细化。

模型负责“找到机台”（不会跟丢、不依赖上一帧），SIFT 负责精度；每帧互不依赖，多核并行。
细化失败的帧保留模型位姿（inliers 记成较小值，后面锁定会降低它的权重）。

  python kp_refine.py sdr.mp4 track_cal.npz track_cal_template.png track2.npz
"""
import os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
import parallel
from track import Tracker, annulus_mask, sane, SCALE


def _refine_range(start, end, video, Hs, tpl):
    trk = Tracker(tpl, annulus_mask())
    m = end - start
    H = np.full((m, 3, 3), np.nan); inl = np.zeros(m, int); rms = np.full(m, np.inf)
    refined = np.zeros(m, bool)
    for i, fr in parallel.read_range(video, start, end):
        j = i - start
        parallel.progress(j + 1, end - start, wid=start)
        Hp = Hs[i]
        if not np.isfinite(Hp).all():
            continue
        g = cv2.resize(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)
        Hn, k, e = trk.step(g, Hp)
        if k >= 12 and e < 2.5 and sane(Hn, Hp):
            Hn2, k2, e2 = trk.step(g, Hn)
            if k2 >= k * 0.8 and e2 < 2.5 and sane(Hn2, Hn):
                Hn, k, e = Hn2, k2, e2
            H[j], inl[j], rms[j], refined[j] = Hn, k, e, True
        else:
            H[j], inl[j], rms[j] = Hp, min(k, 20), 3.0          # 细化失败：保留模型位姿，权重低
    return H, inl, rms, refined


def main():
    video, cal, tpl_path, out = sys.argv[1:5]
    d = dict(np.load(cal, allow_pickle=True))
    tpl = cv2.imread(tpl_path, cv2.IMREAD_GRAYSCALE)
    n = len(d['H'])
    t0 = time.time()
    res = parallel.map_ranges(_refine_range, n, (video, d['H'], tpl))
    H = np.full((n, 3, 3), np.nan); inl = np.zeros(n, int); rms = np.full(n, np.inf); refined = np.zeros(n, bool)
    for s, e, (h, k, r, f) in res:
        H[s:e], inl[s:e], rms[s:e], refined[s:e] = h, k, r, f
    has = np.isfinite(H[:, 0, 0])
    print(f'SIFT 细化：{refined.sum()}/{has.sum()} 帧成功（其余保留模型位姿），{time.time() - t0:.0f}s（{len(res)} 进程）', flush=True)
    d.update(H=H, inliers=inl, rms=rms, rescued=has & ~refined)
    np.savez(out, **d)


if __name__ == '__main__':
    main()
