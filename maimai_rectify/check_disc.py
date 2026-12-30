"""Check a screen_only video: for every frame, how much of the display disc is
black (missing). Reports frames with gaps and the shakiest-free summary.
usage: python check_disc.py rectified.mp4 [sheet.jpg]"""
import sys
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np

cap = cv2.VideoCapture(sys.argv[1])
W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
R = W / 2.28 * 1.125 - 2                      # display radius in px, minus the anti-aliased rim
yy, xx = np.mgrid[0:W, 0:W]
disc = np.hypot(xx - W / 2, yy - W / 2) < R
gaps, blank, i = [], 0, 0
sheet = []
while True:
    ok, f = cap.read()
    if not ok:
        break
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
    if g[disc].mean() < 3:
        blank += 1                              # whole frame black: not locked
    else:
        # black pixels inside the disc that touch the rim = a missing wedge
        dark = (g < 4) & disc
        frac = dark.sum() / disc.sum()
        if frac > 0.002:
            gaps.append((i, round(float(frac) * 100, 2)))
    if i % 600 == 300:
        sheet.append(cv2.resize(f, (240, 240)))
    i += 1
print(f'{sys.argv[1]}: frames {i}, fully black (not locked) {blank}, frames with a gap in the screen >0.2%: {len(gaps)}')
if gaps:
    print('  worst:', sorted(gaps, key=lambda x: -x[1])[:8])
if len(sys.argv) > 2:
    rows = [np.hstack(sheet[k:k + 5]) for k in range(0, len(sheet) - 4, 5)]
    cv2.imwrite(sys.argv[2], np.vstack(rows))
