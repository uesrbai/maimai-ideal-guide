"""训练集帧（半分辨率 540x960）对应的屏幕单应与按键视差：取自 data/<素材>/ 的锁定（同一帧号，已核对一致），
视差 w 用 jointlock.estimate_parallax 由屏幕层/按键层锁定整段估计并平滑。坐标统一换算到 540 宽。"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'maimai_rectify'))
import numpy as np
import yolo_labels as yl
import jointlock as jl

ROOT = os.path.join(HERE, '..')
D2 = np.diag([0.5, 0.5, 1.0])


def poses(dataset, video):
    man = json.load(open(os.path.join(ROOT, 'data', 'manifest.json')))
    d = os.path.join(ROOT, 'data', video)
    _, Gs, vs = jl.load_G(os.path.join(d, man[video]['screen_lock']))
    _, Gb, vb = jl.load_G(os.path.join(d, man[video]['button_lock']))
    Ws, _ = jl.estimate_parallax(Gs, Gb, vs & vb)
    out = []
    for it in [i for i in yl.load(dataset) if i['video'] == video]:
        f = int(it['stem'].split('_')[-1])
        if not vs[f]:
            continue
        G = jl.norm_G(D2 @ jl.norm_G(Gs[f]))
        w = D2 @ Ws[f]                                  # 视差向量同样换到 540 宽
        out.append(dict(item=it, frame=f, G=G, w=w))
    return out
