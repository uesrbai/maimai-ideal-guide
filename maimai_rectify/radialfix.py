"""Even out the key ring of an oblique shot (left keys big / right keys small).

An oblique camera sees the keys and the sloped bezel around the screen as 3D
objects: on one side their inner walls show and the keys look wider and farther
from the screen; on the other side they are partly hidden and look narrow. No
plane homography removes that. This measures it and applies a cosmetic radial
warp to the button layer only (screen untouched, outer cabinet untouched):

  for each key, the radial brightness profile (r 1.00-2.30 ring radii, +-12 deg
  around the key) is registered to the median profile of all 8 keys with a
  radial map that pins r=1.125 and r=2.0 and moves r=1.45 by beta; beta(theta)
  is then smoothed as a first harmonic in theta (an oblique view is a 1st-
  harmonic effect) and written out.  render3 applies it when RADIAL_FIX=file.npz.

usage: python radialfix.py measure render_cabinet.mp4 out.npz [debug.jpg]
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

RP = np.arange(1.00, 2.30, 0.004)          # profile sampling radii
RO = np.arange(1.16, 1.95, 0.004)          # radii compared after mapping
R0, RM, R_HI = 1.125, 1.45, 2.0


def sample_r(r, alpha, beta):
    """output radius -> radius to sample in the button layer (arrays ok).
    Piecewise linear through (R0,R0), (RM,RM+beta), (R_HI,R_HI): the screen
    edge and the outer cabinet stay put, the middle of the key ring moves by
    beta; monotone for |beta| < 0.32, so nothing from inside the screen leaks
    out. (alpha is unused, kept for the file format.)"""
    s = np.where(r <= RM, R0 + (r - R0) * (RM + beta - R0) / (RM - R0),
                 RM + beta + (r - RM) * (R_HI - RM - beta) / (R_HI - RM))
    return np.where((r < R0) | (r > R_HI), r, s)


def pinned_alpha(beta):
    return 1.0


def profiles(med, view='cabinet'):
    x0, x1, y0, y1 = r3.VIEWS[view]
    H, W = med.shape[:2]
    R = W / (x1 - x0); c = np.array([-x0 * R, -y0 * R])
    g = cv2.GaussianBlur(cv2.cvtColor(med, cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 1.2)
    P = []
    for a in ANG:
        acc = []
        for d in np.arange(-12, 12.1, 1.5):
            t = np.radians(a + d)
            xs = (c[0] + RP * R * np.sin(t)).astype(np.float32)
            ys = (c[1] - RP * R * np.cos(t)).astype(np.float32)
            acc.append(cv2.remap(g, xs[None], ys[None], cv2.INTER_LINEAR, borderValue=np.nan)[0])
        P.append(np.nanmedian(np.array(acc), 0))
    return np.array(P), c, R


def norm(v):
    v = v - np.nanmean(v)
    return v / (np.nanstd(v) + 1e-6)


def register(P):
    AL = np.arange(0.78, 1.30, 0.01); BE = np.arange(-0.26, 0.261, 0.005)
    T = norm(np.nanmedian(P, 0)[np.searchsorted(RP, RO)])
    for it in range(int(os.environ.get("RADFIX_ITERS", "1"))):
        prm, warped, score = [], [], []
        for p in P:
            best = (-9, 1, 0, None)
            for be in BE:
                al = pinned_alpha(be)
                if True:
                    w = np.interp(sample_r(RO, al, be), RP, p)
                    sc = np.dot(norm(w), T) / len(T)
                    if sc > best[0]:
                        best = (sc, al, be, w)
            prm.append(best[1:3]); score.append(best[0]); warped.append(norm(best[3]))
        prm = np.array(prm); score = np.array(score)
        good = score > 0.5
        T = norm(np.mean(np.array(warped)[good], 0))
        # gauge: keep the average key where it is
        print(f'  iter {it}: corr {np.round(score, 2).tolist()}')
    return prm, score


def harmonic(vals, w):
    t = np.radians(ANG)
    A = np.column_stack([np.ones(8), np.sin(t), -np.cos(t)])   # x = sin, y = -cos (y down)
    sol, *_ = np.linalg.lstsq(A * w[:, None], vals * w, rcond=None)
    return sol


def field(fix, view, W, Hh):
    """remap maps (output px -> button-layer px) for a static radial fix."""
    x0, x1, y0, y1 = r3.VIEWS[view]
    R = W / (x1 - x0)
    yy, xx = np.mgrid[0:Hh, 0:W].astype(np.float32)
    X = xx / R + x0; Y = yy / R + y0
    r = np.hypot(X, Y); ux, uy = X / np.maximum(r, 1e-6), Y / np.maximum(r, 1e-6)
    ca, cb = fix['alpha'], fix['beta']
    al = ca[0] + ca[1] * ux + ca[2] * uy
    be = cb[0] + cb[1] * ux + cb[2] * uy
    s = sample_r(r, al, be)
    return ((ux * s - x0) * R).astype(np.float32), ((uy * s - y0) * R).astype(np.float32)


def cmd_measure(a):
    med = median_image(a[0])
    P, c, R = profiles(med)
    prm, score = register(P)
    w = np.clip(score, 0, 1) ** 2
    cb = harmonic(prm[:, 1], w)
    cb[0] = 0.0                      # gauge: the average key stays where it is
    ca = np.array([1.0, 0.0, 0.0])
    print('per key alpha', np.round(prm[:, 0], 3).tolist())
    print('per key beta ', np.round(prm[:, 1], 3).tolist())
    print('alpha = %.3f %+.3f*x %+.3f*y   beta = %.3f %+.3f*x %+.3f*y' % (*ca, *cb))
    np.savez(a[1], alpha=ca, beta=cb, per_key=prm, corr=score)
    print('wrote', a[1])
    if len(a) > 2:
        mx, my = field({'alpha': ca, 'beta': cb}, 'cabinet', med.shape[1], med.shape[0])
        fixed = cv2.remap(med, mx, my, cv2.INTER_LINEAR)
        for im in (med, fixed):
            for rr in (1.125, 1.3, 1.5, 1.7, 1.85):
                cv2.circle(im, (int(c[0]), int(c[1])), int(rr * R), (0, 255, 255), 1)
        cv2.imwrite(a[2], np.hstack([med, fixed]))


if __name__ == '__main__':
    {'measure': cmd_measure}[sys.argv[1]](sys.argv[2:])
