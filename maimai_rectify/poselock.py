"""16-point lock: 8 ring dots (screen plane) + 8 buttons (button plane) give
one physical camera pose per frame (6 degrees of freedom, fixed focal length).

Why: the buttons sit far from the centre (long lever for rotation and tilt),
stay visible in menus, and are a separate layer that stands out of the screen
by BUTTON_H ring radii; solving a real camera pose keeps both layers in step,
so a two-layer render stitches them without sliding, and a physical pose
cannot shear or stretch the picture.

usage: python poselock.py sdr.mp4 lock.npz focal_px out.npz [--h 0.14] [--eval]
  lock.npz: output of dotlock.py (Hcan, status, far, used)
writes out.npz: Hcan (screen layer), Hcan_b (button layer), rvec, tvec, f, h,
  status, far, n_dots, n_btn
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
from scipy.optimize import least_squares
import camera as cm
import render3 as r3
import dotlock as dl

BUTTON_RHO = 1.33                   # reference point on each button (ring radii): between its two screws
BV = 1.7                            # button view half-extent
BS = 720
BR = BS / (2 * BV)
BHP, BSR = 60, 26                   # button template half-size (whole button + screws), search radius (px)
B_MIN, B_DIST = 0.6, 0.12           # button match score and distinctiveness
ANG = np.deg2rad(22.5 + 45 * np.arange(8))
BEXP = np.float32(np.stack([BS / 2 + BR * BUTTON_RHO * np.sin(ANG),
                            BS / 2 - BR * BUTTON_RHO * np.cos(ANG)], 1))
DOT3 = np.stack([np.sin(ANG), -np.cos(ANG), np.zeros(8)], 1)
POSE_SIGMA = 1.0


def hp(x):
    """High-pass: keep outlines and screws, drop soft shading and moving highlights."""
    return x - cv2.GaussianBlur(x, (0, 0), 6)


def find_buttons(g, tpls):
    pos = np.full((8, 2), np.nan, np.float32)
    sc = np.zeros(8, np.float32)
    for k in range(8):
        cx, cy = int(round(BEXP[k, 0])), int(round(BEXP[k, 1]))
        y0, x0 = cy - BHP - BSR, cx - BHP - BSR
        reg = g[max(0, y0): cy + BHP + BSR + 1, max(0, x0): cx + BHP + BSR + 1]
        if reg.shape[0] < 2 * BHP + 3 or reg.shape[1] < 2 * BHP + 3:
            continue
        res = cv2.matchTemplate(reg, tpls[k], cv2.TM_CCOEFF_NORMED)
        _, mx, _, (x, y) = cv2.minMaxLoc(res)
        r2 = res.copy()
        cv2.circle(r2, (x, y), 6, -1.0, -1)
        if mx - r2.max() < B_DIST:
            mx = min(mx, 0.3)
        dx = dy = 0.0
        if 0 < x < res.shape[1] - 1:
            a, b, c = res[y, x - 1], res[y, x], res[y, x + 1]
            den = a - 2 * b + c
            dx = 0.5 * (a - c) / den if den < 0 else 0.0
        if 0 < y < res.shape[0] - 1:
            a, b, c = res[y - 1, x], res[y, x], res[y + 1, x]
            den = a - 2 * b + c
            dy = 0.5 * (a - c) / den if den < 0 else 0.0
        pos[k] = (max(0, x0) + BHP + x + dx, max(0, y0) + BHP + y + dy)
        sc[k] = mx
    return pos, sc


def views():
    As, _, _ = r3.view_matrix(r3.VIEWS['screen'], dl.S)
    Ab, _, _ = r3.view_matrix((-BV, BV, -BV, BV), BS)
    return As, Ab


def layer_views(fr, K, R, t, h, s, As, Ab, gray=True):
    Gs = cm.plane_homography(K, R, t, 0.0)
    Gb = cm.plane_homography(K, R, t, s * h)
    if gray:
        fr = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
    gs = cv2.warpPerspective(fr, As @ np.linalg.inv(Gs), (dl.S, dl.S)).astype(np.float32)
    gb = hp(cv2.warpPerspective(fr, Ab @ np.linalg.inv(Gb), (BS, BS)).astype(np.float32))
    return gs, gb, Gs, Gb


def solve_pose(K, rvec, tvec, img_pts, obj_pts, w):
    def res(x):
        p, _ = cv2.projectPoints(obj_pts, x[:3], x[3:], K, None)
        return ((p[:, 0, :] - img_pts) * w[:, None]).ravel()
    sol = least_squares(res, np.concatenate([rvec, tvec]), loss='soft_l1', f_scale=2.0,
                        x_scale='jac', max_nfev=80)
    r = res(sol.x).reshape(-1, 2) / np.maximum(w[:, None], 1e-6)
    return sol.x[:3], sol.x[3:], np.linalg.norm(r, axis=1)


def main():
    video, lock, f, out = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4]
    h = float(sys.argv[sys.argv.index('--h') + 1]) if '--h' in sys.argv else 0.14
    do_eval = '--eval' in sys.argv
    L = np.load(lock)
    Hc0, status, far, used = L['Hcan'], L['status'], L['far'], L['used']
    n = len(Hc0)
    live = far <= r3.HOLD_MAX
    cap = cv2.VideoCapture(video)
    W0, H0 = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    K = cm.K_of(f, W0 / 2, H0 / 2)
    As, Ab = views()
    rv = np.zeros((n, 3)); tv = np.zeros((n, 3))
    for i in range(n):
        R, t = cm.pose_from_homography(np.linalg.inv(Hc0[i]), K)
        rv[i] = cv2.Rodrigues(R)[0].ravel(); tv[i] = t
    good0 = np.where(live & (used >= 6))[0]
    s = cm.toward_camera(cv2.Rodrigues(rv[good0[len(good0) // 2]])[0], tv[good0[len(good0) // 2]])
    BTN3 = np.stack([BUTTON_RHO * np.sin(ANG), -BUTTON_RHO * np.cos(ANG), np.full(8, s * h)], 1)
    OBJ = np.concatenate([DOT3, BTN3]).astype(np.float64)

    # templates (dots: screen layer, buttons: button layer)
    pick = set(good0[::max(1, len(good0) // 140)])
    dp, bp = [[] for _ in range(8)], [[] for _ in range(8)]
    for i in range(n):
        ok, fr = cap.read()
        if not ok:
            break
        if i in pick:
            gs, gb, _, _ = layer_views(fr, K, cv2.Rodrigues(rv[i])[0], tv[i], h, s, As, Ab)
            for k in range(8):
                cx, cy = int(round(dl.EXP[k, 0])), int(round(dl.EXP[k, 1]))
                dp[k].append(gs[cy - dl.HP: cy + dl.HP + 1, cx - dl.HP: cx + dl.HP + 1])
                cx, cy = int(round(BEXP[k, 0])), int(round(BEXP[k, 1]))
                bp[k].append(gb[cy - BHP: cy + BHP + 1, cx - BHP: cx + BHP + 1])
    dt = [np.median(np.array(p), 0).astype(np.float32) for p in dp]
    bt = [np.median(np.array(p), 0).astype(np.float32) for p in bp]
    mont = np.hstack([cv2.resize(t_, (110, 110)) for t_ in bt])
    cv2.imwrite(out.replace('.npz', '_button_templates.png'), np.clip(mont * 4 + 128, 0, 255).astype(np.uint8))
    print(f'f={f:.0f} h={h:.2f} side={s:+.0f}; templates from {len(pick)} frames', flush=True)

    # per-frame joint solve
    nd = np.zeros(n, int); nb = np.zeros(n, int); err = np.full(n, np.nan)
    solved = np.zeros(n, bool)
    rv1, tv1 = rv.copy(), tv.copy()
    cap = cv2.VideoCapture(video)
    for i in range(n):
        ok, fr = cap.read()
        if not ok:
            break
        if not live[i]:
            continue
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        r_, t_ = rv[i].copy(), tv[i].copy()
        for rnd in range(2):
            gs, gb, Gs, Gb = layer_views(g, K, cv2.Rodrigues(r_)[0], t_, h, s, As, Ab, gray=False)
            dpos, dsc = dl.find_dots(gs, dt)
            bpos, bsc = find_buttons(gb, bt)
            dok, bok = dsc > dl.MIN_SCORE, bsc > B_MIN
            if dok.sum() + bok.sum() < 4 or (dok.sum() + bok.sum() < 5 and dok.sum() < 2):
                break
            # view px -> image px
            ip_d = (cv2.perspectiveTransform(dpos[dok][None], Gs @ np.linalg.inv(As))[0]
                    if dok.any() else np.zeros((0, 2), np.float32))
            ip_b = (cv2.perspectiveTransform(bpos[bok][None], Gb @ np.linalg.inv(Ab))[0]
                    if bok.any() else np.zeros((0, 2), np.float32))
            img = np.concatenate([ip_d, ip_b]).astype(np.float64)
            obj = np.concatenate([OBJ[:8][dok], OBJ[8:][bok]])
            w = np.concatenate([dsc[dok], 0.8 * bsc[bok]]).astype(np.float64)
            r_, t_, e = solve_pose(K, r_, t_, img, obj, w)
            nd[i], nb[i] = dok.sum(), bok.sum()
            err[i] = np.median(e)
            solved[i] = True
        rv1[i], tv1[i] = r_, t_
        if i % 1000 == 0:
            print('solve', i, flush=True)
    print(f'solved {solved.sum()} of {live.sum()} live frames; points per frame: dots {nd[solved].mean():.1f}, '
          f'buttons {nb[solved].mean():.1f}; frames with buttons only (<2 dots) {np.sum(solved & (nd < 2))}; '
          f'median reprojection {np.nanmedian(err):.2f} px (image)', flush=True)

    # temporal smoothing of the pose, weighted by evidence; unsolved frames follow neighbours
    wgt = np.where(solved, np.clip((nd + 0.7 * nb) / 10.0, 0.2, 1.0), 0.05)
    x = np.concatenate([rv1, tv1], 1)
    xs = r3.gauss_smooth(x, wgt, POSE_SIGMA, 4)
    keep = ~live
    xs[keep] = x[keep]
    Hs_, Hb_ = [], []
    for i in range(n):
        R = cv2.Rodrigues(xs[i, :3])[0]
        Hs_.append(np.linalg.inv(cm.plane_homography(K, R, xs[i, 3:], 0.0)) if live[i] else Hc0[i])
        Hb_.append(np.linalg.inv(cm.plane_homography(K, R, xs[i, 3:], s * h)) if live[i] else Hc0[i])
    Hs_, Hb_ = np.array(Hs_), np.array(Hb_)
    for i in range(n):
        Hs_[i] /= Hs_[i][2, 2]; Hb_[i] /= Hb_[i][2, 2]
    np.savez(out, Hcan=Hs_, Hcan_b=Hb_, rvec=xs[:, :3], tvec=xs[:, 3:], f=f, h=h, side=s,
             status=status, far=far, n_dots=nd, n_btn=nb, used=used)

    if do_eval:
        offd = np.full((n, 8, 2), np.nan, np.float32); scd = np.zeros((n, 8), np.float32)
        offb = np.full((n, 8, 2), np.nan, np.float32); scb = np.zeros((n, 8), np.float32)
        offd0 = np.full((n, 8, 2), np.nan, np.float32); scd0 = np.zeros((n, 8), np.float32)
        offb0 = np.full((n, 8, 2), np.nan, np.float32); scb0 = np.zeros((n, 8), np.float32)
        cap = cv2.VideoCapture(video)
        for i in range(n):
            ok, fr = cap.read()
            if not ok:
                break
            if not live[i]:
                continue
            g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
            for (Hs, Hb, od, sd, ob, sb) in [(Hs_[i], Hb_[i], offd, scd, offb, scb),
                                             (Hc0[i], Hc0[i], offd0, scd0, offb0, scb0)]:
                gs = cv2.warpPerspective(g, As @ Hs, (dl.S, dl.S)).astype(np.float32)
                p, s_ = dl.find_dots(gs, dt); od[i], sd[i] = p - dl.EXP, s_
                if Hb is Hb_[i]:
                    gb = hp(cv2.warpPerspective(g, Ab @ Hb, (BS, BS)).astype(np.float32))
                    p, s_ = find_buttons(gb, bt); ob[i], sb[i] = p - BEXP, s_
        dl.stats('dots  before (dot lock)  ', offd0, scd0, live)
        dl.stats('dots  after  (16-pt pose)', offd, scd, live)
        # buttons in the old single-plane render: measure them in the screen-plane-based button view
        cap = cv2.VideoCapture(video)
        for i in range(n):
            ok, fr = cap.read()
            if not ok:
                break
            if not live[i]:
                continue
            g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
            gb = hp(cv2.warpPerspective(g, Ab @ Hc0[i], (BS, BS)).astype(np.float32))
            p, s_ = find_buttons(gb, bt); offb0[i], scb0[i] = p - BEXP, s_
        bsc_ok = lambda sc: (sc > B_MIN).astype(np.float32) * 0.99   # reuse stats() threshold
        dl.stats('buttons before (one plane)', offb0, bsc_ok(scb0), live)
        dl.stats('buttons after  (two layer)', offb, bsc_ok(scb), live)


if __name__ == '__main__':
    main()
