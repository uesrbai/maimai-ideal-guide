"""让 cv2.imread / cv2.imwrite 支持中文等非 ASCII 路径（Windows 上原版会悄悄失败：读回 None、写返回 False 且不报错）。

导入一次即生效（替换 cv2 模块里的这两个函数）：
    import cv2
    import cvio  # noqa: F401
做法：图片先在内存里编码 / 解码（cv2.imencode / imdecode），文件本身用 numpy 读写（Python 的文件接口支持任何路径）。
写失败（扩展名不认识、目录不存在、磁盘满）直接抛出 IOError，不再假装成功。
"""
import os
import cv2
import numpy as np

_orig_imread = getattr(cv2, '_maiig_orig_imread', cv2.imread)
_orig_imwrite = getattr(cv2, '_maiig_orig_imwrite', cv2.imwrite)


def imread(path, flags=cv2.IMREAD_COLOR):
    try:
        data = np.fromfile(os.fspath(path), dtype=np.uint8)
    except (OSError, ValueError):
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, flags)


def imwrite(path, img, params=None):
    path = os.fspath(path)
    ext = os.path.splitext(path)[1] or '.png'
    ok, buf = cv2.imencode(ext, img, [] if params is None else list(params))
    if not ok:
        raise IOError(f'图片编码失败（{ext}）：{path}')
    try:
        buf.tofile(path)
    except OSError as e:
        raise IOError(f'图片写不进去：{path}（{e}）') from e
    return True


if not getattr(cv2, '_maiig_cvio', False):
    cv2._maiig_orig_imread, cv2._maiig_orig_imwrite = _orig_imread, _orig_imwrite
    cv2.imread, cv2.imwrite = imread, imwrite
    cv2._maiig_cvio = True
