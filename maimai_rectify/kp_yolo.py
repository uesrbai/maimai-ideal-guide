"""YOLO 路线（可选的备选模型）：用 Ultralytics YOLO-pose 找判定点和按键，输出和 kpnet 一样的 16 个点。

和 kpnet 路线共用训练数据（kp_data.py 生成的 labels.jsonl）和后面的流程（校准、SIFT 细化、锁定、渲染）。
Ultralytics 是 AGPL-3.0，与本项目协议一致；没装 ultralytics 时这条路线不可用，其他路线不受影响。

类别（kpt_shape = [8, 3]，所有类别共用 8 个关键点槽位）：
  0 inner_screen  框 = 判定环外接框，关键点 = 8 个判定点
  1 outer_keys    框 = 按键圈外接框，关键点 = 8 个按键参考点（按键层，规范半径 1.33）
  2.. 预留给音符（tap / hold / slide 星星 / touch / break 等）：只有框、关键点全不可见。
      labels.jsonl 里某行带 "boxes": [{"cls": "tap", "xyxy": [...]}, ...] 就会写进去（目前还没有音符标注数据）。

  python kp_yolo.py data KP_DATA_DIR YOLO_DIR [--val IMG_4861]     # 转成 YOLO 数据集
  python kp_yolo.py train YOLO_DIR OUT_DIR [--epochs 100] [--model yolo11n-pose.pt] [--imgsz 640]
  （安装后：maiig model yolo-data / maiig model yolo-train）
"""
import argparse, json, os, shutil, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np

NOTE_CLASSES = ['tap', 'hold', 'slide_star', 'touch', 'touch_hold', 'break', 'ex']
CLASSES = ['inner_screen', 'outer_keys'] + NOTE_CLASSES
FLIP_IDX = [7, 6, 5, 4, 3, 2, 1, 0]          # 左右翻转后关键点编号 k -> 7-k


def _box_line(cls, xyxy, kps, vis, w, h):
    x0, y0, x1, y1 = np.clip(xyxy[0], 0, w), np.clip(xyxy[1], 0, h), np.clip(xyxy[2], 0, w), np.clip(xyxy[3], 0, h)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    s = f'{cls} {(x0 + x1) / 2 / w:.6f} {(y0 + y1) / 2 / h:.6f} {(x1 - x0) / w:.6f} {(y1 - y0) / h:.6f}'
    for (x, y), v in zip(kps, vis):
        s += f' {x / w:.6f} {y / h:.6f} 2' if v else ' 0 0 0'
    return s


def make_dataset(kp_dir, out, val='IMG_4861'):
    rows = [json.loads(l) for l in open(os.path.join(kp_dir, 'labels.jsonl'))]
    for sp in ('train', 'val'):
        os.makedirs(os.path.join(out, 'images', sp), exist_ok=True)
        os.makedirs(os.path.join(out, 'labels', sp), exist_ok=True)
    n = {'train': 0, 'val': 0}
    for r in rows:
        sp = 'val' if val and val in r['src'] else 'train'
        src = os.path.join(kp_dir, r['img'])
        im = cv2.imread(src)
        h, w = im.shape[:2]
        P, V = np.array(r['pts'], float), np.array(r['vis'], bool)
        lines = []
        for cls, sl, grow in ((0, slice(0, 8), 0.16), (1, slice(8, 16), 0.22)):
            p = P[sl]
            c = p.mean(0)
            box = np.r_[c - (p.max(0) - p.min(0)) / 2 * (1 + grow), c + (p.max(0) - p.min(0)) / 2 * (1 + grow)]
            ln = _box_line(cls, box, p, V[sl], w, h)
            if ln:
                lines.append(ln)
        for b in r.get('boxes', []):                     # 音符等额外类别（预留）
            if b.get('cls') in CLASSES:
                ln = _box_line(CLASSES.index(b['cls']), np.array(b['xyxy'], float), np.zeros((8, 2)), [False] * 8, w, h)
                if ln:
                    lines.append(ln)
        name = os.path.splitext(os.path.basename(r['img']))[0]
        dst = os.path.join(out, 'images', sp, name + '.jpg')
        if not os.path.exists(dst):
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy(src, dst)
        open(os.path.join(out, 'labels', sp, name + '.txt'), 'w').write('\n'.join(lines) + '\n')
        n[sp] += 1
    yaml = (f'path: {os.path.abspath(out)}\ntrain: images/train\nval: images/val\n'
            f'kpt_shape: [8, 3]\nflip_idx: {FLIP_IDX}\nnames:\n' + ''.join(f'  {i}: {c}\n' for i, c in enumerate(CLASSES)))
    open(os.path.join(out, 'data.yaml'), 'w').write(yaml)
    print(f'YOLO 数据集：训练 {n["train"]} 张，验证 {n["val"]} 张 -> {out}/data.yaml')
    return os.path.join(out, 'data.yaml')


