"""评估自动初始化 + 精校准（不需要视频，用 YOLO 训练集的帧和锁定标注）。

留一法：每段素材测试时，径向剖面资产只用另外两段生成（calibrate 不用任何资产）。
  1. 单帧粗定位：粗定位结果在规范坐标下的误差（滚转、尺度、中心偏移），统计“落在可收敛范围内”的比例。
  2. 整段挑参考帧：把该段所有标注帧按帧号当作抽样帧，跑共识选择，看选出的那帧的粗定位误差。
  3. 端到端模拟：跟踪会把参考帧的粗定位误差 Δ 原样带到每一帧（规范坐标 = Δ·真值），
     用这些帧做中位图跑 calibrate，最后量 8 个判定点相对锁定结果的误差（换算到 1080 宽像素）。

usage: python tools/eval_autoinit.py DATASET_DIR [--step 4]
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'maimai_rectify'))
import cv2
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', 'maimai_rectify'))
import cvio  # noqa: F401  中文路径也能读写图片（Windows）
import numpy as np
import yolo_labels as yl
import autoinit as ai
import calibrate as cb
from build_assets import build_profile

VIDEOS = ('IMG_5980', 'IMG_4861', 'IMG_5044')


def canon_error(Hc, Hgt):
    """粗定位相对真值的误差：Δ = Hc·Hgt⁻¹（规范 -> 规范）。返回 (滚转°, 尺度, 中心偏移)。"""
    Dl = Hc @ np.linalg.inv(Hgt)
    p = cv2.perspectiveTransform(ai.STAR[None], Dl)[0]
    ang = np.degrees(np.arctan2(p[:, 0], -p[:, 1])) - np.degrees(ai.ANG)
    ang = (ang + 180) % 360 - 180
    return float(np.median(ang)), float(np.median(np.linalg.norm(p, axis=1))), float(np.linalg.norm(p.mean(0))), Dl


def in_basin(roll, scale, off):
    return abs(roll) < 20 and abs(scale - 1) < 0.15 and off < 0.25


def main():
    root = sys.argv[1]
    step = int(sys.argv[sys.argv.index('--step') + 1]) if '--step' in sys.argv else 4
    items = yl.load(root)
    for v in VIDEOS:
        ai._PROF = build_profile([i for i in items if i['video'] != v])     # 留一法
        test = sorted([i for i in items if i['video'] == v], key=lambda i: i['stem'])
        t0 = time.time()
        hyps, basin, gts, imgs = [], [], {}, {}
        for it in test[::step]:
            img = cv2.imread(it['path'])
            h, w = img.shape[:2]
            Hgt = yl.hcan(it, w, h)
            c = ai.detect(img)
            if not c:
                basin.append(False)
                continue
            roll, sc, off, _ = canon_error(c[0]['Hc'], Hgt)
            basin.append(in_basin(roll, sc, off))
            hyps.append((it['stem'], c[0]))
            gts[it['stem']] = Hgt
        dt = (time.time() - t0) / len(test[::step])
        print(f'{v}: 单帧粗定位 {len(basin)} 帧，落在可收敛范围 {np.mean(basin):.0%}（{dt:.1f}s/帧）', flush=True)
        b = ai.choose_reference(hyps, window=max(3, len(hyps) // 5))
        stem, h, sup = b
        roll, sc, off, Dl = canon_error(h['Hc'], gts[stem])
        print(f'   挑中参考帧 {stem}（{sup}/{len(hyps)} 支持）：滚转误差 {roll:+.1f}°，尺度 {sc:.3f}，'
              f'中心偏 {off:.3f} 环半径 -> {"可收敛" if in_basin(roll, sc, off) else "超出范围"}', flush=True)
        # 端到端模拟：所有帧带同一个 Δ
        sub = test[::max(1, len(test) // 80)]
        grays = [cv2.cvtColor(cv2.imread(i['path']), cv2.COLOR_BGR2GRAY) for i in sub]
        Hs = [Dl @ yl.hcan(i, g.shape[1], g.shape[0]) for i, g in zip(sub, grays)]
        st, va = [], []
        for g, H in zip(grays, Hs):
            st.append(cv2.warpPerspective(g, cb.A @ H, (cb.S, cb.S)).astype(np.float32))
            va.append(cv2.warpPerspective(np.ones_like(g), cb.A @ H, (cb.S, cb.S), flags=cv2.INTER_NEAREST) > 0)
        t1 = time.time()
        C, info, _ = cb.calibrate_views(cb.stack_views(np.array(st), np.array(va)))
        for name, X in (('校准前', np.eye(3)), ('校准后', C)):
            if X is None:
                print(f'   {name}: 校准失败 {info.get("reason")}')
                continue
            errs = []
            for i, g, H in zip(sub, grays, Hs):
                p = cv2.perspectiveTransform(ai.STAR[None], np.linalg.inv(X @ H))[0]
                gt = i['stars'][:, :2] * [g.shape[1], g.shape[0]]
                errs.append(np.abs(p - gt).max() * 1080 / g.shape[1])
            errs = np.array(errs)
            extra = f'（{time.time()-t1:.0f}s，质量 {info["quality"]:.2f}）' if name == '校准后' else ''
            print(f'   {name}: 8 点最大误差 中位 {np.median(errs):.1f}px  p90 {np.percentile(errs, 90):.1f}px（1080 宽）{extra}', flush=True)


if __name__ == '__main__':
    main()
