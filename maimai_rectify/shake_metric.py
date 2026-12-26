"""独立稳定性指标：只看成品视频本身，不读任何锁定文件（lock*.npz / track*.npz）。

为什么要独立：stabilize.py 报告里的“抖动”是用同一份锁定算的（自证），只能说明平滑起了作用；
锁定本身错了、或渲染引入了抖动，它都看不出来。这里从画面里重新量一遍。

做法（纯 OpenCV，CPU，流式读帧）：
  1. KLT 角点跟踪（前后向一致性检查）。每对相邻帧用 RANSAC 单应拟合“主运动”，
     不符合的点（屏幕上移动的音符、特效、手和人）当外点，轨迹就此截断。
     留下的是和机台刚性一起动的点：机台外壳、按键、螺丝、屏幕上静止的 HUD。
  2. 只用长度 ≥ MIN_TRACK_S 的轨迹段。每条轨迹减去自身的高斯平滑（σ = --sigma 秒，默认 0.1 s，
     约 1.5 Hz 以上算抖动），得到高频残差。
  3. 每帧把所有轨迹的残差向量取平均（共模 = 整个画面一起晃 = 相机抖动；单点跟踪噪声被平均掉），
     其模长就是该帧的“高频抖动”。另报：
       - 局部抖动：各轨迹残差减去共模后的中位模长（画面“呼吸”、局部变形 + 跟踪噪声底）
       - 慢漂（--stationary 时）：各轨迹低频位置相对自身中位位置的共模偏移。
         回正版（cabinet/screen）机台应钉住不动，用它查慢漂；防抖版保留平移，不看这项。
所有像素都换算到 1080 宽画面（不同分辨率的成品可直接比）。

usage:
  python shake_metric.py video.mp4 [--half left|right] [--sigma 0.1] [--exclude cx,cy,r]
                         [--stationary] [--csv out.csv] [--json out.json]
    --half      对比视频（左原片、右成品）只测一半
    --exclude   排除一个圆（相对宽高的比例：cx,cy 为 0~1，r 相对宽度），可重复，
                比如回正版屏幕在画面中心：--exclude 0.5,0.5,0.25
"""
import argparse, json, sys, time
import cv2
import numpy as np

AW = 540                  # 分析宽度
REF_W = 1080              # 报告用的宽度
MAX_PTS = 500
MIN_PTS = 250
REDETECT_EVERY = 5
FB_MAX = 0.6              # 前后向误差上限（分析像素）
RANSAC_PX = 1.0           # 主运动内点阈值（分析像素）
MIN_TRACK_S = 0.6         # 轨迹最短时长（秒）
MIN_TRACKS_PER_FRAME = 8  # 某帧可用轨迹少于此数则不计
LK = dict(winSize=(21, 21), maxLevel=3,
          criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))


