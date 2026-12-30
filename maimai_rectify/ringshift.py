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
       python ringshift.py auto source_video.mp4 button_lock.npz out.npz [--rounds 2]
  auto：不用先出片。直接从原视频抽帧，按按键层锁定投到 cabinet 正视图取中位图来量，量完修正、再量，
        迭代 --rounds 轮（自动流水线用）。按键模板来自屏幕层视图，斜拍视差会被“烤”进按键层锁定，
        不修正的话键环偏心、外圈按键变形。
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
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


def key_median(video, Hcan, k=90, W=720):
    """按键层锁定 -> cabinet 正视图中位图（流式读原视频，只留抽到的帧）。"""
    import render3 as r3
    A, W, Hh = r3.view_matrix(r3.VIEWS['cabinet'], W)
    ok = np.array([np.isfinite(h).all() for h in Hcan])
    idx = np.where(ok)[0]
    if len(idx) == 0:
        return None
    pick = set(idx[np.linspace(len(idx) * 0.05, len(idx) * 0.95 - 1, min(k, len(idx))).astype(int)].tolist())
    cap = cv2.VideoCapture(video)
    st = []
    for i in range(max(pick) + 1):
        if not cap.grab():
            break
        if i in pick:
            _, f = cap.retrieve()
            st.append(cv2.warpPerspective(f, A @ Hcan[i], (W, Hh)))
    return np.median(np.array(st), 0).astype(np.uint8)


def measure_med(med):
    P, c, R = profiles(med)
    delta, sc = shifts(P)
    sol, res, keep = fit(delta, sc)
    return sol, keep


def auto(video, lock_in, lock_out, rounds=2):
    L = dict(np.load(lock_in))
    H = np.array(L['Hcan'], float)
    total = np.zeros(2)
    for r in range(rounds):
        med = key_median(video, H)
        if med is None:
            print('no locked frames'); break
        sol, keep = measure_med(med)
        dx, dy = float(sol[0]), float(sol[1])
        print(f'round {r + 1}: key ring centre offset dx {dx:+.3f} dy {dy:+.3f} ring radii (keys used {int(keep.sum())}/8)', flush=True)
        if keep.sum() < 5:
            print('  too few keys measured, stop'); break
        T = np.array([[1, 0, -dx], [0, 1, -dy], [0, 0, 1.0]])
        H = np.array([T @ h for h in H])
        total += [dx, dy]
        if np.hypot(dx, dy) < 0.004:
            break
    L['Hcan'] = H
    L['ringshift'] = total
    np.savez(lock_out, **L)
    print(f'total shift dx {total[0]:+.3f} dy {total[1]:+.3f} -> {lock_out}')


if __name__ == '__main__':
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == 'auto':
        rounds = int(a[a.index('--rounds') + 1]) if '--rounds' in a else 2
        auto(a[0], a[1], a[2], rounds)
        sys.exit(0)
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
