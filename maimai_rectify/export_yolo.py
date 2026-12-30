"""Turn locked videos into a YOLO-pose training set (no hand labelling).

Two classes, 8 keypoints each, in the order of the 8 positions (22.5 + 45k
degrees clockwise from the top):
  0 inner_screen  box = the round display, keypoints = the 8 judgement-ring stars
  1 outer_keys    box = the key ring,      keypoints = the 8 buttons
Visibility: 2 = the point was actually found in that frame, 1 = position known
from the lock but covered (hand, effects).

usage: python export_yolo.py out_dir step clip_dir:screen_lock:button_lock [...]
"""
import os, sys, random
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
import render3 as r3

ANG = np.deg2rad(22.5 + 45 * np.arange(8))
STAR = np.stack([np.sin(ANG), -np.cos(ANG)], 1).astype(np.float32)
KEY = (1.33 * STAR).astype(np.float32)
CIRC = np.stack([np.sin(np.linspace(0, 2 * np.pi, 72)), -np.cos(np.linspace(0, 2 * np.pi, 72))], 1).astype(np.float32)
SCALE = 0.5                                      # images saved at half resolution


def to_src(Hc, pts):
    return cv2.perspectiveTransform(pts[None], np.linalg.inv(Hc))[0]


def label_line(cls, box_pts, kp, vis, w, h):
    x0, y0 = np.clip(box_pts.min(0), 0, [w, h]); x1, y1 = np.clip(box_pts.max(0), 0, [w, h])
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    s = f'{cls} {(x0+x1)/2/w:.6f} {(y0+y1)/2/h:.6f} {(x1-x0)/w:.6f} {(y1-y0)/h:.6f}'
    for (x, y), v in zip(kp, vis):
        inside = 0 <= x < w and 0 <= y < h
        s += f' {x/w:.6f} {y/h:.6f} {v if inside else 0}' if inside else ' 0 0 0'
    return s


def main():
    out, step = sys.argv[1], int(sys.argv[2])
    for sub in ('images/train', 'images/val', 'labels/train', 'labels/val'):
        os.makedirs(os.path.join(out, sub), exist_ok=True)
    random.seed(0)
    total = 0
    for spec in sys.argv[3:]:
        cdir, sl, bl = spec.split(':')
        S, B = np.load(os.path.join(cdir, sl)), np.load(os.path.join(cdir, bl))
        Hs, Hb, far, status = S['Hcan'], B['Hcan'], S['far'], S['status']
        sc_s = S['score_after'] if 'score_after' in S.files else S['score_before']
        name = os.path.basename(cdir.rstrip('/'))
        cap = cv2.VideoCapture(os.path.join(cdir, 'sdr.mp4'))
        n = len(Hs); i = 0; kept = 0
        while True:
            ok, fr = cap.read()
            if not ok or i >= n:
                break
            if i % step == 0 and far[i] == 0 and status[i] == 0:
                h, w = fr.shape[0] * SCALE, fr.shape[1] * SCALE
                img = cv2.resize(fr, (int(w), int(h)), interpolation=cv2.INTER_AREA)
                stars = to_src(Hs[i], STAR) * SCALE
                keys = to_src(Hb[i], KEY) * SCALE
                disp = to_src(Hs[i], 1.125 * CIRC) * SCALE
                ring = to_src(Hb[i], 1.62 * CIRC) * SCALE
                vs = np.where(sc_s[i] > 0.65, 2, 1)
                vk = np.full(8, 1)                    # buttons: position known; visibility not scored here
                lines = [l for l in (label_line(0, disp, stars, vs, w, h), label_line(1, ring, keys, vk, w, h)) if l]
                if lines:
                    split = 'val' if random.random() < 0.12 else 'train'
                    stem = f'{name}_{i:05d}'
                    cv2.imwrite(os.path.join(out, 'images', split, stem + '.jpg'), img, [cv2.IMWRITE_JPEG_QUALITY, 88])
                    open(os.path.join(out, 'labels', split, stem + '.txt'), 'w').write('\n'.join(lines) + '\n')
                    kept += 1
            i += 1
        print(f'{name}: {kept} images', flush=True)
        total += kept
    open(os.path.join(out, 'maimai.yaml'), 'w').write(f"""# YOLO pose dataset generated from locked videos
path: .
train: images/train
val: images/val
names:
  0: inner_screen
  1: outer_keys
kpt_shape: [8, 3]
# mirror left/right: position k (angle 22.5+45k clockwise from top) <-> 7-k
flip_idx: [7, 6, 5, 4, 3, 2, 1, 0]
""")
    open(os.path.join(out, 'README.txt'), 'w', encoding='utf-8').write(f"""舞萌 YOLO 关键点训练集（自动生成，共 {total} 张）

类别：0 内屏（框=圆形显示区，8 个关键点=判定环上的 8 颗星）
      1 外键（框=按键圈，8 个关键点=8 个按键）
关键点顺序：从正上方顺时针，22.5°+45°×k，k=0..7。可见性 2=该帧确实看到，1=被手挡住但位置已知。

训练（需要有显卡的电脑，pip install ultralytics）：
  yolo pose train data=maimai.yaml model=yolo11n-pose.pt imgsz=960 epochs=100
训练好的模型用来：新视频不用再手动标第一帧；换皮肤、换相机自动适应；丢失后自动重新定位。
素材越多越好：把更多锁好的视频加进来重新导出即可。
""")
    print(f'total {total} images')


if __name__ == '__main__':
    main()