def parse_args(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('video')
    ap.add_argument('--half', choices=['left', 'right'])
    ap.add_argument('--sigma', type=float, default=0.1, help='高频/低频分界（秒）')
    ap.add_argument('--exclude', action='append', default=[], help='cx,cy,r（比例）')
    ap.add_argument('--stationary', action='store_true', help='画面应当静止（回正版），报告慢漂')
    ap.add_argument('--start', type=int, default=0)
    ap.add_argument('--frames', type=int, default=0, help='只测这么多帧（0=全部）')
    ap.add_argument('--csv')
    ap.add_argument('--json')
    ap.add_argument('--quiet', action='store_true')
    return ap.parse_args(argv)


def frames_gray(path, half=None, start=0, limit=0):
    """流式产出 (帧号, 分析分辨率灰度图, 换算到 1080 宽的倍数)。"""
    cap = cv2.VideoCapture(path)
    if start:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start)
    i = start
    while True:
        ok, f = cap.read()
        if not ok or (limit and i - start >= limit):
            break
        if half == 'left':
            f = f[:, : f.shape[1] // 2]
        elif half == 'right':
            f = f[:, f.shape[1] // 2:]
        h, w = f.shape[:2]
        g = cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (AW, int(round(h * AW / w))),
                       interpolation=cv2.INTER_AREA)
        yield i, g, REF_W / AW
        i += 1


def static_mask(g, excl):
    """可以取角点的区域：去掉排除圆和没有纹理的常数区（黑边、填充）。"""
    h, w = g.shape
    m = np.full((h, w), 255, np.uint8)
    for cx, cy, r in excl:
        cv2.circle(m, (int(cx * w), int(cy * h)), int(r * w), 0, -1)
    gf = g.astype(np.float32)
    var = cv2.blur(gf * gf, (9, 9)) - cv2.blur(gf, (9, 9)) ** 2
    m[var < 4.0] = 0
    return m


def track(path, half=None, excl=(), start=0, limit=0, quiet=False):
    """返回 obs: 列表，每项 (帧号, ids(n,), pts(n,2) 分析像素)，以及 fps、帧数、换算倍数。"""
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cap.release()
    obs = []
    prev = None
    ids = np.zeros(0, int)
    pts = np.zeros((0, 2), np.float32)
    next_id = 0
    n = 0
    k = REF_W / AW
    t0 = time.time()
    for i, g, k in frames_gray(path, half, start, limit):
        n += 1
        if prev is not None and len(pts):
            p1, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, pts.reshape(-1, 1, 2), None, **LK)
            p0b, stb, _ = cv2.calcOpticalFlowPyrLK(g, prev, p1, None, **LK)
            fb = np.linalg.norm(p0b.reshape(-1, 2) - pts, axis=1)
            ok = (st.ravel() == 1) & (stb.ravel() == 1) & (fb < FB_MAX)
            p1 = p1.reshape(-1, 2)
            h, w = g.shape
            ok &= (p1[:, 0] >= 0) & (p1[:, 0] < w) & (p1[:, 1] >= 0) & (p1[:, 1] < h)
            if ok.sum() >= 8:
                H, inl = cv2.findHomography(pts[ok], p1[ok], cv2.RANSAC, RANSAC_PX, maxIters=2000)
                if H is not None:
                    okk = np.where(ok)[0]
                    ok[okk[inl.ravel() == 0]] = False
                else:
                    ok[:] = False
            else:
                ok[:] = False
            ids, pts = ids[ok], p1[ok].astype(np.float32)
        if len(pts) < MIN_PTS or (n % REDETECT_EVERY == 0 and len(pts) < MAX_PTS):
            m = static_mask(g, excl)
            for x, y in pts:
                cv2.circle(m, (int(x), int(y)), 8, 0, -1)
            new = cv2.goodFeaturesToTrack(g, MAX_PTS - len(pts), 0.01, 8, mask=m, blockSize=7)
            if new is not None:
                new = new.reshape(-1, 2).astype(np.float32)
                pts = np.vstack([pts, new])
                ids = np.concatenate([ids, np.arange(next_id, next_id + len(new))])
                next_id += len(new)
        obs.append((i, ids.copy(), pts.copy()))
        prev = g
        if not quiet and n % 500 == 0:
            print(f'  {n} 帧，{len(pts)} 点，{time.time()-t0:.0f}s', flush=True)
    return obs, fps, n, k


def gauss_smooth_1d(x, sigma):
    r = int(3 * sigma) + 1
    kk = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    kk /= kk.sum()
    xp = np.pad(x, ((r, r), (0, 0)), mode='edge')
    return np.stack([np.convolve(xp[:, j], kk, 'valid') for j in range(x.shape[1])], 1)


