"""360-degree (equirectangular) input support.

Workflow for 360 footage (e.g. Insta360 X series exported as equirectangular):
  1. prep:   python equirect.py prep in360.mp4 persp.mp4 --yaw Y --pitch P [--fov 110 --size 1080x1920]
             renders a fixed virtual camera that looks at the cabinet; the usual
             pipeline (track.py, rescue.py, dotlock.py, relocalize.py) runs on persp.mp4.
  2. render: python equirect.py render in360.mp4 persp.json lock.npz out_dir [view] [width]
             every output pixel goes canonical plane -> virtual-camera pixel ->
             ray -> sphere, so nothing is ever outside the picture: the reference
             workflow's "turn the virtual camera" done per frame, automatically.
  3. test:   python equirect.py selftest frame.png   (round trip through a synthetic sphere)

Conventions: camera x right, y down, z forward; equirectangular u = longitude
(-pi..pi left to right), v = latitude (+pi/2 at the top).
"""
import os, sys, json, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np


def rot_ypr(yaw, pitch, roll):
    """World->camera rotation for a camera turned by yaw (right +), pitch (up +), roll, in degrees."""
    y, p, r = np.deg2rad([yaw, pitch, roll])
    Ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    Rx = np.array([[1, 0, 0], [0, np.cos(p), np.sin(p)], [0, -np.sin(p), np.cos(p)]])
    Rz = np.array([[np.cos(r), -np.sin(r), 0], [np.sin(r), np.cos(r), 0], [0, 0, 1]])
    return (Ry @ Rx @ Rz).T                      # camera->world is Ry Rx Rz


def K_fov(w, h, fov_w_deg):
    f = (w / 2) / np.tan(np.deg2rad(fov_w_deg) / 2)
    return np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1.0]])


def rays_to_equirect(d, eq_w, eq_h):
    lon = np.arctan2(d[..., 0], d[..., 2])
    lat = np.arcsin(np.clip(-d[..., 1] / np.linalg.norm(d, axis=-1), -1, 1))
    u = (lon / (2 * np.pi) + 0.5) * eq_w - 0.5
    v = (0.5 - lat / np.pi) * eq_h - 0.5
    return u.astype(np.float32), v.astype(np.float32)


def persp_maps(eq_w, eq_h, w, h, K, R):
    """remap() maps that render a pinhole view (K, R world->camera) from an equirect frame."""
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float64)
    pc = np.stack([xs, ys, np.ones_like(xs)], -1) @ np.linalg.inv(K).T
    return rays_to_equirect(pc @ R, eq_w, eq_h)          # world ray = R^T pc  (row form: pc @ R)


def sphere_maps(eq_w, eq_h, W, Hh, M_out_to_persp, K, R):
    """remap() maps for an output view: output px -> virtual-camera px (homography) -> ray -> sphere.
    Pixels whose plane point lies behind the virtual camera are marked invalid (-1)."""
    ys, xs = np.mgrid[0:Hh, 0:W].astype(np.float64)
    q = np.stack([xs, ys, np.ones_like(xs)], -1) @ M_out_to_persp.T
    ok = q[..., 2] > 0
    pc = q @ np.linalg.inv(K).T                          # homogeneous persp px -> camera ray (scale free)
    pc = np.where(ok[..., None], pc, -pc)
    u, v = rays_to_equirect(pc @ R, eq_w, eq_h)
    u[~ok] = -1; v[~ok] = -1
    return u, v


def equirect_from_persp(img, K, R, eq_w, eq_h):
    """Synthetic sphere for tests: paint a pinhole image onto an equirect canvas."""
    vs, us = np.mgrid[0:eq_h, 0:eq_w].astype(np.float64)
    lon = ((us + 0.5) / eq_w - 0.5) * 2 * np.pi
    lat = (0.5 - (vs + 0.5) / eq_h) * np.pi
    dw = np.stack([np.cos(lat) * np.sin(lon), -np.sin(lat), np.cos(lat) * np.cos(lon)], -1)
    dc = dw @ R.T
    front = dc[..., 2] > 1e-6
    p = dc @ K.T
    x = np.where(front, p[..., 0] / p[..., 2], -1).astype(np.float32)
    y = np.where(front, p[..., 1] / p[..., 2], -1).astype(np.float32)
    return cv2.remap(img, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)


