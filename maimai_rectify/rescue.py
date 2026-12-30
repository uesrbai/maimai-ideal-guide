"""Second pass for frames the main tracker lost.

Works outward from the good frames on each side of a lost run, with a wider
matching region (ring + bezel + buttons), more features, no proximity limit and
slightly looser acceptance. Frames still lost afterwards are left for render.py
to hold/interpolate.
usage: python rescue.py video.mp4 track.npz template.png out.npz
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
import track as tk

video, npz, tpl_path, out = sys.argv[1:5]
d = dict(np.load(npz))
H, inl, rms = d['H'].copy(), d['inliers'].copy(), d['rms'].copy()
n = len(H)
lost = ~np.isfinite(H[:, 0, 0])
print('lost before:', lost.sum())

# wider tracker
tk.SIFT = cv2.SIFT_create(nfeatures=3000, contrastThreshold=0.015)
T, RT = tk.T, tk.RT
yy, xx = np.mgrid[0:T, 0:T]
r = np.hypot(xx - T / 2, yy - T / 2) / RT
mask = (((r > 0.9) & (r < 1.75)) * 255).astype(np.uint8)
tpl = cv2.imread(tpl_path, cv2.IMREAD_GRAYSCALE)
trk = tk.Tracker(tpl, mask)
print('template keypoints (wide):', len(trk.kp))

# load lost frames
cap = cv2.VideoCapture(video)
frames = {}
for i in range(n):
    g = tk.read_gray(cap)
    if g is None:
        break
    if lost[i]:
        frames[i] = g


def step_wide(g, Hp):
    """Like Tracker.step but without the proximity limit."""
    warped = cv2.warpPerspective(g, Hp, (T, T))
    valid = cv2.warpPerspective(np.full_like(g, 255), Hp, (T, T), flags=cv2.INTER_NEAREST)
    m = cv2.bitwise_and(mask, cv2.erode(valid, np.ones((9, 9), np.uint8)))
    kp, des = tk.SIFT.detectAndCompute(tk.prep(warped), m)
    if des is None or len(kp) < 8:
        return Hp, 0, np.inf
    pairs = tk.MATCHER.knnMatch(des, trk.des, k=2)
    src, dst = [], []
    for p in pairs:
        if len(p) == 2 and p[0].distance < 0.78 * p[1].distance:
            src.append(kp[p[0].queryIdx].pt); dst.append(trk.tpl_pts[p[0].trainIdx])
    if len(src) < 10:
        return Hp, len(src), np.inf
    src, dst = np.float32(src), np.float32(dst)
    C, m_ = cv2.findHomography(src, dst, cv2.RANSAC, 3.0, maxIters=5000, confidence=0.999)
    if C is None or m_.sum() < 10:
        return Hp, 0 if m_ is None else int(m_.sum()), np.inf
    m_ = m_.ravel().astype(bool)
    C, _ = cv2.findHomography(src[m_], dst[m_], 0)
    if C is None:
        return Hp, 0, np.inf
    e = float(np.sqrt(np.mean(np.sum((cv2.perspectiveTransform(src[m_][None], C)[0] - dst[m_]) ** 2, 1))))
    Hn = C @ Hp
    return Hn / Hn[2, 2], int(m_.sum()), e


def plausible(Hn, Hp, limit):
    pts = np.float32([[[T / 2, T / 2], [T / 2 + RT, T / 2], [T / 2, T / 2 + RT]]])
    a = cv2.perspectiveTransform(pts, np.linalg.inv(Hn))[0]
    b = cv2.perspectiveTransform(pts, np.linalg.inv(Hp))[0]
    if np.max(np.linalg.norm(a - b, axis=1)) > limit:
        return False
    # ring must stay a sensible size and shape in the source
    ra, rb = np.linalg.norm(a[1] - a[0]), np.linalg.norm(a[2] - a[0])
    return 40 < ra < 600 and 40 < rb < 600 and 0.25 < ra / rb < 4


def walk(order, H_start):
    Hp, gap = H_start.copy(), 0
    for i in order:
        if not lost[i]:
            break
        best = None
        for _ in range(2):                       # two refinement rounds
            Hn, k, e = step_wide(frames[i], Hp if best is None else best[0])
            if k >= 10 and e < 3.0 and plausible(Hn, Hp, 60 + 25 * gap):
                best = (Hn, k, e)
            else:
                break
        if best:
            H[i], inl[i], rms[i] = best
            lost[i] = False
            Hp, gap = best[0], 0
        else:
            gap += 1
            if gap > 45:                          # give up on this direction
                break


runs = []
i = 0
while i < n:
    if lost[i]:
        j = i
        while j < n and lost[j]:
            j += 1
        runs.append((i, j - 1)); i = j
    else:
        i += 1
for a, b in runs:
    if a > 0 and np.isfinite(H[a - 1, 0, 0]):
        walk(range(a, b + 1), H[a - 1])
    if b < n - 1 and np.isfinite(H[b + 1, 0, 0]):
        walk(range(b, a - 1, -1), H[b + 1])
    print(f'run {a}-{b}: still lost {lost[a:b+1].sum()}/{b-a+1}', flush=True)

d.update(H=H, inliers=inl, rms=rms, rescued=np.isfinite(H[:, 0, 0]) & ~np.isfinite(d['H'][:, 0, 0]))
np.savez(out, **d)
print('lost after:', lost.sum())
