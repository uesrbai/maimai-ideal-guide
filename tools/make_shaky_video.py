"""合成“已知抖动量”的测试视频，用来校验 shake_metric.py（不需要原片）。

基准画面取训练集里一帧（放大到 1080x1920，再放大 ZOOM 倍留出晃动余量），每帧：
  - 屏幕区域（判定环半径 1.05 以内）换成训练集别的帧的屏幕内容（按各自的锁定单应对齐），模拟音符、特效、手
  - 一条深色“手臂”在屏幕下半部缓慢移动，模拟遮挡
  - 相机运动 = 慢速平移（保留的运动）+ 2~8 Hz 带通噪声抖动（平移 RMS = --jitter px，旋转同量级）
真值：在机台上取一组网格点，按同样的高频分离（σ=0.1 s）算出每帧共模高频位移，写进 gt.csv（px，1080 宽）。

usage: python tools/make_shaky_video.py DATASET_DIR out.mp4 gt.csv [--jitter 2.0] [--frames 300] [--pan 25] [--seed 0]
                                       [--lock lock.npz [--lock-noise 0.5]]
  --lock        同时写出“已知相机运动”的锁定文件（Hcan, status），可直接喂给 stabilize.py / render3.py
  --lock-noise  给锁定加逐帧随机误差（px，1080 宽，作用在判定环附近），模拟不完美的锁定
"""
import argparse, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'maimai_rectify'))
import cv2
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', 'maimai_rectify'))
import cvio  # noqa: F401  中文路径也能读写图片（Windows）
import numpy as np
import yolo_labels as yl
from shake_metric import gauss_smooth_1d

W, H, ZOOM, FPS = 1080, 1920, 1.12, 30000 / 1001


def bandpass_noise(n, lo, hi, rng):
    x = rng.standard_normal(n + 64)
    F = np.fft.rfft(x)
    f = np.fft.rfftfreq(n + 64, 1 / FPS)
    F[(f < lo) | (f > hi)] = 0
    y = np.fft.irfft(F, n + 64)[32:32 + n]
    return y / (y.std() + 1e-9)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dataset'); ap.add_argument('out'); ap.add_argument('gt')
    ap.add_argument('--jitter', type=float, default=2.0, help='抖动平移 RMS（px，1080 宽）')
    ap.add_argument('--frames', type=int, default=300)
    ap.add_argument('--pan', type=float, default=25.0, help='慢速平移幅度（px）')
    ap.add_argument('--video', default='IMG_5044')
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--lock')
    ap.add_argument('--lock-noise', type=float, default=0.0)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    items = sorted([i for i in yl.load(a.dataset) if i['video'] == a.video], key=lambda i: i['stem'])
    base = items[len(items) // 2]
    up = np.diag([W / 540, H / 960, 1.0])
    big = lambda it: cv2.resize(cv2.imread(it['path']), (W, H), interpolation=cv2.INTER_CUBIC)
    B = big(base)
    Hb = yl.hcan(base, 540, 960) @ np.linalg.inv(up)              # 基准帧：1080 像素 -> 规范
    # 屏幕遮罩（基准帧坐标）
    yy, xx = np.mgrid[0:H, 0:W]
    P = np.stack([xx.ravel(), yy.ravel(), np.ones(xx.size)], 1) @ Hb.T
    rr = np.hypot(P[:, 0] / P[:, 2], P[:, 1] / P[:, 2]).reshape(H, W)
    screen = cv2.GaussianBlur((rr < 1.05).astype(np.float32), (0, 0), 2)[..., None]
    c = cv2.perspectiveTransform(np.float32([[[0, 0]]]), np.linalg.inv(Hb))[0, 0]
    R1 = np.linalg.norm(cv2.perspectiveTransform(np.float32([[[1, 0]]]), np.linalg.inv(Hb))[0, 0] - c)

    n = a.frames
    t = np.arange(n) / FPS
    pan = np.stack([a.pan * np.sin(2 * np.pi * 0.13 * t), 0.6 * a.pan * np.sin(2 * np.pi * 0.09 * t + 1)], 1)
    jit = np.stack([bandpass_noise(n, 2, 8, rng), bandpass_noise(n, 2, 8, rng)], 1) * a.jitter / np.sqrt(2)
    rot = np.deg2rad(bandpass_noise(n, 2, 8, rng) * a.jitter * 0.03 + 0.3 * np.sin(2 * np.pi * 0.07 * t))

    grid = np.stack(np.meshgrid(np.linspace(150, W - 150, 7), np.linspace(300, H - 300, 11)), -1).reshape(-1, 2)
    traj = np.zeros((n, len(grid), 2))
    Hcan = np.zeros((n, 3, 3))
    p = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}',
                          '-r', '30000/1001', '-i', '-', '-c:v', 'libx264', '-crf', '16', '-pix_fmt', 'yuv420p', a.out],
                         stdin=subprocess.PIPE)
    for i in range(n):
        # 屏幕内容换成第 j 帧
        it = items[(i * 3) % len(items)]
        Hj = yl.hcan(it, 540, 960) @ np.linalg.inv(up)
        content = cv2.warpPerspective(big(it), np.linalg.inv(Hb) @ Hj, (W, H))
        F = (B * (1 - screen) + content * screen).astype(np.uint8)
        # 移动的“手臂”
        ax = c[0] + 1.3 * R1 * np.sin(2 * np.pi * 0.25 * t[i])
        cv2.ellipse(F, (int(ax), int(c[1] + 0.9 * R1)), (int(0.25 * R1), int(0.9 * R1)),
                    20 * np.sin(2 * np.pi * 0.25 * t[i]), 0, 360, (60, 45, 50), -1)
        # 相机运动：基准坐标 -> 输出坐标
        cs, sn = np.cos(rot[i]) * ZOOM, np.sin(rot[i]) * ZOOM
        M = np.array([[cs, -sn, 0], [sn, cs, 0]])
        M[:, 2] = np.array([W / 2, H / 2]) - M[:, :2] @ np.array([W / 2, H / 2]) + pan[i] + jit[i]
        out = cv2.warpAffine(F, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        p.stdin.write(out.tobytes())
        traj[i] = grid @ M[:, :2].T + M[:, 2]
        M3 = np.vstack([M, [0, 0, 1]])
        Hn = np.eye(3)
        if a.lock_noise > 0:                          # 规范坐标里的小平移误差：px / 判定环半径(px)
            Hn[:2, 2] = rng.standard_normal(2) * a.lock_noise / (R1 * ZOOM)
        Hcan[i] = Hn @ Hb @ np.linalg.inv(M3)
    p.stdin.close(); p.wait()
    if a.lock:
        np.savez(a.lock, Hcan=Hcan, status=np.zeros(n, int), far=np.zeros(n, int))
    # 真值：与 shake_metric 同样的高频分离
    sig = 0.1 * FPS
    hf = np.stack([traj[:, k] - gauss_smooth_1d(traj[:, k], sig) for k in range(len(grid))], 1).mean(1)
    gt = np.linalg.norm(hf, axis=1)
    np.savetxt(a.gt, np.column_stack([np.arange(n), gt, hf]), delimiter=',', fmt='%.4f',
               header='frame,jitter,dx,dy', comments='')
    e = int(np.ceil(2 * sig))
    g = gt[e:-e]
    print(f'{n} 帧 -> {a.out}；真值高频抖动 p50 {np.percentile(g,50):.2f} p95 {np.percentile(g,95):.2f} px')


if __name__ == '__main__':
    main()
