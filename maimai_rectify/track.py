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
import livepreview
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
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


# ---------------------------------------------------------------- 多核：分段跟踪

LEAD = 30            # 非锚定段先预热这么多帧（结果不计入），再和相邻段在这段重叠里对表
SEAM_TOL = 3.0       # 重叠里两段的位姿差（跟踪分辨率像素）小于它才算接上


def _ring_px(H):
    pts = np.float32([[[T / 2, T / 2], [T / 2 + RT, T / 2], [T / 2, T / 2 + RT], [T / 2 - RT, T / 2]]])
    return cv2.perspectiveTransform(pts, np.linalg.inv(H))[0]


def _load_gray(video, a, b):
    cap = cv2.VideoCapture(video)
    cap.set(cv2.CAP_PROP_POS_FRAMES, a)
    out = []
    for _ in range(a, b):
        g = read_gray(cap)
        if g is None:
            break
        out.append(g)
    return out


def _track_order(trk, order, get, H_start, warm):
    """和串行版 run() 同样的逻辑。warm：第一帧允许大幅修正（从参考位姿出发时用）。返回 {帧: (H, inliers, rms)}。"""
    res = {}
    H = H_start.copy(); last_good = H_start.copy()
    first = True
    for i in order:
        g = get(i)
        if g is None:
            break
        if first and warm:                       # 从参考位姿迭代过去，不做每帧移动量检查
            for _ in range(6):
                Hn, k, e = trk.step(g, H)
                if k >= 12 and e < 2.5:
                    H = Hn
                else:
                    break
            last_good = H.copy()
        first = False
        Hn, k, e = trk.step(g, H)
        if k >= 12 and e < 2.5 and sane(Hn, H):
            Hn2, k2, e2 = trk.step(g, Hn)
            if k2 >= k * 0.8 and e2 < 2.5 and sane(Hn2, Hn):
                Hn, k, e = Hn2, k2, e2
            H = Hn; last_good = Hn
            res[i] = (Hn, k, e)
        else:
            H = last_good
            res[i] = (None, k, np.inf)
    return res


def _track_segment(a, b, direction, lead, video, H_start, warm, tpl):
    """跟踪 [a, b]（含两端）。direction=+1 从 a-lead 往后到 b；-1 从 b+lead 往前到 a。"""
    cv2.setNumThreads(1)
    trk = Tracker(tpl, annulus_mask())
    if direction > 0:
        s = max(0, a - lead)
        frames = _load_gray(video, s, b + 1)
        order = range(s, s + len(frames))
        get = lambda i: frames[i - s]
    else:
        e = b + lead
        frames = _load_gray(video, a, e + 1)
        order = range(a + len(frames) - 1, a - 1, -1)
        get = lambda i: frames[i - a]
    return _track_order(trk, order, get, H_start, warm)


