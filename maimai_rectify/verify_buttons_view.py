"""End-to-end check on a rendered 'buttons' view video (square, ring radius = W/3.24):
measure the 8 buttons and the 8 ring dots in every output frame against
their fixed positions (templates = median of the video itself).
usage: python verify_buttons_view.py rectified.mp4"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2, numpy as np
import dotlock as dl


def hpf(g):
    return g - cv2.GaussianBlur(g, (0, 0), 6)


def match(g, tp, pts, hp_, sr, off, sc, i, dmin=0.12):
    for k, (x, y) in enumerate(pts):
        cx, cy = int(round(x)), int(round(y))
        reg = g[max(0, cy - hp_ - sr): cy + hp_ + sr + 1, max(0, cx - hp_ - sr): cx + hp_ + sr + 1]
        if reg.shape[0] < 2 * hp_ + 3 or reg.shape[1] < 2 * hp_ + 3:
            continue
        res = cv2.matchTemplate(reg, tp[k], cv2.TM_CCOEFF_NORMED)
        _, mx, _, (px, py) = cv2.minMaxLoc(res)
        r2 = res.copy(); cv2.circle(r2, (px, py), 5, -1.0, -1)
        if mx - r2.max() < dmin:
            continue
        off[i, k] = (max(0, cx - hp_ - sr) + hp_ + px - x, max(0, cy - hp_ - sr) + hp_ + py - y)
        sc[i, k] = mx


path = sys.argv[1]
cap = cv2.VideoCapture(path)
n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)); W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
R = W / 3.24
ang = np.deg2rad(22.5 + 45 * np.arange(8))
dots = np.stack([W / 2 + R * np.sin(ang), W / 2 - R * np.cos(ang)], 1)
btns = np.stack([W / 2 + 1.33 * R * np.sin(ang), W / 2 - 1.33 * R * np.cos(ang)], 1)
BH, DH = int(round(60 * R / 211.8)), int(round(14 * R / 300))
pick = set(range(n // 10, n * 9 // 10, max(1, n // 150)))
bt_s, dt_s = [[] for _ in range(8)], [[] for _ in range(8)]
for i in range(n):
    ok, f = cap.read()
    if not ok:
        break
    if i in pick:
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32); gh = hpf(g)
        for k in range(8):
            cx, cy = int(round(btns[k, 0])), int(round(btns[k, 1]))
            bt_s[k].append(gh[cy - BH:cy + BH + 1, cx - BH:cx + BH + 1])
            cx, cy = int(round(dots[k, 0])), int(round(dots[k, 1]))
            dt_s[k].append(g[cy - DH:cy + DH + 1, cx - DH:cx + DH + 1])
bt = [np.median(np.array(p), 0).astype(np.float32) for p in bt_s]
dt = [np.median(np.array(p), 0).astype(np.float32) for p in dt_s]
ob = np.full((n, 8, 2), np.nan, np.float32); sb = np.zeros((n, 8), np.float32)
od = np.full((n, 8, 2), np.nan, np.float32); sd = np.zeros((n, 8), np.float32)
live = np.zeros(n, bool)
cap = cv2.VideoCapture(path)
for i in range(n):
    ok, f = cap.read()
    if not ok:
        break
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32)
    live[i] = g.mean() > 0
    match(hpf(g), bt, btns, BH, 22, ob, sb, i)
    match(g, dt, dots, DH, 16, od, sd, i, 0.2)
dl.stats('buttons in output', ob, np.where(sb > 0.6, 0.99, 0).astype(np.float32), live)
dl.stats('dots in output   ', od, np.where(sd > 0.65, 0.99, 0).astype(np.float32), live)
