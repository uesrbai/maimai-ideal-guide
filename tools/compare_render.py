"""回正渲染对比（不需要原片）：用训练集帧（540 宽）+ data/ 的锁定，同一帧并排渲染三种方法，输出对比图。
  A 只用屏幕单应（单平面）
  B 现有 render3：两层（屏幕层 + 按键层，按键层内缘钉到屏幕边）+ edgecrop 固定对称裁切
  C relief.py：按高度取样（屏幕 / 黑边 / 按键面）+ 逐帧几何对称裁切
usage: python tools/compare_render.py DATASET_DIR IMG_5980 out.jpg [--frames 4] [--view cabinet]
"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'maimai_rectify'))
import cv2
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', 'maimai_rectify'))
import cvio  # noqa: F401  中文路径也能读写图片（Windows）
import numpy as np
import jointlock as jl
import relief as rl
import render3 as r3
from edgecrop import EdgeFix

ROOT = os.path.join(HERE, '..')
D2 = np.diag([0.5, 0.5, 1.0])


def two_layer(fr, Hs, Hb, A, W, Hh):
    """render3 的两层 + 锚定（照搬 anchored_maps 的做法）。Hs/Hb: 源像素 -> 规范。"""
    yv, xv = np.mgrid[0:Hh, 0:W].astype(np.float32)
    uv, vv = (xv - A[0, 2]) / A[0, 0], (yv - A[1, 2]) / A[1, 1]
    rv = np.hypot(uv, vv); thv = np.arctan2(uv, -vv)
    ux, uy = uv / np.maximum(rv, 1e-6), vv / np.maximum(rv, 1e-6)
    circ = np.linspace(-np.pi, np.pi, 721)[:-1]
    cp = np.stack([r3.DISPLAY_R * np.sin(circ), -r3.DISPLAY_R * np.cos(circ), np.ones_like(circ)])
    M = Hb @ np.linalg.inv(Hs)
    q = M @ cp; q = q[:2] / q[2]
    phi = np.arctan2(q[0], -q[1]); rho = np.hypot(q[0], q[1]); o = np.argsort(phi)
    rho_v = np.interp(thv, phi[o], rho[o], period=2 * np.pi)
    s = np.where(rv >= r3.DISPLAY_R, rho_v + (rv - r3.DISPLAY_R) * (r3.ANCHOR_HI - rho_v) / (r3.ANCHOR_HI - r3.DISPLAY_R),
                 rv * rho_v / r3.DISPLAY_R)
    s = np.where(rv > r3.ANCHOR_HI, rv, s)
    X, Y = ux * s, uy * s
    Hi = np.linalg.inv(Hb)
    w = Hi[2, 0] * X + Hi[2, 1] * Y + Hi[2, 2]
    mx = ((Hi[0, 0] * X + Hi[0, 1] * Y + Hi[0, 2]) / w).astype(np.float32)
    my = ((Hi[1, 0] * X + Hi[1, 1] * Y + Hi[1, 2]) / w).astype(np.float32)
    rb = cv2.remap(fr, mx, my, cv2.INTER_LANCZOS4).astype(np.float32)
    rs = cv2.warpPerspective(fr, A @ Hs, (W, Hh), flags=cv2.INTER_LANCZOS4).astype(np.float32)
    seam = r3.ANCHOR_SEAM
    wb = np.clip((rv - seam[0]) / (seam[1] - seam[0]), 0, 1)[..., None]
    return rs * (1 - wb) + rb * wb


def main():
    dataset, video, out = sys.argv[1:4]
    nfr = int(sys.argv[sys.argv.index('--frames') + 1]) if '--frames' in sys.argv else 4
    view = sys.argv[sys.argv.index('--view') + 1] if '--view' in sys.argv else 'cabinet'
    import frame_poses as fp
    man = json.load(open(os.path.join(ROOT, 'data', video, '..', 'manifest.json')))
    d = os.path.join(ROOT, 'data', video)
    _, GsF, vs = jl.load_G(os.path.join(d, man[video]['screen_lock']))
    LB, GbF, vb = jl.load_G(os.path.join(d, man[video]['button_lock']))
    Ws, _ = jl.estimate_parallax(GsF, GbF, vs & vb)
    fix = dict(np.load(os.path.join(d, 'edgefix.npz')))
    P = fp.poses(dataset, video)
    Pc = P[::3]
    prof, info = rl.calibrate([cv2.imread(p['item']['path']) for p in Pc], [p['G'] for p in Pc], [p['w'] for p in Pc],
                              GsF, Ws, vs)
    rc_all = rl.crop_radii(GsF, Ws, prof, vs)
    P = [P[k] for k in np.linspace(0, len(P) - 1, nfr).astype(int)]
    W = 480
    A, W, Hh = r3.view_matrix(r3.VIEWS[view], W)
    EF = EdgeFix(fix, view, W, Hh)
    R = rl.Relief(r3.VIEWS[view], W, prof)
    rows = []
    for p in P:
        it, f = p['item'], p['frame']
        fr = cv2.imread(it['path'])
        Hs = np.linalg.inv(p['G'])
        Hb = np.linalg.inv(jl.norm_G(D2 @ jl.norm_G(GbF[f])))
        a = cv2.warpPerspective(fr, A @ Hs, (W, Hh), flags=cv2.INTER_LANCZOS4)
        b = EF(two_layer(fr, Hs, Hb, A, W, Hh))
        mx, my = R.maps(p['G'], p['w'], rc_all[f])
        c = cv2.remap(fr, mx, my, cv2.INTER_LANCZOS4)
        tiles = []
        for img, name in ((a, 'A single plane'), (b, 'B render3 2-layer+edgecrop'), (c, 'C relief (height)')):
            img = np.clip(img, 0, 255).astype(np.uint8).copy()
            cv2.putText(img, f'{name}  f{f}', (8, 22), 0, 0.55, (255, 255, 255), 2)
            tiles.append(img)
        rows.append(np.hstack(tiles))
    cv2.imwrite(out, np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 90])
    print(f'{video}: 黑边 R_L {prof.r_lip:.3f} h_lip {prof.h_lip:.2f} 平移 {np.round(prof.offset, 3)} 余量 {prof.safety:.3f}，裁切半径 r_c 中位 {np.median(rc_all[vs]):.3f}（范围 {rc_all[vs].min():.3f}~{rc_all[vs].max():.3f}；'
          f'edgecrop 固定 {float(fix["r_c"]):.3f}）-> {out}')


if __name__ == '__main__':
    main()
