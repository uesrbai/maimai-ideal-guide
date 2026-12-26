"""Track the maimai DX screen plane through a handheld video.

Each frame is warped into the canonical (front-on) view using the previous
frame's homography, then SIFT-matched against a fixed reference template of the
judgement ring and bezel. Matching against one fixed reference (not the previous
frame) means errors do not accumulate.

Canonical coordinates: screen centre at (0, 0), judgement-ring radius = 1.
The 8 ring dots sit at angles 22.5 + 45k degrees clockwise from the top.

usage: python track.py video.mp4 ref_frame "x1,y1;x2,y2;..." out.npz
  ref points: full-res pixel positions of the 8 ring dots, clockwise starting
  at the top-right one; use "nan,nan" for a dot that is not visible.
       python track.py video.mp4 auto out.npz
  自动模式：autoinit.py 抽帧找机台、挑参考帧（不用手标）。之后请跑
  calibrate.py 消掉粗定位留下的固定偏差。
"""
import sys, time
import cv2
import numpy as np

SCALE = 0.5            # tracking resolution relative to source
T, RT = 600, 215.0     # template size and ring radius in template px
R_IN, R_OUT = 0.90, 1.38   # annulus used for matching (ring, border, bezel)


def ring_dots():
    a = np.deg2rad(22.5 + 45 * np.arange(8))
    return np.stack([np.sin(a), -np.cos(a)], 1)


def canon_to_tpl():
    return np.array([[RT, 0, T / 2], [0, RT, T / 2], [0, 0, 1]], float)


def annulus_mask():
    yy, xx = np.mgrid[0:T, 0:T]
    r = np.hypot(xx - T / 2, yy - T / 2) / RT
    return (((r > R_IN) & (r < R_OUT)) * 255).astype(np.uint8)


def prep(gray):
    return CLAHE.apply(gray)


CLAHE = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
SIFT = cv2.SIFT_create(nfeatures=1500, contrastThreshold=0.02)
MATCHER = cv2.BFMatcher(cv2.NORM_L2)


def read_gray(cap):
    ok, f = cap.read()
    if not ok:
        return None
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)


class Tracker:
    def __init__(self, tpl_img, mask):
        self.mask = mask
        self.kp, self.des = SIFT.detectAndCompute(prep(tpl_img), mask)
        self.tpl_pts = np.float32([k.pt for k in self.kp])

    def step(self, gray, H_pred):
        """H maps tracking-res source px -> template px. Returns (H, inliers, rms)."""
        warped = cv2.warpPerspective(gray, H_pred, (T, T), flags=cv2.INTER_LINEAR)
        valid = cv2.warpPerspective(np.full_like(gray, 255), H_pred, (T, T),
                                    flags=cv2.INTER_NEAREST)
        m = cv2.bitwise_and(self.mask, cv2.erode(valid, np.ones((9, 9), np.uint8)))
        kp, des = SIFT.detectAndCompute(prep(warped), m)
        if des is None or len(kp) < 8:
            return H_pred, 0, np.inf
        pairs = MATCHER.knnMatch(des, self.des, k=2)
        src, dst = [], []
        for p in pairs:
            if len(p) < 2:
                continue
            a, b = p
            if a.distance < 0.8 * b.distance:
                s = np.float32(kp[a.queryIdx].pt)
                d = self.tpl_pts[a.trainIdx]
                if np.linalg.norm(s - d) < 90:      # prediction is close
                    src.append(s); dst.append(d)
        if len(src) < 8:
            return H_pred, len(src), np.inf
        src, dst = np.float32(src), np.float32(dst)
        C, inl = cv2.findHomography(src, dst, cv2.RANSAC, 2.5, maxIters=3000,
                                    confidence=0.999)
        if C is None:
            return H_pred, 0, np.inf
        inl = inl.ravel().astype(bool)
        if inl.sum() < 8:
            return H_pred, int(inl.sum()), np.inf
        # refine on inliers only
        C, _ = cv2.findHomography(src[inl], dst[inl], 0)
        if C is None:
            return H_pred, 0, np.inf
        proj = cv2.perspectiveTransform(src[inl][None], C)[0]
        rms = float(np.sqrt(np.mean(np.sum((proj - dst[inl]) ** 2, 1))))
        H = C @ H_pred
        return H / H[2, 2], int(inl.sum()), rms


