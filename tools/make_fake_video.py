"""把 YOLO 训练集里某段素材的帧按帧号拼成一段伪视频（放大回 1080x1920），附带每帧 8 个判定点的真值。
没有原片时，用来端到端跑 track.py auto -> calibrate.py 并和锁定结果比对。

usage: python tools/make_fake_video.py DATASET_DIR IMG_5044 out.mp4 out_gt.npy
"""
import os, sys, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', 'maimai_rectify'))
import cvio  # noqa: F401  中文路径也能读写图片（Windows）
import numpy as np
import yolo_labels as yl

root, video, out, gt_out = sys.argv[1:5]
items = sorted([i for i in yl.load(root) if i['video'] == video], key=lambda i: i['stem'])
W, H = 1080, 1920
p = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}',
                      '-r', '30000/1001', '-i', '-', '-c:v', 'libx264', '-crf', '16', '-pix_fmt', 'yuv420p', out],
                     stdin=subprocess.PIPE)
gt = []
for it in items:
    im = cv2.resize(cv2.imread(it['path']), (W, H), interpolation=cv2.INTER_CUBIC)
    p.stdin.write(im.tobytes())
    gt.append(it['stars'][:, :2] * [W, H])
p.stdin.close()
p.wait()
np.save(gt_out, np.array(gt))
print(f'{len(gt)} 帧 -> {out}')