def train(yolo_dir, out, epochs=100, model='yolo11n-pose.pt', imgsz=640, batch=16, device=None, time_h=None):
    from ultralytics import YOLO
    import kpnet as kn
    if device is None:
        d = str(kn.torch_device())
        device = '0' if d.startswith('cuda') else ('mps' if d.startswith('mps') else 'cpu')
    try:
        m = YOLO(model)                                  # 预训练权重（会从网上下载）
    except Exception as e:
        print(f'没拿到预训练权重（{e}），从头训练', flush=True)
        m = YOLO(model.replace('.pt', '.yaml'))
    kw = dict(data=os.path.join(yolo_dir, 'data.yaml'), epochs=epochs, imgsz=imgsz, batch=batch, device=device,
              project=os.path.abspath(out), name='yolo', exist_ok=True, fliplr=0.5, mosaic=0.5, degrees=15,
              scale=0.4, translate=0.15, hsv_v=0.4, plots=True, workers=min(8, os.cpu_count() or 2))
    if time_h:
        kw['time'] = time_h
    m.train(**kw)
    best = os.path.join(out, 'yolo', 'weights', 'best.pt')
    print(f'最好的权重：{best}', flush=True)
    return best


class YoloDetector:
    """和 kpnet.Detector 同样的接口：detect_batch(frames) -> [(pts (16,2), conf (16,))]。"""

    def __init__(self, path, conf=0.15):
        from ultralytics import YOLO
        import kpnet as kn
        self.m = YOLO(path, task='pose')
        self.conf = conf
        d = str(kn.torch_device())
        self.device = '0' if d.startswith('cuda') else ('mps' if d.startswith('mps') else 'cpu')
        self.provider = f'Ultralytics YOLO（{self.device}）'

    def detect_batch(self, frames):
        res = self.m.predict(frames, conf=self.conf, verbose=False, device=self.device)
        out = []
        for r in res:
            pts = np.full((16, 2), np.nan); cf = np.zeros(16, np.float32)
            if r.boxes is not None and len(r.boxes) and r.keypoints is not None:
                cls = r.boxes.cls.cpu().numpy().astype(int)
                bc = r.boxes.conf.cpu().numpy()
                kxy = r.keypoints.xy.cpu().numpy()
                kc = r.keypoints.conf.cpu().numpy() if r.keypoints.conf is not None else np.ones(kxy.shape[:2])
                for c, off in ((0, 0), (1, 8)):
                    idx = np.where(cls == c)[0]
                    if len(idx):
                        j = idx[np.argmax(bc[idx])]
                        pts[off:off + 8] = kxy[j]
                        cf[off:off + 8] = kc[j] * bc[j]
            out.append((pts, cf))
        return out


def default_yolo_path():
    for p in (os.environ.get('MAIIG_YOLO_MODEL'), os.path.expanduser('~/.maiig/models/yolo_pose.pt'),
              os.path.expanduser('~/.maiig/models/yolo_pose.onnx')):
        if p and os.path.exists(p):
            return p
    return None


def main():
    ap = argparse.ArgumentParser(description='YOLO 路线：数据集转换 / 训练')
    sub = ap.add_subparsers(dest='cmd', required=True)
    d = sub.add_parser('data'); d.add_argument('kp_dir'); d.add_argument('out'); d.add_argument('--val', default='IMG_4861')
    t = sub.add_parser('train'); t.add_argument('yolo_dir'); t.add_argument('out')
    t.add_argument('--epochs', type=int, default=100); t.add_argument('--model', default='yolo11n-pose.pt')
    t.add_argument('--imgsz', type=int, default=640); t.add_argument('--batch', type=int, default=16)
    t.add_argument('--device', default=None); t.add_argument('--time', type=float, default=None, help='最多训练几小时')
    a = ap.parse_args()
    if a.cmd == 'data':
        make_dataset(a.kp_dir, a.out, a.val)
    else:
        train(a.yolo_dir, a.out, a.epochs, a.model, a.imgsz, a.batch, a.device, a.time)


if __name__ == '__main__':
    main()
