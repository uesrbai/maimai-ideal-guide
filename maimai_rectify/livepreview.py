"""处理时的实时画面（默认关闭）：在界面里打开“显示处理画面”后，各步骤约每秒存一张带标注的小图。

关闭时每秒只做一次“开关文件在不在”的检查，不画、不存，不影响处理速度；打开时每秒画一张 640 宽的小图。
流水线通过环境变量 MAIIG_LIVE_DIR 告诉各步骤往哪里存（work 目录）；开关文件是 work/preview.on，图是 work/preview.jpg。
多进程的步骤只让第一个进程画（wid 参数）。
"""
import os, time
import numpy as np

try:
    import cv2
except ImportError:      # pragma: no cover
    cv2 = None

DIR = os.environ.get('MAIIG_LIVE_DIR')
ANG = np.deg2rad(22.5 + 45 * np.arange(8))
U = np.stack([np.sin(ANG), -np.cos(ANG)], 1)
CIRC = np.float32([[np.sin(a), -np.cos(a)] for a in np.linspace(0, 2 * np.pi, 96)])
_state = dict(chk=0.0, on=False, last=0.0)


def flag_path(work):
    return os.path.join(work, 'preview.on')


def image_path(work):
    return os.path.join(work, 'preview.jpg')


def want(primary=True):
    """要不要画这一帧：开关打开、距离上次画超过 1 秒、而且是第一个进程。"""
    if not DIR or not primary:
        return False
    now = time.monotonic()
    if now - _state['chk'] > 1.0:
        _state['chk'] = now
        _state['on'] = os.path.exists(flag_path(DIR))
    return _state['on'] and now - _state['last'] > 1.0


def _poly(img, pts, color, closed=True, t=2):
    if pts is None or not np.all(np.isfinite(pts)) or np.abs(pts).max() > 1e5:
        return
    cv2.polylines(img, [np.round(pts).astype(np.int32)], closed, color, t, cv2.LINE_AA)


def draw_pose(img, H_inv, scale=1.0, keys_rho=1.33):
    """H_inv：规范坐标（判定环半径 = 1）-> 图像像素。画判定环（绿）、8 个判定点（黄）、按键圈（蓝）。"""
    def P(q):
        return cv2.perspectiveTransform(np.float32(q)[None] * scale, H_inv.astype(np.float32))[0]
    try:
        _poly(img, P(CIRC), (80, 220, 80))
        _poly(img, P(CIRC * keys_rho), (255, 170, 60), t=1)
        for p in P(U):
            if np.all(np.isfinite(p)):
                cv2.circle(img, (int(p[0]), int(p[1])), 6, (0, 215, 255), 2, cv2.LINE_AA)
        for p in P(U * keys_rho):
            if np.all(np.isfinite(p)):
                cv2.drawMarker(img, (int(p[0]), int(p[1])), (255, 170, 60), cv2.MARKER_CROSS, 14, 2)
    except Exception:
        pass
    return img


def save(img, text=''):
    """缩到 640 宽、写上文字，原子地存成 work/preview.jpg。"""
    if not DIR or img is None:
        return
    try:
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        h, w = img.shape[:2]
        s = 640 / max(w, h)
        if s < 1:
            img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
        else:
            img = img.copy()
        if text:
            cv2.rectangle(img, (0, 0), (img.shape[1], 26), (0, 0, 0), -1)
            cv2.putText(img, text, (8, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
        ok, buf = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            tmp = image_path(DIR) + f'.{os.getpid()}.tmp'
            buf.tofile(tmp)
            os.replace(tmp, image_path(DIR))
        _state['last'] = time.monotonic()
    except Exception:
        pass