def track_parallel(video, n, ref_idx, H0, tpl, early, jobs):
    """分段并行跟踪。锚定的两段（参考帧往前、往后）和串行完全一样；其他段从参考位姿预热，
    在重叠里和相邻段对表，对不上就从相邻段的位姿串行重跑。"""
    from concurrent.futures import ProcessPoolExecutor
    import multiprocessing as mp
    nb, nf = ref_idx + 1, n - ref_idx - 1
    kb = max(1, round(jobs * nb / max(n, 1))) if nb > 300 else 1
    kf = max(1, jobs - kb) if nf > 300 else 1
    segs = []                      # (a, b, direction, 是否锚定)
    edges = [round(ref_idx + 1 - j * nb / kb) for j in range(kb + 1)]     # 往前：ref..0
    for j in range(kb):
        segs.append((edges[j + 1], edges[j] - 1, -1, j == 0))
    edges = [round(ref_idx + 1 + j * nf / kf) for j in range(kf + 1)]     # 往后：ref+1..n-1
    for j in range(kf):
        if edges[j + 1] > edges[j]:
            segs.append((edges[j], edges[j + 1] - 1, +1, j == 0))
    print(f'parallel tracking: {len(segs)} segments', flush=True)
    results = {}
    ctx = mp.get_context('spawn')
    with ProcessPoolExecutor(len(segs), mp_context=ctx) as ex:
        futs = {}
        for sg in segs:
            a, b, d, anchored = sg
            if anchored:
                # 锚定段：从参考帧出发，和串行版一样（往前那段包含参考帧本身）
                futs[sg] = ex.submit(_track_segment, a, b, d, 0, video, H0, False, tpl)
            else:
                futs[sg] = ex.submit(_track_segment, a, b, d, LEAD, video, H0, True, tpl)
        for sg, f in futs.items():
            results[sg] = f.result()
    # 由锚定段往外，逐段对表
    final = {}
    trk = None
    for side in (-1, +1):
        chain = [sg for sg in segs if sg[2] == side]
        chain.sort(key=lambda sg: -sg[1] if side < 0 else sg[0])
        prev = None
        for sg in chain:
            a, b, d, anchored = sg
            r = results[sg]
            if not anchored:
                own = range(a, b + 1)
                lead_frames = range(b + 1, b + 1 + LEAD) if d < 0 else range(a - LEAD, a)
                ok_n, bad = 0, 0
                for i in lead_frames:
                    p, q = final.get(i), r.get(i)
                    if p is None or q is None or p[0] is None or q[0] is None:
                        continue
                    dist = np.abs(_ring_px(p[0]) - _ring_px(q[0])).max()
                    ok_n += dist < SEAM_TOL
                    bad += dist >= SEAM_TOL
                if ok_n < 5 or bad > ok_n // 4:
                    # 接不上：从相邻段在接缝处的位姿串行重跑这一段
                    seam = b + 1 if d < 0 else a - 1
                    Hs_ = [final[j][0] for j in (range(seam, seam + LEAD) if d < 0 else range(seam, seam - LEAD, -1))
                           if j in final and final[j][0] is not None]
                    H_start = Hs_[0] if Hs_ else H0
                    print(f'  segment {a}-{b}: seam check failed ({ok_n} ok / {bad} bad), re-tracking serially', flush=True)
                    if trk is None:
                        trk = Tracker(tpl, annulus_mask())
                    frames = _load_gray(video, a, b + 1)
                    order = range(b, a - 1, -1) if d < 0 else range(a, b + 1)
                    r = _track_order(trk, order, lambda i: frames[i - a], H_start, False)
                else:
                    print(f'  segment {a}-{b}: seam ok ({ok_n} frames agree)', flush=True)
                r = {i: v for i, v in r.items() if a <= i <= b}
            final.update(r)
    return final


def main():
    if sys.argv[2] == 'auto':
        import os
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import autoinit
        video, out = sys.argv[1], sys.argv[3]
        marks = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(out))), 'marks', 'marks.json')
        mk = autoinit.from_marks(marks)
        if mk is not None:
            ref_idx, ref_pts, note = mk
            ref_pts = np.float32(ref_pts)
            print(f'autoinit: {note}（{marks}）', flush=True)
        else:
            r = autoinit.auto_reference(video)
            if r is None:
                sys.exit('autoinit: 整段都没找到机台。可以用 maiig mark 视频 手动标一下内框再跑')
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

    import parallel
    done = [0]

    def run(order, frames_get):
        H = H0.copy()
        last_good = H0.copy()
        lost = 0
        for i in order:
            g = frames_get(i)
            if g is None:
                break
            done[0] += 1
            parallel.progress(done[0], n, lo=0.1, hi=1.0)
            Hn, k, e = trk.step(g, H)
            if livepreview.want():                  # 处理画面（默认关闭）：当前帧 + 跟踪到的判定环
                livepreview.save(livepreview.draw_pose(cv2.cvtColor(g, cv2.COLOR_GRAY2BGR), np.linalg.inv(Hn) @ np.array(
                    [[RT, 0, T / 2], [0, RT, T / 2], [0, 0, 1]], float)), f'track  frame {i}  inliers {k}')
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

    import parallel
    J = parallel.jobs()
    # 分段并行跟踪是实验选项：4 核上只从 325 s 降到 250 s（SIFT 本身已用多线程），
    # 且个别帧和串行结果不一致（跟踪结果依赖预测路径），默认关闭。MAIIG_PARALLEL_TRACK=1 打开
    import os
    if J > 1 and n > 600 and os.environ.get('MAIIG_PARALLEL_TRACK') == '1':
        del early
        final = track_parallel(video, n, ref_idx, H0, tpl, None, J)
        for i, (Hn, k, e) in final.items():
            inl[i] = k
            if Hn is not None:
                Hs[i], rms[i] = Hn, e
    else:
        run(range(ref_idx, -1, -1), lambda i: early[i])
        del early
        run(range(ref_idx + 1, n), lambda i: read_gray(cap))
    np.savez(out, H=Hs, inliers=inl, rms=rms, scale=SCALE, T=T, RT=RT, fps=fps,
             ref_idx=ref_idx, H0=H0)
    good = np.isfinite(Hs[:, 0, 0])
    print(f'done: {good.sum()}/{n} frames tracked, {time.time()-t0:.0f}s')


if __name__ == '__main__':
    main()
