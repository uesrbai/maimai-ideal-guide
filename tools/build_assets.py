"""用已锁定的帧（YOLO 训练集标注）生成 autoinit / calibrate 用的两个小资产：

  maimai_rectify/assets/cabinet_template.png  规范坐标下的机台正面灰度中位图（480x480，覆盖 ±2.4 环半径）
  maimai_rectify/assets/radial_profile.npy    屏幕中心向外的径向亮度剖面（对数半径网格，三段平均）

usage: python tools/build_assets.py DATASET_DIR [--exclude IMG_xxxx]
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'maimai_rectify'))
import cv2
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', 'maimai_rectify'))
import cvio  # noqa: F401  中文路径也能读写图片（Windows）
import numpy as np
import yolo_labels as yl
import autoinit as ai

S, EXT = 480, 2.4
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'maimai_rectify', 'assets')


def build_template(items, per_video=60):
    A = ai.view_A(S, EXT)
    meds = []
    for v in sorted({i['video'] for i in items}):
        sub = [i for i in items if i['video'] == v]
        sub = sub[::max(1, len(sub) // per_video)]
        st = []
        for it in sub:
            g = cv2.imread(it['path'], cv2.IMREAD_GRAYSCALE)
            H = yl.hcan(it, g.shape[1], g.shape[0])
            w = cv2.warpPerspective(g, A @ H, (S, S)).astype(np.float32)
            va = cv2.warpPerspective(np.ones_like(g), A @ H, (S, S), flags=cv2.INTER_NEAREST) > 0
            st.append(np.where(va, w, np.nan))
        with np.errstate(all='ignore'):
            m = np.nanmedian(np.array(st), 0)
        m *= 128 / np.nanmedian(m)
        meds.append(m)
    with np.errstate(all='ignore'):
        t = np.nanmedian(np.array(meds), 0)
    t = np.where(np.isfinite(t), t, np.nanmedian(t))
    return np.clip(t, 0, 255).astype(np.uint8)


def build_profile(items, per_video=40):
    profs = []
    for v in sorted({i['video'] for i in items}):
        sub = [i for i in items if i['video'] == v]
        L = []
        for it in sub[::max(1, len(sub) // per_video)]:
            g = cv2.imread(it['path'], cv2.IMREAD_GRAYSCALE).astype(np.float32)
            g = cv2.GaussianBlur(g, (0, 0), 1.5)
            L.append(ai.radial_profile(g, yl.hcan(it, g.shape[1], g.shape[0]), ai.PROF_R)[0])
        with np.errstate(all='ignore'):
            p = np.nanmedian(np.array(L), 0)
        profs.append((p - np.nanmean(p)) / np.nanstd(p))
    return np.mean(profs, 0).astype(np.float32)


if __name__ == '__main__':
    items = yl.load(sys.argv[1])
    if '--exclude' in sys.argv:
        ex = sys.argv[sys.argv.index('--exclude') + 1]
        items = [i for i in items if i['video'] != ex]
    os.makedirs(OUT, exist_ok=True)
    cv2.imwrite(os.path.join(OUT, 'cabinet_template.png'), build_template(items))
    np.save(os.path.join(OUT, 'radial_profile.npy'), build_profile(items))
    print('wrote', OUT)
