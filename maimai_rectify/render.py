"""Smooth tracked homographies and render the front-on video.

usage: python render.py video.mp4 track.npz out_dir [size]
writes: rectified.mp4 (front-on view, with audio), compare.mp4 (original +
overlay | rectified, with audio), quality.csv
"""
import sys, subprocess, os
import cv2
import numpy as np

MAX_GAP = 20        # frames: shorter tracking gaps are interpolated
SIGMA = 1.0         # frames: temporal smoothing of the anchor points
SPIKE_OUT_PX = 8.0  # output px: a weak frame this far from its neighbours is a wrong lock
WEAK_INLIERS = 25   # frames with fewer matches than this count as weak


def main():
    video, npz, out_dir = sys.argv[1], sys.argv[2], sys.argv[3]
    S = int(sys.argv[4]) if len(sys.argv) > 4 else 720
    RO = S * 0.345                      # ring radius in output px (buttons fit)
    d = np.load(npz)
    Hs, scale, T, RT, fps = d['H'], float(d['scale']), int(d['T']), float(d['RT']), float(d['fps'])
    n = len(Hs)
    os.makedirs(out_dir, exist_ok=True)

    # canonical -> template px, source full-res -> source tracking-res
    K = np.array([[RT, 0, T / 2], [0, RT, T / 2], [0, 0, 1]])
    D = np.diag([scale, scale, 1.0])
    anchors = np.float32([[-1.2, -1.2], [1.2, -1.2], [1.2, 1.2], [-1.2, 1.2]])

    # anchor positions in full-res source px for each tracked frame
    P = np.full((n, 4, 2), np.nan)
    for i in range(n):
        if np.isfinite(Hs[i, 0, 0]):
            Hc = np.linalg.inv(K) @ Hs[i] @ D           # full-res src -> canonical
            P[i] = cv2.perspectiveTransform(anchors[None], np.linalg.inv(Hc))[0]
    raw_ok = np.isfinite(P[:, 0, 0])

    # drop wrong locks: weak frames (few matches) that jump away from both
    # neighbours. Measured in output px so the threshold is scale independent.
    ok = raw_ok.copy()
    flat = P.reshape(n, 8)
    inl = d['inliers']
    size = np.full(n, np.nan)                       # source px per anchor spacing
    size[raw_ok] = np.linalg.norm(P[raw_ok, 1] - P[raw_ok, 0], axis=1)
    to_out = 2.4 * RO / size                        # source px -> output px
    for _ in range(2):
        for i in range(1, n - 1):
            if not ok[i] or inl[i] >= WEAK_INLIERS:
                continue
            nb = [j for j in (i - 1, i + 1) if ok[j]]
            if not nb:
                continue
            ref = np.mean([flat[j] for j in nb], 0)
            dev = np.max(np.linalg.norm((flat[i] - ref).reshape(4, 2), axis=1)) * to_out[i]
            if dev > SPIKE_OUT_PX:
                ok[i] = False

    # fill short gaps, leave long gaps empty
    filled = np.full_like(flat, np.nan)
    good = np.where(ok)[0]
    filled[good] = flat[good]
    status = np.where(ok, 0, 2)                 # 0 tracked, 1 interpolated, 2 lost
    for a, b in zip(good[:-1], good[1:]):
        if 1 < b - a <= MAX_GAP + 1:
            w = (np.arange(a + 1, b) - a) / (b - a)
            filled[a + 1:b] = flat[a] * (1 - w[:, None]) + flat[b] * w[:, None]
            status[a + 1:b] = 1
    have = np.isfinite(filled[:, 0])

    # confidence-weighted gaussian smoothing inside each continuous segment
    w_all = np.where(status == 0, np.clip(inl / 40.0, 0.15, 1.0), 0.1)
    sm = filled.copy()
    k = np.arange(-4, 5)
    g = np.exp(-0.5 * (k / SIGMA) ** 2)
    segs = np.split(np.arange(n), np.where(np.diff(have.astype(int)) != 0)[0] + 1)
    for seg in segs:
        if not have[seg[0]] or len(seg) < 3:
            continue
        for i in seg:
            js = np.clip(i + k, seg[0], seg[-1])
            w = g * w_all[js]
            sm[i] = (filled[js] * w[:, None]).sum(0) / w.sum()

    dst = np.float32(S / 2 + RO * anchors)
    Hout = [None] * n
    for i in range(n):
        if have[i]:
            Hout[i] = cv2.getPerspectiveTransform(np.float32(sm[i].reshape(4, 2)), dst)

    # how far smoothing moved the ring (output px) = residual detection jitter
    ring = np.float32([[np.sin(a), -np.cos(a)] for a in np.deg2rad(22.5 + 45 * np.arange(8))])
    jit = []
    for i in np.where(ok)[0]:
        Hr = cv2.getPerspectiveTransform(np.float32(flat[i].reshape(4, 2)), dst)
        pr = cv2.perspectiveTransform((S / 2 + RO * ring)[None].astype(np.float32),
                                      np.linalg.inv(Hr) )
        ps = cv2.perspectiveTransform(pr, Hout[i])[0]
        jit.append(np.max(np.linalg.norm(ps - (S / 2 + RO * ring), axis=1)))
    jit = np.array(jit)

    with open(os.path.join(out_dir, 'quality.csv'), 'w') as f:
        f.write('frame,status,inliers,rms\n')
        for i in range(n):
            f.write(f"{i},{['tracked','interpolated','lost'][status[i]]},{d['inliers'][i]},{d['rms'][i]:.3f}\n")
    print(f'frames: {n}  tracked {ok.sum()}  interpolated {(status==1).sum()}  '
          f'lost {(status==2).sum()}  (outliers dropped {raw_ok.sum()-ok.sum()})')
    print(f'smoothing shift (output px, S={S}): median {np.median(jit):.2f}  '
          f'p95 {np.percentile(jit,95):.2f}  max {jit.max():.2f}')

    # ---- render
    cap = cv2.VideoCapture(video)
    W0, H0 = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    lw = int(round(W0 * S / H0)) // 2 * 2
    CW = lw + S

    def enc(path, w, h):
        return subprocess.Popen(
            ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24',
             '-s', f'{w}x{h}', '-r', f'{fps}', '-i', '-', '-i', video,
             '-map', '0:v', '-map', '1:a?', '-c:v', 'libx264', '-preset', 'veryfast',
             '-crf', '20', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k',
             '-shortest', path], stdin=subprocess.PIPE)

    e1 = enc(os.path.join(out_dir, 'rectified.mp4'), S, S)
    e2 = enc(os.path.join(out_dir, 'compare.mp4'), CW, S)
    circ = np.float32([[np.sin(a), -np.cos(a)] for a in np.linspace(0, 2 * np.pi, 120)])
    col = [(80, 220, 80), (0, 200, 255), (60, 60, 255)]
    label = ['tracked', 'interpolated', 'lost']
    for i in range(n):
        ok_, fr = cap.read()
        if not ok_:
            break
        if Hout[i] is not None:
            rect = cv2.warpPerspective(fr, Hout[i], (S, S), flags=cv2.INTER_LANCZOS4)
        else:
            rect = np.zeros((S, S, 3), np.uint8)
            cv2.putText(rect, 'not locked', (S // 2 - 90, S // 2), 0, 1, (200, 200, 200), 2)
        e1.stdin.write(rect.tobytes())
        left = fr.copy()
        if Hout[i] is not None:
            Hi = np.linalg.inv(Hout[i])
            c = cv2.perspectiveTransform((S / 2 + RO * circ)[None], Hi)[0]
            cv2.polylines(left, [c.astype(np.int32)], True, col[status[i]], 4)
            for p in cv2.perspectiveTransform((S / 2 + RO * ring)[None], Hi)[0]:
                cv2.circle(left, tuple(int(v) for v in p), 12, col[status[i]], 3)
        left = cv2.resize(left, (lw, S), interpolation=cv2.INTER_AREA)
        cv2.putText(left, f'{i}  {label[status[i]]}', (10, 30), 0, 0.8, col[status[i]], 2)
        e2.stdin.write(np.hstack([left, rect]).tobytes())
        if i % 500 == 0:
            print('render', i, flush=True)
    for e in (e1, e2):
        e.stdin.close(); e.wait()
    print('done')


if __name__ == '__main__':
    main()
