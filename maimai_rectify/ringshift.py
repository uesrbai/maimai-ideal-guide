"""Measure how far the key ring (button layer) sits off the screen centre in a
two-layer render, from radial profiles, and correct the button lock.

Each of the 8 keys' radial profile (median image, +-12 deg around the key,
r 1.0-2.3) is matched to the median profile of all keys by a radial shift
delta_k. A ring whose centre is off by d has delta(u) = d.u + const, so a
weighted least-squares fit over the 8 directions gives d (and the ring scale).
This is robust to lit keys and glare because it uses the whole profile (wall,
key face, LED tip, cabinet glow) rather than one bright blob.

usage: python ringshift.py measure render_cabinet.mp4 [polar_debug.jpg]
       python ringshift.py fix render_cabinet.mp4 button_lock.npz out.npz
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
import numpy as np
from concentric import median_image, ANG
from radialfix import profiles, RP, norm

RO = np.arange(float(os.environ.get("RS_LO", 1.12)), float(os.environ.get("RS_HI", 1.85)), 0.004)


def shifts(P):
    T = norm(np.nanmedian(P, 0)[np.searchsorted(RP, RO)])
    D = np.arange(-0.22, 0.221, 0.002)
    out, sc = [], []
    for p in P:
        best = (-9, 0)
        for d in D:
            w = np.interp(RO + d, RP, p)
            s = np.dot(norm(w), T) / len(T)
            if s > best[0]:
                best = (s, d)
        out.append(best[1]); sc.append(best[0])
    return np.array(out), np.array(sc)


def fit(delta, sc):
    t = np.radians(ANG)
    A = np.column_stack([np.sin(t), -np.cos(t), np.ones(8)])
    w = np.clip(sc, 0, 1) ** 2
    keep = w > 0.15
    for _ in range(3):
        sol, *_ = np.linalg.lstsq(A[keep] * w[keep, None], delta[keep] * w[keep], rcond=None)
        res = np.abs(A @ sol - delta)
        new = keep & (res < max(0.03, 2.5 * np.median(res[keep])))
        if new.sum() < 5 or (new == keep).all():
            break
        keep = new
    return sol, res, keep


def measure(path):
    med = median_image(path)
    P, c, R = profiles(med)
    delta, sc = shifts(P)
    sol, res, keep = fit(delta, sc)
    print(f'{path}: per-key radial shift', np.round(delta, 3).tolist(), 'corr', np.round(sc, 2).tolist())
    print(f'  key ring centre offset dx {sol[0]:+.3f} dy {sol[1]:+.3f} ring radii, scale shift {sol[2]:+.3f};'
          f' residual {np.round(res, 3).tolist()} used {keep.astype(int).tolist()}')
    return med, c, R, sol


if __name__ == '__main__':
    cmd, a = sys.argv[1], sys.argv[2:]
    med, c, R, sol = measure(a[0])
    if cmd == 'fix':
        dx, dy = sol[0], sol[1]
        L = dict(np.load(a[1]))
        T = np.array([[1, 0, -dx], [0, 1, -dy], [0, 0, 1.0]])
        L['Hcan'] = np.array([T @ H for H in L['Hcan']])
        L['ringshift'] = np.array([dx, dy])
        np.savez(a[2], **L); print('wrote', a[2])
    elif len(a) > 1:
        rs = np.arange(1.0, 2.3, 0.004); th = np.radians(np.arange(0, 360, 0.5))
        X = (c[0] + np.outer(np.sin(th), rs) * R).astype(np.float32)
        Y = (c[1] - np.outer(np.cos(th), rs) * R).astype(np.float32)
        cv2.imwrite(a[1], cv2.remap(med, X, Y, cv2.INTER_LINEAR))