def sane(H_new, H_old):
    """Reject corrections that move the ring centre/radius implausibly."""
    pts = np.float32([[[T / 2, T / 2], [T / 2 + RT, T / 2], [T / 2, T / 2 + RT]]])
    a = cv2.perspectiveTransform(pts, np.linalg.inv(H_new))[0]
    b = cv2.perspectiveTransform(pts, np.linalg.inv(H_old))[0]
    return np.max(np.linalg.norm(a - b, axis=1)) < 60   # tracking px per frame


def main():
    if sys.argv[2] == 'auto':
        import os
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import autoinit
        video, out = sys.argv[1], sys.argv[3]
        r = autoinit.auto_reference(video)
        if r is None:
            sys.exit('autoinit: 整段都没找到机台，请手动标点')
        ref_idx, ref_pts, info = r
        ref_pts = np.float32(ref_pts)
        print(f'autoinit: 参考帧 {ref_idx}，{info["support"]}/{info["sampled"]} 个抽样帧支持', flush=True)
    else:
        video, ref_idx, ref_str, out = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
        ref_pts = np.float32([[float(v) for v in p.split(',')] for p in ref_str.split(';')])
    cap = cv2.VideoCapture(video)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS)

    # pass A: read frames 0..ref into memory (needed to go backwards)
    t0 = time.time()
    early = []
    for i in range(ref_idx + 1):
        early.append(read_gray(cap))
    print(f'loaded {len(early)} frames in {time.time()-t0:.0f}s', flush=True)

    # initial homography from the manual ring dots
    ok = ~np.isnan(ref_pts[:, 0])
    dst = (ring_dots() * RT + T / 2).astype(np.float32)
    H0, _ = cv2.findHomography(ref_pts[ok] * SCALE, dst[ok], 0)
    H0 /= H0[2, 2]
    tpl = cv2.warpPerspective(early[ref_idx], H0, (T, T), flags=cv2.INTER_LINEAR)
    cv2.imwrite(out.replace('.npz', '_template.png'), tpl)
    trk = Tracker(tpl, annulus_mask())
    print('template keypoints:', len(trk.kp), flush=True)

    Hs = np.full((n, 3, 3), np.nan)
    inl = np.zeros(n, int)
    rms = np.full(n, np.inf)

    def run(order, frames_get):
        H = H0.copy()
        last_good = H0.copy()
        lost = 0
        for i in order:
            g = frames_get(i)
            if g is None:
                break
            Hn, k, e = trk.step(g, H)
            if k >= 12 and e < 2.5 and sane(Hn, H):
                # one more iteration from the corrected guess sharpens the fit
                Hn2, k2, e2 = trk.step(g, Hn)
                if k2 >= k * 0.8 and e2 < 2.5 and sane(Hn2, Hn):
                    Hn, k, e = Hn2, k2, e2
                H = Hn; last_good = Hn; lost = 0
                Hs[i], inl[i], rms[i] = Hn, k, e
            else:
                lost += 1
                H = last_good            # keep predicting from last good pose
                inl[i] = k
            if i % 200 == 0:
                print(f'frame {i}: inliers {k} rms {e:.2f}  ({time.time()-t0:.0f}s)',
                      flush=True)

    run(range(ref_idx, -1, -1), lambda i: early[i])
    del early
    run(range(ref_idx + 1, n), lambda i: read_gray(cap))
    np.savez(out, H=Hs, inliers=inl, rms=rms, scale=SCALE, T=T, RT=RT, fps=fps,
             ref_idx=ref_idx, H0=H0)
    good = np.isfinite(Hs[:, 0, 0])
    print(f'done: {good.sum()}/{n} frames tracked, {time.time()-t0:.0f}s')


if __name__ == '__main__':
    main()