def analyse(obs, fps, sigma_s, stationary=False):
    """由轨迹算每帧指标。返回 dict of arrays（长度 = 帧数，单位：分析像素）。"""
    if not obs:
        return None
    f0 = obs[0][0]
    nf = obs[-1][0] - f0 + 1
    # 重组轨迹：id -> (帧, x, y)
    rows = [np.column_stack([np.full(len(ids), fi - f0), ids, p]) for fi, ids, p in obs if len(ids)]
    A = np.vstack(rows)
    A = A[np.lexsort((A[:, 0], A[:, 1]))]
    sig = max(sigma_s * fps, 1.0)
    edge = int(np.ceil(2 * sig))
    min_len = max(int(MIN_TRACK_S * fps), 4 * edge + 1)
    s_hf = np.zeros((nf, 2)); n_hf = np.zeros(nf)
    res_lists = [[] for _ in range(nf)]
    s_lf = np.zeros((nf, 2)); n_lf = np.zeros(nf)
    splits = np.where(np.diff(A[:, 1]) != 0)[0] + 1
    for seg in np.split(A, splits):
        if len(seg) < min_len:
            continue
        t = seg[:, 0].astype(int)
        if t[-1] - t[0] + 1 != len(t):          # 轨迹应连续（断开就是新 id，这里只是保险）
            continue
        xy = seg[:, 2:4]
        sm = gauss_smooth_1d(xy, sig)
        r = (xy - sm)[edge: len(t) - edge]
        tt = t[edge: len(t) - edge]
        s_hf[tt] += r
        n_hf[tt] += 1
        for a, b in zip(tt, r):
            res_lists[a].append(b)
        if stationary:
            d = sm - np.median(sm, 0)
            s_lf[t] += d
            n_lf[t] += 1
    ok = n_hf >= MIN_TRACKS_PER_FRAME
    common = np.where(ok[:, None], s_hf / np.maximum(n_hf, 1)[:, None], np.nan)
    jitter = np.linalg.norm(common, axis=1)
    local = np.full(nf, np.nan)
    for a in np.where(ok)[0]:
        R = np.array(res_lists[a])
        local[a] = np.median(np.linalg.norm(R - common[a], axis=1))
    out = dict(frame=np.arange(nf) + f0, jitter=jitter, dx=common[:, 0], dy=common[:, 1],
               local=local, tracks=n_hf)
    if stationary:
        okl = n_lf >= MIN_TRACKS_PER_FRAME
        drift = np.where(okl[:, None], s_lf / np.maximum(n_lf, 1)[:, None], np.nan)
        out['drift'] = np.linalg.norm(drift, axis=1)
    return out


def summarize(m, k, n_frames):
    """k: 分析像素 -> 1080 宽像素。"""
    def pct(x):
        x = x[np.isfinite(x)] * k
        if len(x) == 0:
            return None
        return dict(p50=round(float(np.percentile(x, 50)), 3), p95=round(float(np.percentile(x, 95)), 3),
                    p99=round(float(np.percentile(x, 99)), 3), max=round(float(x.max()), 3))
    s = dict(frames=int(n_frames), measured=int(np.isfinite(m['jitter']).sum()),
             coverage=round(float(np.isfinite(m['jitter']).mean()), 3),
             tracks_per_frame=round(float(np.median(m['tracks'][m['tracks'] > 0])) if (m['tracks'] > 0).any() else 0, 1),
             jitter=pct(m['jitter']), local=pct(m['local']), unit='px @1080 wide')
    if 'drift' in m:
        s['drift'] = pct(m['drift'])
    return s


def measure(video, half=None, sigma=0.1, exclude=(), stationary=False, start=0, frames=0, quiet=True):
    obs, fps, n, k = track(video, half, exclude, start, frames, quiet)
    m = analyse(obs, fps, sigma, stationary)
    if m is None:
        return None, None
    return summarize(m, k, n), (m, k)


def fmt(s):
    if s is None or s['jitter'] is None:
        return '没有足够的静止特征可测'
    j, l = s['jitter'], s['local']
    t = (f'高频抖动 p50 {j["p50"]:.2f}  p95 {j["p95"]:.2f}  p99 {j["p99"]:.2f}  max {j["max"]:.2f} | '
         f'局部 p50 {l["p50"]:.2f} p95 {l["p95"]:.2f} | 覆盖 {s["coverage"]:.0%}，每帧 {s["tracks_per_frame"]:.0f} 条轨迹')
    if s.get('drift'):
        t += f' | 慢漂 p95 {s["drift"]["p95"]:.2f}'
    return t + '（px，1080 宽）'


def main(argv=None):
    a = parse_args(argv)
    excl = [tuple(float(v) for v in e.split(',')) for e in a.exclude]
    t0 = time.time()
    s, mk = measure(a.video, a.half, a.sigma, excl, a.stationary, a.start, a.frames, a.quiet)
    name = a.video + (f' [{a.half}]' if a.half else '')
    print(f'{name}: {fmt(s)}  ({time.time()-t0:.0f}s)')
    if a.csv and mk:
        m, k = mk
        cols = ['frame', 'jitter', 'dx', 'dy', 'local', 'tracks'] + (['drift'] if 'drift' in m else [])
        data = np.column_stack([m[c] * (k if c not in ('frame', 'tracks') else 1) for c in cols])
        np.savetxt(a.csv, data, delimiter=',', fmt='%.3f', header=','.join(cols), comments='')
    if a.json:
        json.dump(s, open(a.json, 'w'), ensure_ascii=False, indent=1)
    return s


if __name__ == '__main__':
    main()
