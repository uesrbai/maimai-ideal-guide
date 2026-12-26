"""Frame-to-frame shake and warp of the screen in a rectified video.

For each frame, phase-correlate four patches on the judgement ring (top,
right, bottom, left) against the previous frame. Mean motion = shake; spread
between the four = local warp (the picture bending / breathing).
usage: python shake_report.py rectified.mp4 ring_radius_px out.csv
"""
import sys
import cv2
import numpy as np

path, R, out = sys.argv[1], float(sys.argv[2]), sys.argv[3]
cap = cv2.VideoCapture(path)
S = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
c = S / 2
P = int(R * 0.36) // 2 * 2
centers = [(c, c - R), (c + R, c), (c, c + R), (c - R, c)]
win = cv2.createHanningWindow((P, P), cv2.CV_32F)
prev = None
rows = []
i = 0
while True:
    ok, f = cap.read()
    if not ok:
        break
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32)
    patches = []
    for (x, y) in centers:
        x0, y0 = int(x - P / 2), int(y - P / 2)
        patches.append(g[y0:y0 + P, x0:x0 + P])
    if prev is not None:
        sh, rs = [], []
        for a, b in zip(prev, patches):
            (dx, dy), r = cv2.phaseCorrelate(a, b, win)
            sh.append((dx, dy)); rs.append(r)
        sh, rs = np.array(sh), np.array(rs)
        okp = rs > 0.15
        if okp.sum() >= 2:
            m = sh[okp].mean(0)
            spread = np.linalg.norm(sh[okp] - m, axis=1).max()
            rows.append((i, m[0], m[1], np.linalg.norm(m), spread, okp.sum(), g.mean()))
        else:
            rows.append((i, np.nan, np.nan, np.nan, np.nan, okp.sum(), g.mean()))
    prev = patches
    i += 1
a = np.array(rows)
np.savetxt(out, a, delimiter=',', fmt='%.3f', header='frame,dx,dy,shake,warp,patches,mean', comments='')
v = a[np.isfinite(a[:, 3]) & (a[:, 6] > 12)]
print(f'{path}: frames {len(a)} measured {len(v)}')
for name, col in [('shake', 3), ('warp', 4)]:
    x = v[:, col]
    print(f'  {name}: p50 {np.percentile(x,50):.2f} p90 {np.percentile(x,90):.2f} p99 {np.percentile(x,99):.2f} '
          f'max {x.max():.2f} | frames >1px {np.sum(x>1)} >3px {np.sum(x>3)}  (px of {S})')
# where are the bursts (1-second windows with most shake)
fps = 29.97
sec = (v[:, 0] // fps).astype(int)
tot = np.bincount(sec, weights=v[:, 3])
top = np.argsort(-tot)[:6]
print('  shakiest seconds:', [(int(t), round(float(tot[t]), 1)) for t in sorted(top)])
