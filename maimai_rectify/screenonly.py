"""没拍到外圈按键（只拍了中间屏幕）时，按键层相关的步骤改成只用内屏和判定点。

  python screenonly.py <work 目录> <步骤> -- <原来的命令…>

看屏幕层锁定（lockS.npz）里每帧找到的按键数：平均不到 BTN_MIN 个，就认为画面里没有外圈按键，
按键层锁定 / 键环偏心 / 视差 / 联合锁定都不跑（硬找按键只会锁错），直接沿用屏幕层的结果（两层相同、没有视差）；
否则原样执行原来的命令。设 MAIIG_SCREEN_ONLY=1 强制只用内屏，=0 强制照常。
"""
import os, shutil, subprocess, sys
import numpy as np

BTN_MIN = 1.5
OUTPUTS = {'lockB': [('lockS.npz', 'lockB.npz')], 'ringfix': [('lockB.npz', 'lockBr.npz')],
           'fuse': [('lockS.npz', 'lockSf.npz'), ('lockS.npz', 'lockBf.npz')],
           'joint': [('lockSf.npz', 'lockJ.npz'), ('lockSf.npz', 'lockJB.npz')]}


KEY_RHO = 1.33
ANG = np.deg2rad(22.5 + 45 * np.arange(8))
KEYS = np.stack([np.sin(ANG), -np.cos(ANG)], 1) * KEY_RHO


def keys_in_view(work, d):
    """每帧 8 个按键的位置有几成落在画面里（几何判断，不靠按键检测：检测在画面外也会误报）。返回中位数。"""
    import cv2
    cap = cv2.VideoCapture(os.path.join(work, 'sdr.mp4'))
    w, h = cap.get(cv2.CAP_PROP_FRAME_WIDTH), cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
    if not w or not h:
        return None
    fr = []
    for H in d['Hcan'][::5]:
        if not np.all(np.isfinite(H)):
            continue
        p = cv2.perspectiveTransform(KEYS[None].astype(np.float32), np.linalg.inv(H).astype(np.float32))[0]
        m = 0.04 * min(w, h)
        fr.append(np.mean((p[:, 0] > m) & (p[:, 0] < w - m) & (p[:, 1] > m) & (p[:, 1] < h - m)))
    return float(np.median(fr)) if fr else None


def screen_only(work):
    """返回 (是否只用内屏, 说明)。"""
    force = os.environ.get('MAIIG_SCREEN_ONLY')
    if force in ('0', '1'):
        return force == '1', 'MAIIG_SCREEN_ONLY=' + force
    try:
        d = np.load(os.path.join(work, 'lockS.npz'))
    except Exception:
        return False, None
    inside = keys_in_view(work, d)
    if inside is not None and inside < 0.5:
        return True, f'按键位置只有 {inside:.0%} 在画面里'
    if 'nbtn' in d.files:
        nb = d['nbtn']; live = d['live'] if 'live' in d.files else np.ones(len(nb), bool)
        m = float(nb[live].mean()) if live.any() else 0.0
        if m < BTN_MIN:
            return True, f'平均每帧只找到 {m:.1f}/8 个按键'
    return False, None


def main():
    work, step = sys.argv[1], sys.argv[2]
    cmd = sys.argv[sys.argv.index('--') + 1:]
    yes, why = screen_only(work)
    if not yes:
        return subprocess.call(cmd)
    if step == 'lockB':
        print(f'没拍到外圈按键（{why}）：只用内屏和判定点定位，按键层沿用屏幕层', flush=True)
    for src, dst in OUTPUTS[step]:
        shutil.copyfile(os.path.join(work, src), os.path.join(work, dst))
        print(f'{dst} = {src}（只用内屏）', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
