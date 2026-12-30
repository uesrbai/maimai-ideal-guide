"""Preview the framing of every view on one frame (no plate, unseen = dark)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2, numpy as np
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import render3 as r3
video, npz, idx, out = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
d = np.load(npz)
Hcan, status, far = r3.anchor_tracks(d)
cap = cv2.VideoCapture(video)
cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
ok, fr = cap.read()
tiles = []
for v in ['screen', 'buttons', 'cabinet', 'portrait']:
    A, W, Hh = r3.view_matrix(r3.VIEWS[v], 360)
    Hv = A @ Hcan[idx]
    im = cv2.warpPerspective(fr, Hv, (W, Hh)).astype(np.float32)
    m, _ = r3.seen_mask(Hv, fr.shape[:2], W, Hh)
    im = (im * (0.25 + 0.75 * m[..., None])).astype(np.uint8)
    cv2.putText(im, v, (8, 24), 0, 0.7, (0, 255, 255), 2)
    tiles.append(cv2.resize(im, (int(W * 640 / Hh), 640)))
cv2.imwrite(out, np.hstack(tiles))
