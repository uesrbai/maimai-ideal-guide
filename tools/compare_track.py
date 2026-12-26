"""track npz 与真值（make_fake_video.py 的 gt.npy）比较：每帧 8 个判定点的最大偏差（源像素）。

usage: python tools/compare_track.py gt.npy track.npz [track_cal.npz ...]
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'maimai_rectify'))
import cv2
import numpy as np
import calibrate as cb
import autoinit as ai

gt = np.load(sys.argv[1])
for f in sys.argv[2:]:
    d = dict(np.load(f))
    Hc, _, _ = cb.track_hcan(d)
    E = [np.abs(cv2.perspectiveTransform(ai.STAR[None], np.linalg.inv(Hc[i]))[0] - gt[i]).max()
         for i in range(min(len(gt), len(Hc))) if np.isfinite(Hc[i, 0, 0])]
    E = np.array(E)
    print(f'{f}: 参考帧 {int(d["ref_idx"])}，跟踪 {len(E)}/{len(gt)} 帧，'
          f'8 点最大偏差 中位 {np.median(E):.1f}px  p90 {np.percentile(E, 90):.1f}px')
