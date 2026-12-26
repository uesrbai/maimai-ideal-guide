"""End-to-end check on a rendered 'screen' view video (720 wide, ring radius 300):
measure the 8 dots in every output frame against fixed positions.
usage: python verify_output.py rectified.mp4"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2, numpy as np
import dotlock as dl
cap = cv2.VideoCapture(sys.argv[1])
frames = []
while True:
    ok, f = cap.read()
    if not ok: break
    frames.append(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY))
g0 = np.array(frames[len(frames)//10: len(frames)*9//10: max(1, len(frames)//150)]).astype(np.float32)
tpls = []
for k in range(8):
    cx, cy = int(round(dl.EXP[k, 0])), int(round(dl.EXP[k, 1]))
    tpls.append(np.median(g0[:, cy-dl.HP:cy+dl.HP+1, cx-dl.HP:cx+dl.HP+1], 0).astype(np.float32))
off = np.full((len(frames), 8, 2), np.nan); sc = np.zeros((len(frames), 8))
for i, g in enumerate(frames):
    p, s = dl.find_dots(g.astype(np.float32), tpls)
    off[i], sc[i] = p - dl.EXP, s
live = np.array([f.mean() > 0 for f in frames])
dl.stats('output video', off.astype(np.float32), sc.astype(np.float32), live)