def cmd_prep(a):
    src, dst = a[0], a[1]
    opt = dict(zip(a[2::2], a[3::2]))
    yaw, pitch, roll = float(opt.get('--yaw', 0)), float(opt.get('--pitch', 0)), float(opt.get('--roll', 0))
    fov = float(opt.get('--fov', 110))
    w, h = map(int, opt.get('--size', '1080x1920').split('x'))
    cap = cv2.VideoCapture(src)
    eq_w, eq_h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    K, R = K_fov(w, h, fov), rot_ypr(yaw, pitch, roll)
    mx, my = persp_maps(eq_w, eq_h, w, h, K, R)
    enc = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{w}x{h}',
                            '-r', f'{fps}', '-i', '-', '-i', src, '-map', '0:v', '-map', '1:a?', '-c:v', 'libx264',
                            '-preset', 'ultrafast', '-crf', '14', '-pix_fmt', 'yuv420p', '-c:a', 'copy', dst],
                           stdin=subprocess.PIPE)
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        enc.stdin.write(cv2.remap(fr, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP).tobytes())
    enc.stdin.close(); enc.wait()
    json.dump({'K': K.tolist(), 'R': R.tolist(), 'eq_w': eq_w, 'eq_h': eq_h, 'w': w, 'h': h,
               'yaw': yaw, 'pitch': pitch, 'roll': roll, 'fov': fov},
              open(os.path.splitext(dst)[0] + '.json', 'w'), indent=1)
    print('wrote', dst, 'and its camera file')


def cmd_render(a):
    import render3 as r3
    src, pj, lock, out_dir = a[:4]
    view = a[4] if len(a) > 4 else 'buttons'
    W = int(a[5]) if len(a) > 5 else 720
    P = json.load(open(pj))
    K, R = np.array(P['K']), np.array(P['R'])
    L = np.load(lock)
    Hc, far = L['Hcan'], L['far']
    A, W, Hh = r3.view_matrix(r3.VIEWS[view], W)
    os.makedirs(out_dir, exist_ok=True)
    cap = cv2.VideoCapture(src)
    fps = cap.get(cv2.CAP_PROP_FPS)
    enc = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{Hh}',
                            '-r', f'{fps}', '-i', '-', '-i', src, '-map', '0:v', '-map', '1:a?', '-c:v', 'libx264',
                            '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
                            os.path.join(out_dir, 'rectified.mp4')], stdin=subprocess.PIPE)
    last = None
    for i in range(len(Hc)):
        ok, fr = cap.read()
        if not ok:
            break
        if far[i] <= r3.HOLD_MAX:
            last = np.linalg.inv(A @ Hc[i])                  # output px -> virtual-camera px
        if last is None:
            enc.stdin.write(np.zeros((Hh, W, 3), np.uint8).tobytes()); continue
        mx, my = sphere_maps(P['eq_w'], P['eq_h'], W, Hh, last, K, R)
        enc.stdin.write(cv2.remap(fr, mx, my, cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_WRAP).tobytes())
    enc.stdin.close(); enc.wait()
    print('wrote', os.path.join(out_dir, 'rectified.mp4'))


def cmd_selftest(a):
    img = cv2.imread(a[0])
    h, w = img.shape[:2]
    K = K_fov(w, h, 65.0)
    R = rot_ypr(25, -10, 3)
    eq_w, eq_h = 4096, 2048
    eq = equirect_from_persp(img, K, R, eq_w, eq_h)
    mx, my = persp_maps(eq_w, eq_h, w, h, K, R)
    back = cv2.remap(eq, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
    m = np.zeros((h, w), bool); m[8:-8, 8:-8] = True
    err = np.abs(back.astype(float) - img.astype(float))[m]
    psnr = 10 * np.log10(255 ** 2 / np.mean(err ** 2))
    # a homography in the virtual camera must equal sampling the same rays on the sphere
    H = np.array([[0.9, 0.05, 40], [-0.03, 1.1, -25], [1e-5, 2e-5, 1]])
    direct = cv2.warpPerspective(img, np.linalg.inv(H), (w, h))      # out px -> src px via H
    sx, sy = sphere_maps(eq_w, eq_h, w, h, H, K, R)
    via = cv2.remap(eq, sx, sy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
    inside = cv2.warpPerspective(np.full((h, w), 255, np.uint8), np.linalg.inv(H), (w, h)) == 255
    inside = cv2.erode(inside.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
    e2 = np.abs(via.astype(float) - direct.astype(float))[inside]
    psnr2 = 10 * np.log10(255 ** 2 / np.mean(e2 ** 2))
    cv2.imwrite(os.path.splitext(a[0])[0] + '_equirect.jpg', cv2.resize(eq, (1024, 512)))
    print(f'round trip pinhole -> sphere -> pinhole: PSNR {psnr:.1f} dB')
    print(f'homography vs sphere sampling of the same view: PSNR {psnr2:.1f} dB')


if __name__ == '__main__':
    {'prep': cmd_prep, 'render': cmd_render, 'selftest': cmd_selftest}[sys.argv[1]](sys.argv[2:])
