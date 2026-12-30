"""Make the key ring concentric with the screen in a two-layer render.

The button-layer lock removes movement over time but keeps any constant offset
its templates were built with (parallax of an oblique shot). This measures the
8 buttons absolutely, without templates: in the median image of a cabinet-view
render, each button is the largest bright blob in its sector of the key ring;
their centroids are fitted with a circle, and the circle's offset from the
screen centre (and its radius) is written as a correction for the button lock.

usage: python concentric.py measure render_cabinet.mp4 [debug.jpg]
       python concentric.py apply button_lock.npz dx dy scale out.npz
         (dx, dy in ring radii: subtracted from the button layer; scale: divide radii)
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

ANG = 22.5 + 45 * np.arange(8)


def median_image(path, k=150):
    cap = cv2.VideoCapture(path); n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    pick = set(range(n // 8, n * 7 // 8, max(1, n // k))); st = []
    for i in range(n):
        ok, f = cap.read()
        if not ok:
            break
        if i in pick:
            st.append(f)
    return np.median(np.array(st), 0).astype(np.uint8)


def button_centroids(med, view='cabinet'):
    x0, x1, y0, y1 = r3.VIEWS[view]
    H, W = med.shape[:2]
    R = W / (x1 - x0); c = np.array([-x0 * R, -y0 * R])
    g = cv2.GaussianBlur(cv2.cvtColor(med, cv2.COLOR_BGR2GRAY), (0, 0), 2)
    yy, xx = np.mgrid[0:H, 0:W]
    r = np.hypot(xx - c[0], yy - c[1]) / R
    th = np.degrees(np.arctan2(xx - c[0], -(yy - c[1]))) % 360
    pts = []
    for a in ANG:
        dth = np.abs(((th - a + 180) % 360) - 180)
        sec = (dth < 17) & (r > 1.16) & (r < 1.72)
        v = g[sec]
        if v.size < 50:
            pts.append((np.nan, np.nan)); continue
        thr, _ = cv2.threshold(v.reshape(-1, 1).astype(np.uint8), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        m = (sec & (g > thr)).astype(np.uint8)
        nlab, lab, stats, cen = cv2.connectedComponentsWithStats(m)
        if nlab < 2:
            pts.append((np.nan, np.nan)); continue
        j = 1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])
        pts.append(tuple(cen[j]))
    return np.array(pts), c, R


def fit_circle(p):
    p = p[np.isfinite(p[:, 0])]
    A = np.column_stack([2 * p[:, 0], 2 * p[:, 1], np.ones(len(p))])
    sol, *_ = np.linalg.lstsq(A, (p ** 2).sum(1), rcond=None)
    cx, cy = sol[0], sol[1]
    return cx, cy, np.sqrt(sol[2] + cx ** 2 + cy ** 2)


def cmd_measure(a):
    med = median_image(a[0])
    pts, c, R = button_centroids(med)
    cx, cy, rad = fit_circle(pts)
    dx, dy = (cx - c[0]) / R, (cy - c[1]) / R
    radii = np.hypot(pts[:, 0] - c[0], pts[:, 1] - c[1]) / R
    print(f'{a[0]}: key ring centre offset from screen centre dx {dx:+.3f} dy {dy:+.3f} ring radii '
          f'({dx*R:+.1f}, {dy*R:+.1f} px); key ring radius {rad/R:.3f}')
    print('  button centroid radius per position (from top, clockwise):', ' '.join(f'{v:.3f}' for v in radii))
    if len(a) > 1:
        dbg = med.copy()
        for p in pts:
            if np.isfinite(p[0]):
                cv2.circle(dbg, (int(p[0]), int(p[1])), 6, (0, 0, 255), -1)
        cv2.circle(dbg, (int(cx), int(cy)), int(rad), (0, 0, 255), 2)
        cv2.drawMarker(dbg, (int(cx), int(cy)), (0, 0, 255), cv2.MARKER_CROSS, 20, 2)
        cv2.drawMarker(dbg, (int(c[0]), int(c[1])), (0, 255, 0), cv2.MARKER_CROSS, 20, 2)
        cv2.circle(dbg, (int(c[0]), int(c[1])), int(1.125 * R), (0, 255, 0), 1)
        cv2.imwrite(a[1], dbg)
    return dx, dy, rad / R


def cmd_apply(a):
    lock, dx, dy, sc, out = a[0], float(a[1]), float(a[2]), float(a[3]), a[4]
    L = dict(np.load(lock))
    T = np.array([[1 / sc, 0, -dx / sc], [0, 1 / sc, -dy / sc], [0, 0, 1.0]])   # canonical: p -> (p - d) / s
    L['Hcan'] = np.array([T @ H for H in L['Hcan']])
    L['concentric_fix'] = np.array([dx, dy, sc])
    np.savez(out, **L)
    print('wrote', out)


def affine_fix(pts, c, R):
    """Affine map (canonical) sending the 8 measured button centroids onto a
    centred circle at their angles 22.5+45k: removes offset and ellipticity."""
    p = (pts - c) / R
    ok = np.isfinite(p[:, 0])
    rho = np.mean(np.hypot(*(p[ok] - p[ok].mean(0)).T))
    a = np.radians(ANG)
    q = rho * np.column_stack([np.sin(a), -np.cos(a)])
    A = np.column_stack([p[ok], np.ones(ok.sum())])
    M, *_ = np.linalg.lstsq(A, q[ok], rcond=None)        # 3x2
    T = np.eye(3); T[:2, :] = M.T
    res = np.hypot(*(A @ M - q[ok]).T)
    return T, rho, res


def cmd_affine(a):
    """affine render_cabinet.mp4 button_lock.npz out.npz [debug.jpg]"""
    med = median_image(a[0])
    pts, c, R = button_centroids(med)
    T, rho, res = affine_fix(pts, c, R)
    print('affine fix:', np.round(T[:2], 4).tolist(), 'ring radius', round(rho, 3),
          'residual after fix (ring radii) max', round(res.max(), 3))
    L = dict(np.load(a[1]))
    L['Hcan'] = np.array([T @ H for H in L['Hcan']])
    L['concentric_affine'] = T
    np.savez(a[2], **L)
    print('wrote', a[2])


if __name__ == '__main__':
    {'measure': cmd_measure, 'apply': cmd_apply, 'affine': cmd_affine}[sys.argv[1]](sys.argv[2:])
