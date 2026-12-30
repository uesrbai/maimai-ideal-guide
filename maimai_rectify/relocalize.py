"""Recover frames the tracker lost when the screen shows something other than
gameplay (song select, loading, results): match the static cabinet around the
screen (bezel, 8 buttons, screws, shell) instead of the judgement ring.

The template is the median of many well-locked frames in a wide front-on view,
masked to the ring between BEZEL_IN and BEZEL_OUT ring radii, so whatever the
screen shows never enters the match. Lost runs are walked frame by frame
outward from the good frames on each side.

usage: python relocalize.py sdr.mp4 lock.npz out.npz
  lock.npz: any lock with Hcan (source px -> canonical), status, far
writes out.npz: same keys, recovered frames get status 0, far 0, cab_inliers.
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
import dotlock as dl

EXT = 2.3
VW = 920
VR = VW / (2 * EXT)                  # px per ring radius in the cabinet view
BEZEL_IN, BEZEL_OUT = 1.18, 2.25
MIN_INL, MAX_RMS = int(os.environ.get('RELOC_MIN_INL', 30)), float(os.environ.get('RELOC_MAX_RMS', 2.5))
MAX_FAIL = int(os.environ.get('RELOC_MAX_FAIL', 30))   # consecutive failures before a walk gives up
VALIDATE = 90                        # frames checked inward from a run boundary
MIN_RUN = 10

A = np.array([[VR, 0, VW / 2], [0, VR, VW / 2], [0, 0, 1.0]])
yy, xx = np.mgrid[0:VW, 0:VW]
rr = np.hypot(xx - VW / 2, yy - VW / 2) / VR
MASK = (((rr > BEZEL_IN) & (rr < BEZEL_OUT)) * 255).astype(np.uint8)
CLAHE = cv2.createCLAHE(2.0, (8, 8))
SIFT = cv2.SIFT_create(nfeatures=4000, contrastThreshold=0.015)
BF = cv2.BFMatcher(cv2.NORM_L2)


def view(g, Hc):
    return cv2.warpPerspective(g, A @ Hc, (VW, VW), flags=cv2.INTER_LINEAR)


def valid_mask(shape, Hc):
    v = cv2.warpPerspective(np.full(shape, 255, np.uint8), A @ Hc, (VW, VW), flags=cv2.INTER_NEAREST)
    return cv2.bitwise_and(MASK, cv2.erode(v, np.ones((9, 9), np.uint8)))


def step(g, Hc, kt, dt):
    """One correction of Hc against the cabinet template. Returns (Hc', inliers, rms)."""
    w = view(g, Hc)
    kp, des = SIFT.detectAndCompute(CLAHE.apply(w), valid_mask(g.shape, Hc))
    if des is None or len(kp) < 20:
        return None, 0, np.inf
    src, dst = [], []
    for p in BF.knnMatch(des, dt, k=2):
        if len(p) == 2 and p[0].distance < 0.8 * p[1].distance:
            src.append(kp[p[0].queryIdx].pt); dst.append(kt[p[0].trainIdx].pt)
    if len(src) < MIN_INL:
        return None, len(src), np.inf
    src, dst = np.float32(src), np.float32(dst)
    C, m = cv2.findHomography(src, dst, cv2.RANSAC, 3.0, maxIters=5000, confidence=0.999)
    if C is None or m.sum() < MIN_INL:
        return None, 0 if m is None else int(m.sum()), np.inf
    m = m.ravel().astype(bool)
    C, _ = cv2.findHomography(src[m], dst[m], 0)
    if C is None:
        return None, 0, np.inf
    e = float(np.sqrt(np.mean(np.sum((cv2.perspectiveTransform(src[m][None], C)[0] - dst[m]) ** 2, 1))))
    Hn = np.linalg.inv(A) @ C @ A @ Hc
    return Hn / Hn[2, 2], int(m.sum()), e


def plausible(Hn, Hp, limit):
    a = cv2.perspectiveTransform(r3.ANCH[None], np.linalg.inv(Hn))[0]
    b = cv2.perspectiveTransform(r3.ANCH[None], np.linalg.inv(Hp))[0]
    if np.max(np.linalg.norm(a - b, axis=1)) > limit:
        return False
    s1, s2 = np.linalg.norm(a[1] - a[0]), np.linalg.norm(a[3] - a[0])
    return 50 < s1 < 3000 and 50 < s2 < 3000 and 0.3 < s1 / s2 < 3


def main():
    video, lock, out = sys.argv[1:4]
    L = dict(np.load(lock))
    H = np.array(L['Hcan']).copy()
    status, far = L['status'].copy(), L['far'].copy()
    n = len(H)
    good = (far == 0) & (status == 0)
    lost = ~good
    # template: median of well-locked frames
    gi = np.where(good)[0]
    pick = set(gi[::max(1, len(gi) // 80)])
    cap = cv2.VideoCapture(video)
    stack, frames = [], {}
    for i in range(n):
        ok, fr = cap.read()
        if not ok:
            break
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        if i in pick:
            stack.append(view(g, H[i]))
        if lost[i]:
            frames[i] = g
    tpl = np.median(np.array(stack), 0).astype(np.uint8)
    cv2.imwrite(out.replace('.npz', '_cabinet.png'), tpl)
    kt, dt = SIFT.detectAndCompute(CLAHE.apply(tpl), MASK)
    print(f'cabinet template from {len(stack)} frames, {len(kt)} keypoints; lost frames {lost.sum()}', flush=True)

    cab_inl = np.zeros(n, int)
    # runs of lost frames
    def find_runs():
        out, i = [], 0
        while i < n:
            if lost[i]:
                j = i
                while j < n and lost[j]:
                    j += 1
                if j - i >= MIN_RUN:             # short gaps are left to interpolation + dot lock
                    out.append((i, j - 1))
                i = j
            else:
                i += 1
        return out

    runs = find_runs()
    print(f'runs to recover (>= {MIN_RUN} frames): {runs}', flush=True)
    need = set()
    for a, b in runs:
        need.update(range(max(0, a - VALIDATE), min(n, b + 1 + VALIDATE)))
    cap = cv2.VideoCapture(video)
    for i in range(n):
        ok, fr = cap.read()
        if not ok:
            break
        if i in need and i not in frames:
            frames[i] = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)

    validated = set()
    n_edge = [0]
    n_chain = [0]

    Ae, _, _ = r3.view_matrix((-dl.EV, dl.EV, -dl.EV, dl.EV), dl.ES)

    def edge_walk(g, Hp):
        """Up to four rounds of display-edge correction from the neighbour's pose. Walking
        frame by frame, so each correction may be larger than dotlock allows for menus."""
        fr = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
        Hc = Hp.copy()
        for rnd in range(4):
            C, frac = dl.find_edge(fr, Ae @ Hc)
            if C is None or frac < 0.4:
                return None
            sv = np.linalg.svd(C[:2, :2], compute_uv=False)
            if sv[0] / sv[1] > 1.25:
                return None
            Hn = np.linalg.inv(Ae) @ C @ Ae @ Hc
            Hn /= Hn[2, 2]
            moved = np.abs(cv2.perspectiveTransform(r3.ANCH[None], Hn @ np.linalg.inv(Hc))[0] - r3.ANCH).max()
            Hc = Hn
            if moved < 0.004:                    # converged (ring radii)
                break
        total = np.abs(cv2.perspectiveTransform(r3.ANCH[None], Hc @ np.linalg.inv(Hp))[0] - r3.ANCH).max()
        if total > 0.45:                         # more than this between neighbouring frames is not believable
            return None
        C, frac = dl.find_edge(fr, Ae @ Hc)      # final check: the edge must now sit on the circle
        if C is None or frac < 0.45:
            return None
        resid = np.abs(cv2.perspectiveTransform(r3.ANCH[None], C)[0] - cv2.perspectiveTransform(r3.ANCH[None], np.eye(3))[0])
        return Hc

    CHAIN_MASK = (((rr > 0.0) & (rr < BEZEL_OUT)) * 255).astype(np.uint8)

    def chain_step(g, Hp, ref):
        """Match frame g (warped with the neighbour pose Hp) against the last placed frame
        of this walk (same lighting and screen content), not against the template."""
        kr, dr = ref
        w = view(g, Hp)
        v = cv2.warpPerspective(np.full(g.shape, 255, np.uint8), A @ Hp, (VW, VW), flags=cv2.INTER_NEAREST)
        kp, des = SIFT.detectAndCompute(CLAHE.apply(w), cv2.bitwise_and(CHAIN_MASK, cv2.erode(v, np.ones((9, 9), np.uint8))))
        if des is None or dr is None or len(kp) < 20:
            return None
        src, dst = [], []
        for p in BF.knnMatch(des, dr, k=2):
            if len(p) == 2 and p[0].distance < 0.75 * p[1].distance:
                src.append(kp[p[0].queryIdx].pt); dst.append(kr[p[0].trainIdx].pt)
        if len(src) < 40:
            return None
        src, dst = np.float32(src), np.float32(dst)
        C, m = cv2.findHomography(src, dst, cv2.RANSAC, 2.5, maxIters=5000, confidence=0.999)
        if C is None or m.sum() < 40:
            return None
        m = m.ravel().astype(bool)
        C, _ = cv2.findHomography(src[m], dst[m], 0)
        Hn = np.linalg.inv(A) @ C @ A @ Hp
        return Hn / Hn[2, 2]

    def ref_of(g, Hc):
        w = view(g, Hc)
        v = cv2.warpPerspective(np.full(g.shape, 255, np.uint8), A @ Hc, (VW, VW), flags=cv2.INTER_NEAREST)
        return SIFT.detectAndCompute(CLAHE.apply(w), cv2.bitwise_and(CHAIN_MASK, cv2.erode(v, np.ones((9, 9), np.uint8))))

    def walk(order, Hstart, start_frame=None):
        Hp, fail = Hstart.copy(), 0
        ref = ref_of(frames[start_frame], Hstart) if start_frame is not None and start_frame in frames else None
        for k in order:
            if not lost[k] or k not in frames:
                break
            best = None
            Hc = Hp
            for _ in range(2):
                Hn, m, e = step(frames[k], Hc, kt, dt)
                if Hn is None or e > MAX_RMS or not plausible(Hn, Hp, 80 + 30 * fail):
                    break
                best, Hc = (Hn, m, e), Hn
            if best is None and ref is not None:
                # same lighting as the neighbour: match frame to frame (two rounds)
                Hc = chain_step(frames[k], Hp, ref)
                if Hc is not None:
                    Hc2 = chain_step(frames[k], Hc, ref)
                    Hc = Hc2 if Hc2 is not None else Hc
                    if plausible(Hc, Hp, 80 + 30 * fail):
                        best = (Hc, -2, 0.0); n_chain[0] += 1
            if best is None:
                # bright menu / result screens: lock on the round display edge instead
                He = edge_walk(frames[k], Hp)
                if He is not None and plausible(He, Hp, 80 + 30 * fail):
                    best = (He, -1, 0.0)
                    n_edge[0] += 1
            if best:
                H[k] = best[0]; cab_inl[k] = best[1]; validated.add(k)
                status[k], far[k], lost[k] = 0, 0, False
                Hp, fail = best[0], 0
                ref = ref_of(frames[k], Hp)
            else:
                fail += 1
                if fail > MAX_FAIL:
                    break

    def validated_start(k, direction):
        for j in range(VALIDATE):
            m = k - direction * j
            if m < 0 or m >= n or lost[m] or m not in frames:
                return None
            if m in validated:
                return m
            Hn, inl, e = step(frames[m], H[m], kt, dt)
            if Hn is not None and e < MAX_RMS and plausible(Hn, H[m], 40):
                validated.add(m)
                return m
            lost[m] = True; status[m] = 2; n_bad[0] += 1
        return None

    n_bad = [0]
    for rnd in range(4):
        before = lost.sum()
        for a, b in find_runs():
            s0 = validated_start(a - 1, +1) if a > 0 else None
            if s0 is not None:
                walk(range(s0 + 1, b + 1), H[s0], s0)
            s1 = validated_start(b + 1, -1) if b < n - 1 else None
            if s1 is not None:
                walk(range(s1 - 1, a - 1, -1), H[s1], s1)
        runs_now = find_runs()
        print(f'pass {rnd}: lost {before} -> {lost.sum()}; remaining long runs {runs_now}', flush=True)
        if lost.sum() >= before:
            break
    runs = runs_now
    print(f'boundary frames found wrong and redone: {n_bad[0]}; frames locked on the display edge: {n_edge[0]}; frame-to-frame: {n_chain[0]}', flush=True)

    # frames still lost: distance to nearest recovered/good frame (for render fallback)
    gidx = np.where(~lost)[0]
    for a, b in runs:
        for k in range(a, b + 1):
            if lost[k]:
                far[k] = int(np.min(np.abs(gidx - k)))
    L.update(Hcan=H, status=status, far=far, cab_inliers=cab_inl)
    np.savez(out, **L)
    print(f'still lost in long runs: {sum(lost[a:b+1].sum() for a, b in runs)}', flush=True)


if __name__ == '__main__':
    main()
