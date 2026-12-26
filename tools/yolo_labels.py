"""读 YOLO 训练集的标注：每张图的 8 个判定点（内屏类）和 8 个按键，换成规范坐标单应。"""
import glob, os
import cv2
import numpy as np

ANG = np.deg2rad(22.5 + 45 * np.arange(8))
STAR = np.stack([np.sin(ANG), -np.cos(ANG)], 1).astype(np.float32)


def video_of(stem):
    for v in ('IMG_4861', 'IMG_5044'):
        if v in stem:
            return v
    return 'IMG_5980'


def load(root):
    items = []
    for f in sorted(glob.glob(os.path.join(root, 'images', '*', '*.jpg'))):
        stem = os.path.basename(f)[:-4]
        lab = f.replace(os.sep + 'images' + os.sep, os.sep + 'labels' + os.sep)[:-4] + '.txt'
        stars = keys = None
        for L in open(lab):
            v = np.array(L.split(), float)
            kp = v[5:].reshape(8, 3)
            if int(v[0]) == 0:
                stars = kp
            else:
                keys = kp
        if stars is None:
            continue
        items.append(dict(path=f, stem=stem, video=video_of(stem), split=f.split(os.sep)[-2],
                          stars=stars, keys=keys))
    return items


def hcan(item, w, h):
    """图像像素 -> 规范坐标 的单应（用标注里位置已知的判定点）。"""
    kp = item['stars']
    ok = kp[:, 2] > 0
    if ok.sum() < 4:
        return None
    src = (kp[ok, :2] * [w, h]).astype(np.float32)
    H, _ = cv2.findHomography(src, STAR[ok], 0)
    return H
