"""训练关键点模型（GPU 路线）。设备自动选：NVIDIA / AMD（ROCm）/ Mac（MPS）/ Windows DirectML / CPU。

  python kp_train.py DATA_DIR OUT_DIR [--epochs 60] [--val IMG_4861] [--batch 16] [--device cuda|mps|cpu|directml]
  （安装后：maiig model train DATA_DIR）

DATA_DIR 由 kp_data.py 生成。--val 指定整段留作验证的来源（按 labels.jsonl 的 src 里包含的字符串），
验证集的视频不参与训练，用来看模型对“没见过的视频”的效果。
输出：OUT_DIR/kpnet.pt（最好的一轮）、kpnet.onnx（推理用）、train_log.csv、val_*.jpg（验证集上的可视化）。
误差单位：原图（jpg，最长边 960）像素，另外换算成 1080 宽。
"""
import argparse, json, math, os, random, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
import kpnet as kn

FLIP = list(range(7, -1, -1)) + [8 + k for k in range(7, -1, -1)]   # 左右翻转后点的编号：k -> 7-k


def load_rows(data_dir):
    return [json.loads(l) for l in open(os.path.join(data_dir, 'labels.jsonl'))]


def augment(img, pts, vis, rng, in_w, in_h, train=True):
    """随机仿射（缩放 / 旋转 / 平移 / 轻微透视）+ 翻转 + 颜色 + 模糊 + 遮挡，直接变换到网络输入大小。"""
    h, w = img.shape[:2]
    M = kn.letterbox_matrix(w, h, in_w, in_h)
    pts = np.asarray(pts, np.float64).copy()
    vis = np.asarray(vis, bool).copy()
    if train:
        s = math.exp(rng.uniform(math.log(0.7), math.log(1.35)))
        a = math.radians(rng.uniform(-20, 20))
        cx, cy = in_w / 2, in_h / 2
        R = np.array([[s * math.cos(a), -s * math.sin(a), 0], [s * math.sin(a), s * math.cos(a), 0], [0, 0, 1]])
        T1 = np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1]])
        T2 = np.array([[1, 0, cx + rng.uniform(-0.15, 0.15) * in_w], [0, 1, cy + rng.uniform(-0.15, 0.15) * in_h], [0, 0, 1]])
        P = np.eye(3); P[2, 0] = rng.uniform(-4e-4, 4e-4); P[2, 1] = rng.uniform(-4e-4, 4e-4)
        M = T2 @ P @ R @ T1 @ M
        if rng.random() < 0.5:                                   # 左右翻转（点编号跟着换）
            M = np.array([[-1, 0, in_w], [0, 1, 0], [0, 0, 1.0]]) @ M
            pts, vis = pts[FLIP], vis[FLIP]
    out = cv2.warpPerspective(img, M, (in_w, in_h), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0))
    p_in = cv2.perspectiveTransform(pts[None], M)[0]
    if train:
        out = out.astype(np.float32)
        out = out * rng.uniform(0.6, 1.4) + rng.uniform(-30, 30)                    # 亮度 / 对比度
        out = out * rng.uniform(0.85, 1.15, size=3)                                  # 色偏
        g = out.mean(2, keepdims=True); out = g + (out - g) * rng.uniform(0.5, 1.5)  # 饱和度
        if rng.random() < 0.3:
            out = cv2.GaussianBlur(out, (0, 0), rng.uniform(0.5, 2.0))
        if rng.random() < 0.3:                                                       # 运动模糊
            k = int(rng.integers(5, 15)); ker = np.zeros((k, k), np.float32); ker[k // 2] = 1 / k
            ker = cv2.warpAffine(ker, cv2.getRotationMatrix2D((k / 2 - 0.5, k / 2 - 0.5), rng.uniform(0, 180), 1), (k, k))
            out = cv2.filter2D(out, -1, ker / max(ker.sum(), 1e-6))
        for _ in range(int(rng.integers(0, 3))):                                     # 随机遮挡（像手臂的长条）
            cxo, cyo = rng.uniform(0, in_w), rng.uniform(0, in_h)
            L, W_ = rng.uniform(60, 300), rng.uniform(25, 70)
            box = cv2.boxPoints(((cxo, cyo), (L, W_), rng.uniform(0, 180))).astype(np.int32)
            cv2.fillConvexPoly(out, box, tuple(float(c) for c in rng.uniform(40, 220, 3)))
        out += rng.normal(0, rng.uniform(0, 6), out.shape)
        out = np.clip(out, 0, 255).astype(np.uint8)
    inside = (p_in[:, 0] >= 0) & (p_in[:, 0] < in_w) & (p_in[:, 1] >= 0) & (p_in[:, 1] < in_h)
    return out, p_in, vis & inside


class DS:
    def __init__(self, data_dir, rows, train, in_w, in_h, seed=0):
        self.d, self.rows, self.train, self.in_w, self.in_h = data_dir, rows, train, in_w, in_h
        self.seed = seed

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        import torch
        r = self.rows[i]
        rng = np.random.default_rng(None if self.train else self.seed + i)
        img = cv2.imread(os.path.join(self.d, r['img']))
        out, p, v = augment(img, r['pts'], r['vis'], rng, self.in_w, self.in_h, self.train)
        x = (cv2.cvtColor(out, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0 - kn.MEAN) / kn.STD
        hh, ww = self.in_h // kn.STRIDE, self.in_w // kn.STRIDE
        y = kn.gaussian_targets(p, v, hh, ww)
        return (torch.from_numpy(x.transpose(2, 0, 1).copy()), torch.from_numpy(y),
                torch.from_numpy(v.astype(np.float32)), torch.tensor(float(r.get('w', 1.0))))


def evaluate(net, dev, data_dir, rows, in_w, in_h, save_vis=None, max_n=400):
    """验证集：解码后的点和标注比，像素误差（jpg 像素与 1080 宽）。"""
    import torch
    net.eval()
    errs, errs1080 = [], []
    sel = rows if len(rows) <= max_n else [rows[i] for i in np.linspace(0, len(rows) - 1, max_n).astype(int)]
    vis_imgs = []
    with torch.no_grad():
        for j, r in enumerate(sel):
            img = cv2.imread(os.path.join(data_dir, r['img']))
            x, M = kn.preprocess(img, None, in_w, in_h)
            hm = net(torch.from_numpy(x).to(dev)).float().cpu().numpy()[0]
            pts, conf = kn.decode(hm, M)
            gt, v = np.array(r['pts']), np.array(r['vis'], bool)
            e = np.linalg.norm(pts - gt, axis=1)[v]
            errs.append(e)
            errs1080.append(e * 1080 / min(img.shape[:2]))
            if save_vis and j % max(1, len(sel) // 6) == 0 and len(vis_imgs) < 6:
                for c in range(16):
                    if v[c]:
                        cv2.circle(img, tuple(int(t) for t in gt[c]), 6, (0, 255, 0), 1)
                    cv2.circle(img, tuple(int(t) for t in pts[c]), 3, (0, 255, 255) if c < 8 else (255, 128, 0), -1)
                vis_imgs.append(cv2.resize(img, (int(img.shape[1] * 640 / img.shape[0]), 640)))
    net.train()
    if save_vis and vis_imgs:
        cv2.imwrite(save_vis, np.hstack(vis_imgs))
    e = np.concatenate(errs) if errs else np.zeros(1)
    e1 = np.concatenate(errs1080) if errs1080 else np.zeros(1)
    return dict(p50=float(np.median(e)), p90=float(np.percentile(e, 90)),
                p50_1080=float(np.median(e1)), p90_1080=float(np.percentile(e1, 90)),
                frac_lt5_1080=float((e1 < 5).mean()), n=len(sel))


def export_onnx(net, path, in_w, in_h):
    import torch
    net = net.cpu().eval()
    x = torch.zeros(1, 3, in_h, in_w)
    torch.onnx.export(net, x, path, input_names=['image'], output_names=['heatmaps'], opset_version=17,
                      dynamic_axes={'image': {0: 'batch'}, 'heatmaps': {0: 'batch'}}, dynamo=False)
    return path


def main():
    import torch
    ap = argparse.ArgumentParser(description='训练关键点模型')
    ap.add_argument('data'); ap.add_argument('out')
    ap.add_argument('--epochs', type=int, default=60)
    ap.add_argument('--batch', type=int, default=16)
    ap.add_argument('--lr', type=float, default=2e-3)
    ap.add_argument('--val', default='IMG_4861', help='留作验证的来源（src 包含此字符串）；空 = 随机 10%')
    ap.add_argument('--device', default=None)
    ap.add_argument('--width', type=float, default=1.0)
    ap.add_argument('--in-h', type=int, default=kn.IN_H); ap.add_argument('--in-w', type=int, default=kn.IN_W)
    ap.add_argument('--workers', type=int, default=min(8, os.cpu_count() or 2))
    ap.add_argument('--max-minutes', type=float, default=0, help='到时间就停（0 = 不限）')
    ap.add_argument('--resume', help='从已有 kpnet.pt 继续')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    rows = load_rows(a.data)
    if a.val:
        val = [r for r in rows if a.val in r['src']]
        tr = [r for r in rows if a.val not in r['src']]
    else:
        rnd = random.Random(0); idx = list(range(len(rows))); rnd.shuffle(idx)
        k = len(rows) // 10
        val, tr = [rows[i] for i in idx[:k]], [rows[i] for i in idx[k:]]
    dev = kn.torch_device(a.device)
    print(f'设备：{kn.device_name(dev)}；训练 {len(tr)} 张，验证 {len(val)} 张（{a.val or "随机"}）', flush=True)
    net = kn.build_model(a.width)
    if a.resume:
        net.load_state_dict(torch.load(a.resume, map_location='cpu')['model'])
    net.to(dev)
    print(f'参数量 {sum(p.numel() for p in net.parameters()) / 1e6:.2f} M，输入 {a.in_w}x{a.in_h}', flush=True)
    dl = torch.utils.data.DataLoader(DS(a.data, tr, True, a.in_w, a.in_h), batch_size=a.batch, shuffle=True,
                                     num_workers=a.workers, drop_last=True, persistent_workers=a.workers > 0)
    opt = torch.optim.AdamW(net.parameters(), lr=a.lr, weight_decay=1e-4)
    steps = a.epochs * len(dl)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=a.lr, total_steps=steps, pct_start=0.1)
    use_amp = str(dev).startswith('cuda')
    scaler = torch.amp.GradScaler('cuda') if use_amp else None
    best = None
    t0 = time.time()
    logf = open(os.path.join(a.out, 'train_log.csv'), 'w')
    logf.write('epoch,loss,val_p50_1080,val_p90_1080,val_lt5,minutes\n')
    stop = False
    for ep in range(a.epochs):
        tot, nb = 0.0, 0
        for x, y, v, w in dl:
            x, y, v, w = x.to(dev), y.to(dev), v.to(dev), w.to(dev)
            with torch.autocast('cuda', enabled=use_amp):
                pr = net(x)
            pr = pr.float()
            # 前景像素加权（热力图大部分是 0），只算画面内的点
            wt = (1 + 20 * y) * v[:, :, None, None] * w[:, None, None, None]
            loss = (wt * (pr - y) ** 2).sum() / (wt.sum() + 1e-6)
            opt.zero_grad(set_to_none=True)
            if scaler:
                scaler.scale(loss).backward(); scaler.step(opt); scaler.update()
            else:
                loss.backward(); opt.step()
            sched.step()
            tot += float(loss); nb += 1
            if a.max_minutes and (time.time() - t0) / 60 > a.max_minutes:
                stop = True
                break
        ev = evaluate(net, dev, a.data, val, a.in_w, a.in_h, os.path.join(a.out, 'val_vis.jpg'))
        mins = (time.time() - t0) / 60
        print(f'第 {ep + 1}/{a.epochs} 轮  loss {tot / max(nb, 1):.4f}  验证误差（1080 宽）中位 {ev["p50_1080"]:.1f} px  '
              f'p90 {ev["p90_1080"]:.1f} px  <5px {ev["frac_lt5_1080"]:.0%}  （{mins:.1f} 分钟）', flush=True)
        logf.write(f'{ep + 1},{tot / max(nb, 1):.5f},{ev["p50_1080"]:.2f},{ev["p90_1080"]:.2f},{ev["frac_lt5_1080"]:.3f},{mins:.1f}\n'); logf.flush()
        if best is None or ev['p90_1080'] < best:
            best = ev['p90_1080']
            torch.save(dict(model={k: t.cpu() for k, t in net.state_dict().items()}, width=a.width, in_h=a.in_h, in_w=a.in_w,
                            val=ev, epoch=ep + 1), os.path.join(a.out, 'kpnet.pt'))
        if stop:
            print('到时间上限，停止', flush=True)
            break
    ck = torch.load(os.path.join(a.out, 'kpnet.pt'), map_location='cpu')
    net2 = kn.build_model(a.width); net2.load_state_dict(ck['model'])
    export_onnx(net2, os.path.join(a.out, 'kpnet.onnx'), a.in_w, a.in_h)
    print(f'最好一轮：第 {ck["epoch"]} 轮，验证 p90 {ck["val"]["p90_1080"]:.1f} px；导出 {os.path.join(a.out, "kpnet.onnx")}', flush=True)


if __name__ == '__main__':
    main()
