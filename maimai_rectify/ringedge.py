"""Inner edge of the key ring (dark bezel -> bright key face), measured in polar
coordinates on the median of a cabinet render. Uniform bezel width means this
edge is a circle centred on the screen; an affine fix maps it onto one.

usage: python ringedge.py measure render.mp4 [debug.jpg]
       python ringedge.py fix render.mp4 button_lock.npz out.npz [debug.jpg]
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
import render3 as r3
from concentric import median_image, ANG

RS = np.arange(1.13, 1.80, 0.004)


def edge_points(med, view='cabinet'):
    x0, x1, y0, y1 = r3.VIEWS[view]
    H, W = med.shape[:2]
    R = W / (x1 - x0); c = np.array([-x0 * R, -y0 * R])
    g = cv2.GaussianBlur(cv2.cvtColor(med, cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 1.5)
    out = []
    for a in ANG:
        for d in np.arange(-10, 10.1, 2.5):
            t = np.radians(a + d)
            xs = (c[0] + RS * R * np.sin(t)).astype(np.float32)
            ys = (c[1] - RS * R * np.cos(t)).astype(np.float32)
            prof = cv2.remap(g, xs[None], ys[None], cv2.INTER_LINEAR)[0]
            prof = np.convolve(prof, np.ones(5) / 5, 'same')
            gr = np.gradient(prof)
            sel = (RS > 1.16) & (RS < 1.62)
            k = np.where(sel)[0][np.argmax(gr[sel])]
            if gr[k] < 2.0:
                continue
            out.append((a, a + d, RS[k], gr[k]))
    return np.array(out), c, R


def summarize(E):
    per = [np.median(E[E[:, 0] == a, 2]) if np.any(E[:, 0] == a) else np.nan for a in ANG]
    return np.array(per)


def affine_from(E):
    t = np.radians(E[:, 1]); r = E[:, 2]
    p = np.column_stack([r * np.sin(t), -r * np.cos(t)])
    # robust: iterate, drop outliers in radius per button
    keep = np.ones(len(E), bool)
    for a in ANG:
        m = E[:, 0] == a
        if m.sum() >= 3:
            med = np.median(r[m]); keep[m] &= np.abs(r[m] - med) < 0.04
    rho = np.mean(r[keep])
    for _ in range(3):
        A = np.column_stack([p[keep], np.ones(keep.sum())])
        # target: same angle as measured direction, on circle radius rho (after fit centre)
        M, *_ = np.linalg.lstsq(A, p[keep] / r[keep, None] * rho, rcond=None)
        q = np.column_stack([p, np.ones(len(p))]) @ M
        rr = np.hypot(*q.T)
        res = np.abs(rr - rho)
        keep &= res < max(0.02, 3 * np.median(res[keep]))
    T = np.eye(3); T[:2, :] = M.T
    return T, rho


def draw(med, E, c, R, path):
    dbg = med.copy()
    for a, t, r, _ in E:
        t = np.radians(t)
        cv2.circle(dbg, (int(c[0] + r * R * np.sin(t)), int(c[1] - r * R * np.cos(t))), 3, (0, 0, 255), -1)
    cv2.circle(dbg, (int(c[0]), int(c[1])), int(1.125 * R), (0, 255, 0), 1)
    cv2.imwrite(path, dbg)


if __name__ == '__main__':
    cmd, a = sys.argv[1], sys.argv[2:]
    med = median_image(a[0])
    E, c, R = edge_points(med)
    per = summarize(E)
    print(a[0], 'inner key edge radius per button (from top, clockwise):', ' '.join(f'{v:.3f}' for v in per),
          f'| spread {np.nanmax(per)-np.nanmin(per):.3f}, L(5,6) {np.nanmean(per[[5,6]]):.3f} R(1,2) {np.nanmean(per[[1,2]]):.3f}')
    if cmd == 'measure':
        if len(a) > 1: draw(med, E, c, R, a[1])
    else:
        T, rho = affine_from(E)
        print('affine', np.round(T[:2], 4).tolist(), 'rho', round(rho, 3))
        L = dict(np.load(a[1]))
        L['Hcan'] = np.array([T @ H for H in L['Hcan']])
        L['ringedge_affine'] = T
        np.savez(a[2], **L); print('wrote', a[2])
        if len(a) > 3: draw(med, E, c, R, a[3])
