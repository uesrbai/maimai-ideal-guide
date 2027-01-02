"""由完整流程的输出目录自动生成 mvnet 训练片段。

每个样本：T 张帧（当前帧、前 STRIDE 帧、前 2*STRIDE 帧…），等比缩放补边到 IN×IN，存一个 .npz（uint8，省空间），
标注来自锁定结果：
  pts[16,2]   当前帧里 16 个点（IN×IN 坐标；判定点用屏幕层 lockJ，按键点用按键层 lockJB，含视差）
  inframe[16] 点在画面里
  vis[16]     判定点：锁定时这个点的检测分数 > 0.65（看得到）；按键：不知道（-1，不算可见度损失）
  scene       0 打歌中（锁定看到 >= 3 个判定点）/ 1 看不到判定环（选歌、结算、挡住）/ 2 没定位到机台
  keys_view   8 个按键位置有几成在画面里
  quality     这帧的锁定是否可靠（>= 6 个点、跟踪到、和前后连得上）

  python -m maimai_rectify.mvnet.data 输出目录 运行目录1 [运行目录2 …] [--step 3]
"""
import argparse, json, os, sys
import numpy as np
import cv2

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from mvnet import IN, T, STRIDE, NPT   # noqa: E402

ANG = np.deg2rad(22.5 + 45 * np.arange(8))
U = np.stack([np.sin(ANG), -np.cos(ANG)], 1)
DOTS, KEYS = U * 1.0, U * 1.33


def letterbox(w, h, n=IN):
    s = n / max(w, h)
    return np.array([[s, 0, (n - w * s) / 2], [0, s, (n - h * s) / 2], [0, 0, 1]], np.float64)


def warp_in(fr, M, n=IN):
    return cv2.warpAffine(fr, M[:2], (n, n), flags=cv2.INTER_AREA, borderValue=(0, 0, 0))


def proj(Hcan, P):
    return cv2.perspectiveTransform(P[None].astype(np.float64), np.linalg.inv(Hcan))[0]


def labels_for(i, S, B, w, h, M):
    st, used = S['status'], S['used']
    if not np.all(np.isfinite(S['Hcan'][i])):
        return None
    d, k = proj(S['Hcan'][i], DOTS), proj(B['Hcan'][i], KEYS)
    P = np.vstack([d, k])
    inframe = (P[:, 0] >= 0) & (P[:, 0] < w) & (P[:, 1] >= 0) & (P[:, 1] < h)
    Pin = cv2.transform(P[None], M[:2])[0]
    sc = S['score_after'][i] if 'score_after' in S.files else np.ones(8)
    vis = np.concatenate([(sc > 0.65).astype(np.int8), -np.ones(8, np.int8)])
    vis[~inframe] = 0
    scene = 0 if used[i] >= 3 else (1 if st[i] <= 1 else 2)
    prev_ok = i > 0 and np.all(np.isfinite(S['Hcan'][i - 1]))
    jump = np.max(np.linalg.norm(proj(S['Hcan'][i - 1], DOTS) - d, axis=1)) if prev_ok else 99
    size = np.linalg.norm(d[0] - d[4]) / 2 or 1
    quality = int(st[i] == 0 and used[i] >= 6 and jump / size < 0.03)
    return dict(pts=Pin.astype(np.float32), inframe=inframe.astype(np.int8), vis=vis, scene=scene,
                keys_view=np.float32(inframe[8:].mean()), quality=quality)


def from_run(run_dir, out_dir, step=3, log=print):
    w_ = os.path.join(run_dir, 'work')
    S, B = np.load(os.path.join(w_, 'lockJ.npz')), np.load(os.path.join(w_, 'lockJB.npz'))
    cap = cv2.VideoCapture(os.path.join(w_, 'sdr.mp4'))
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    M = letterbox(w, h)
    name = os.path.basename(os.path.abspath(run_dir).rstrip('/'))
    buf, rows, n = [], [], len(S['status'])
    need = (T - 1) * STRIDE
    for i in range(n):
        ok, fr = cap.read()
        if not ok:
            break
        buf.append(warp_in(fr, M))
        if len(buf) > need + 1:
            buf.pop(0)
        if i < need or i % step:
            continue
        lab = labels_for(i, S, B, w, h, M)
        if lab is None:
            continue
        clip = np.stack([buf[-1 - j * STRIDE] for j in range(T)])        # [T, IN, IN, 3]，0 = 当前帧
        f = os.path.join(out_dir, f'{name}_{i:06d}.npz')
        np.savez_compressed(f, clip=clip, **lab)
        rows.append(dict(file=os.path.basename(f), src=name, frame=i, scene=int(lab['scene']), quality=int(lab['quality'])))
    log(f'  {name}: {len(rows)} 个片段')
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('out'); ap.add_argument('runs', nargs='+'); ap.add_argument('--step', type=int, default=3)
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    rows = []
    for r in a.runs:
        rows += from_run(r, a.out, a.step)
    with open(os.path.join(a.out, 'index.jsonl'), 'a', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print(f'共 {len(rows)} 个片段 -> {a.out}')


if __name__ == '__main__':
    main()
