"""Measure how still the screen is in the rectified video.

For every Nth frame, SIFT-match the ring annulus of the rectified frame against
the rectified reference frame and report the median displacement of matched
points (output px). A perfectly pinned screen gives ~0.
usage: python evaluate.py rectified.mp4 ref_idx step out_png
"""
import sys
import cv2
import numpy as np

path, ref, step, out_png = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
cap = cv2.VideoCapture(path)
frames = {}
i = 0
while True:
    ok, f = cap.read()
    if not ok:
        break
    if i % step == 0 or i == ref:
        frames[i] = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
    i += 1
S = frames[ref].shape[0]
yy, xx = np.mgrid[0:S, 0:S]
r = np.hypot(xx - S / 2, yy - S / 2) / (S * 0.345)
mask = (((r > 0.9) & (r < 1.15)) * 255).astype(np.uint8)
sift = cv2.SIFT_create(contrastThreshold=0.02)
cl = cv2.createCLAHE(2.0, (8, 8))
kr, dr = sift.detectAndCompute(cl.apply(frames[ref]), mask)
bf = cv2.BFMatcher()
res = []
for k in sorted(frames):
    g = frames[k]
    if g.mean() < 8:          # black "not locked" frame
        continue
    kp, ds = sift.detectAndCompute(cl.apply(g), mask)
    if ds is None:
        continue
    m = [a for a, b in (p for p in bf.knnMatch(ds, dr, k=2) if len(p) == 2)
         if a.distance < 0.75 * b.distance]
    if len(m) < 10:
        continue
    d = np.array([np.subtract(kp[a.queryIdx].pt, kr[a.trainIdx].pt) for a in m])
    d = d[np.linalg.norm(d, axis=1) < 25]           # drop wrong matches
    if len(d) < 8:
        continue
    res.append((k, np.median(np.linalg.norm(d, axis=1))))
res = np.array(res)
print(f'frames evaluated: {len(res)}')
print(f'ring offset vs reference (px of {S}): median {np.median(res[:,1]):.2f} '
      f'p90 {np.percentile(res[:,1],90):.2f} p99 {np.percentile(res[:,1],99):.2f} max {res[:,1].max():.2f}')
worst = res[np.argsort(-res[:, 1])[:8]]
print('worst frames:', [(int(a), round(b, 1)) for a, b in worst])
np.savetxt(out_png.replace('.png', '.csv'), res, delimiter=',', fmt=['%d', '%.3f'],
           header='frame,offset_px', comments='')
