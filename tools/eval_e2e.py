"""端到端对比：maiig 输出目录里各阶段的 8 个判定点位置 vs 伪视频真值（tools/make_fake_video.py 生成）。

  python tools/eval_e2e.py OUT_DIR GT.npy

报告前端（work/track2.npz：CPU 路线的跟踪 + 校准，或 GPU 路线的模型检测）和最终锁定（work/lockJ.npz）
每帧 8 点最大误差（伪视频是 1080 宽，单位即 1080 宽像素），以及有位姿的帧比例。
"""
import os, sys
import cv2
import numpy as np

ANG = np.deg2rad(22.5 + 45 * np.arange(8))
U = np.stack([np.sin(ANG), -np.cos(ANG)], 1)


def dots_from_Hcan(Hc):
    return cv2.perspectiveTransform(U[None], np.linalg.inv(Hc))[0]


def front_Hcan(d):
    K = np.array([[float(d['RT']), 0, int(d['T']) / 2], [0, float(d['RT']), int(d['T']) / 2], [0, 0, 1]])
    D = np.diag([float(d['scale']), float(d['scale']), 1.0])
    return [np.linalg.inv(K) @ H @ D if np.isfinite(H).all() else None for H in d['H']]


def report(name, Hs, gt):
    n = min(len(Hs), len(gt))
    e = np.full(n, np.nan)
    for i in range(n):
        if Hs[i] is not None and np.isfinite(Hs[i]).all():
            e[i] = np.linalg.norm(dots_from_Hcan(Hs[i]) - gt[i], axis=1).max()
    ok = np.isfinite(e)
    if not ok.any():
        print(f'{name}: 没有位姿')
        return
    print(f'{name}: 有位姿 {ok.mean():.0%}；8 点最大误差 中位 {np.median(e[ok]):.1f} px  p90 {np.percentile(e[ok], 90):.1f} px  '
          f'<5px {(e[ok] < 5).mean():.0%}  <20px {(e[ok] < 20).mean():.0%}（1080 宽）')


def main():
    out, gt = sys.argv[1], np.load(sys.argv[2])
    w = os.path.join(out, 'work')
    if os.path.exists(os.path.join(w, 'track2.npz')):
        report('前端（track2）', front_Hcan(np.load(os.path.join(w, 'track2.npz'))), gt)
    for n in ('lockA.npz', 'lockJ.npz'):
        p = os.path.join(w, n)
        if os.path.exists(p):
            L = np.load(p)
            report(f'锁定（{n}）', [h if s == 0 else None for h, s in zip(L['Hcan'], L['status'])], gt)


if __name__ == '__main__':
    main()
