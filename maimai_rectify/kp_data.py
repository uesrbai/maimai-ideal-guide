"""关键点模型的训练数据：把已有的锁定结果变成“图 + 16 个点”（不用手标）。

来源：
  yolo  —— YOLO 训练集（半分辨率帧），屏幕单应和按键视差取自仓库 data/ 的锁定（tools/frame_poses.py），
           按键点用按键层（有视差），不用训练集里不含视差的按键标注
  video —— 已经跑完 maiig run 的输出目录：work/sdr.mp4 + work/lockJ.npz（屏幕层）+ work/lockJB.npz（按键层）
  marks —— 用户在画面框定位器里标的判定点（有的话覆盖对应帧，权重更高）

输出目录：images/*.jpg（最长边 960）+ labels.jsonl，每行 {img, src, pts[16][2], vis[16], w}
  pts 是该 jpg 的像素坐标；vis：1 = 在画面内（含被手挡住的，位置由锁定给出），0 = 出画；w：样本权重

  python kp_data.py out_dir --yolo DATASET_DIR [--video OUT_DIR[:step]] ...
"""
import argparse, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cv2
import numpy as np
import jointlock as jl

MAX_SIDE = 960


def _save(out_dir, name, img, pts, src, w=1.0):
    h, wd = img.shape[:2]
    s = min(1.0, MAX_SIDE / max(h, wd))
    if s < 1:
        img = cv2.resize(img, (int(round(wd * s)), int(round(h * s))), interpolation=cv2.INTER_AREA)
        pts = pts * s
    h, wd = img.shape[:2]
    vis = [int(np.isfinite(p).all() and 0 <= p[0] < wd and 0 <= p[1] < h) for p in pts]
    p = os.path.join(out_dir, 'images', name + '.jpg')
    cv2.imwrite(p, img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return dict(img=os.path.relpath(p, out_dir), src=src, pts=np.nan_to_num(pts, nan=-1).round(2).tolist(), vis=vis, w=w)


def points_from_lock(Hs, Hb):
    """屏幕层 / 按键层的 Hcan（原图像素 -> 规范） -> 16 个点（原图像素）。"""
    d = cv2.perspectiveTransform(jl.DOTS[None].astype(np.float64), np.linalg.inv(Hs))[0]
    k = cv2.perspectiveTransform(jl.KEYS[None].astype(np.float64), np.linalg.inv(Hb))[0]
    return np.vstack([d, k])


def from_yolo(dataset, out_dir, log=print):
    sys.path.insert(0, os.path.join(HERE, '..', 'tools'))
    import frame_poses as fp
    rows = []
    for v in ('IMG_5980', 'IMG_4861', 'IMG_5044'):
        try:
            P = fp.poses(dataset, v)
        except Exception as e:
            log(f'  {v}: 跳过（{e}）')
            continue
        for p in P:
            img = cv2.imread(p['item']['path'])
            G, w = p['G'], p['w']
            d = jl.proj(G, jl.DOTS)
            k = jl.proj(jl.layer_G(G, w), jl.KEYS)
            rows.append(_save(out_dir, f'yolo_{p["item"]["stem"]}', img, np.vstack([d, k]), f'yolo:{v}'))
        log(f'  {v}: {len(P)} 帧')
    return rows


def from_video(run_dir, out_dir, step=3, log=print):
    w = os.path.join(run_dir, 'work')
    S, B = np.load(os.path.join(w, 'lockJ.npz')), np.load(os.path.join(w, 'lockJB.npz'))
    st, far = S['status'], S['far']
    # 只要可靠的帧：跟踪到（status 0）、看到 >= 4 个判定点（锁定测量的分数）
    seen = (S['score_before'] > 0.65).sum(1) if 'score_before' in S.files else np.full(len(st), 8)
    good = (st == 0) & (far == 0) & (seen >= 4)
    want = set(np.where(good)[0][::step])
    name = os.path.basename(os.path.abspath(run_dir).rstrip('/'))
    cap = cv2.VideoCapture(os.path.join(w, 'sdr.mp4'))
    rows = []
    for i in range(len(st)):
        ok, fr = cap.read()
        if not ok:
            break
        if i in want:
            rows.append(_save(out_dir, f'{name}_{i:06d}', fr, points_from_lock(S['Hcan'][i], B['Hcan'][i]), f'video:{name}'))
    log(f'  {name}: {len(rows)} 帧（可靠帧 {good.sum()}，每 {step} 帧取 1）')
    return rows


CONTRIB_README = """maiig 训练数据贡献包
====================
这个包是从你的一段录像自动生成的训练数据，用来改进 maimai-ideal-guide 的模型和算法
（https://github.com/uesrbai/maimai-ideal-guide）。不会自动上传；要不要发给开发者由你决定。

images/*.jpg     抽出来的画面（最长边 960）
labels.jsonl     每张图 16 个点（8 个判定点 + 8 个按键参考点），由这次运行的锁定结果自动得到
marks.json       你在画面框定位器里标的点（如果有）
summary.json     来源视频名、帧数、锁定统计

发之前请自己看一眼 images：画面里可能拍到人脸、手、周围的人或个人信息。
发送即表示你同意这些画面和标注被用于训练、评估本项目的模型和算法，并可能作为本项目
（AGPL-3.0）的训练数据集的一部分公开。
"""


def contribution_pack(run_dir, dest=None, step=10, log=print):
    """把一次 maiig run 的结果打成训练数据贡献包（zip），返回路径。只在本机生成，不上传。"""
    import shutil, tempfile, time, zipfile
    run_dir = os.path.abspath(run_dir)
    name = os.path.basename(run_dir.rstrip('/'))
    dest = dest or os.path.join(run_dir, f'maiig_contrib_{name}_{time.strftime("%Y%m%d_%H%M")}.zip')
    tmp = tempfile.mkdtemp(prefix='maiig_contrib_')
    os.makedirs(os.path.join(tmp, 'images'))
    rows = from_video(run_dir, tmp, step, log)
    with open(os.path.join(tmp, 'labels.jsonl'), 'w') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    mk = os.path.join(run_dir, 'marks', 'marks.json')
    if os.path.exists(mk):
        shutil.copy(mk, os.path.join(tmp, 'marks.json'))
    S = np.load(os.path.join(run_dir, 'work', 'lockJ.npz'))
    json.dump(dict(source=name, frames=len(S['status']), sampled=len(rows), step=step,
                   locked=int((S['status'] == 0).sum())), open(os.path.join(tmp, 'summary.json'), 'w'), ensure_ascii=False, indent=1)
    open(os.path.join(tmp, 'README.txt'), 'w', encoding='utf-8').write(CONTRIB_README)
    with zipfile.ZipFile(dest, 'w', zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(tmp):
            for fn in files:
                full = os.path.join(root, fn)
                z.write(full, os.path.relpath(full, tmp))
    shutil.rmtree(tmp, ignore_errors=True)
    log(f'训练数据贡献包：{dest}（{len(rows)} 张，{os.path.getsize(dest) / 1e6:.1f} MB）。不会自动上传，发之前请先看一眼里面的画面。')
    return dest


def main():
    ap = argparse.ArgumentParser(description='生成关键点模型训练数据')
    ap.add_argument('out')
    ap.add_argument('--yolo', help='YOLO 训练集目录')
    ap.add_argument('--video', action='append', default=[], help='maiig 输出目录[:取帧步长]')
    a = ap.parse_args()
    os.makedirs(os.path.join(a.out, 'images'), exist_ok=True)
    rows = []
    if a.yolo:
        rows += from_yolo(a.yolo, a.out)
    for v in a.video:
        d, _, s = v.partition(':')
        rows += from_video(d, a.out, int(s or 3))
    with open(os.path.join(a.out, 'labels.jsonl'), 'w') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print(f'共 {len(rows)} 张 -> {a.out}')


if __name__ == '__main__':
    main()
