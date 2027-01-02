"""训练 / 评估 / 导出 mvnet。

  python -m maimai_rectify.mvnet.train 数据目录 输出目录 [--val 视频名,视频名] [--epochs 40] [--device auto|cuda|mps|cpu]

设备：NVIDIA（CUDA）、AMD（ROCm 版 PyTorch 也叫 cuda）、Mac M 系列（mps，自动设 PYTORCH_ENABLE_MPS_FALLBACK=1）、CPU。
--val 里的视频不参加训练，只用来评估（没见过的视频上的误差才算数）。
输出：best.pt（验证集最好的一版）、mvnet.onnx、report.json（每轮的训练 / 验证指标）。
"""
import argparse, json, math, os, random, sys, time
os.environ.setdefault('PYTORCH_ENABLE_MPS_FALLBACK', '1')
import numpy as np
import cv2

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from mvnet import IN, T, NPT, SCENES      # noqa: E402
from mvnet import model as M              # noqa: E402


def pick_device(want='auto'):
    import torch
    if want != 'auto':
        return torch.device(want)
    if torch.cuda.is_available():
        return torch.device('cuda')
    if getattr(torch.backends, 'mps', None) and torch.backends.mps.is_available():
        return torch.device('mps')
    return torch.device('cpu')


# ---------------------------------------------------------------- 增强：遮挡、糊、压缩、近拍、斜拍

def _occluder(rng, n=IN):
    """随机“手臂”：一条粗的圆角线段（肤色或深色手套），贯穿画面一侧。"""
    m = np.zeros((n, n), np.uint8)
    x0, y0 = rng.uniform(-0.2, 1.2) * n, rng.choice([-0.1, 1.1]) * n
    x1, y1 = rng.uniform(0.2, 0.8) * n, rng.uniform(0.2, 0.8) * n
    cv2.line(m, (int(x0), int(y0)), (int(x1), int(y1)), 255, int(rng.uniform(0.08, 0.2) * n))
    cv2.circle(m, (int(x1), int(y1)), int(rng.uniform(0.06, 0.12) * n), 255, -1)
    col = rng.choice([(120, 150, 200), (40, 40, 45), (170, 190, 230)]) + rng.normal(0, 12, 3)
    return m, np.clip(col, 0, 255)


def augment(clip, pts, inframe, rng):
    """clip [T,IN,IN,3] uint8；pts [16,2]。所有帧用同一个几何变换（帧间的真实运动保留）。"""
    n = IN
    s = math.exp(rng.uniform(math.log(0.75), math.log(1.9)))        # 放大到 1.9 倍 ≈ 近拍只剩内屏
    a = rng.uniform(-12, 12)
    tx, ty = rng.normal(0, 0.06 * n, 2)
    A = cv2.getRotationMatrix2D((n / 2, n / 2), a, s); A[:, 2] += (tx, ty)
    if rng.random() < 0.4:                                          # 轻微透视（更斜）
        src = np.float32([[0, 0], [n, 0], [n, n], [0, n]])
        dst = src + rng.normal(0, 0.04 * n, (4, 2)).astype(np.float32)
        P = cv2.getPerspectiveTransform(src, dst) @ np.vstack([A, [0, 0, 1]])
    else:
        P = np.vstack([A, [0, 0, 1]])
    out = np.stack([cv2.warpPerspective(f, P, (n, n), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT) for f in clip])
    p2 = cv2.perspectiveTransform(pts[None].astype(np.float64), P)[0].astype(np.float32)
    inf = inframe.astype(bool) & (p2[:, 0] >= 0) & (p2[:, 0] < n) & (p2[:, 1] >= 0) & (p2[:, 1] < n)
    occl = np.zeros(NPT, bool)
    if rng.random() < 0.5:                                          # 手臂遮挡（随帧稍微移动）
        m, col = _occluder(rng)
        for j in range(T):
            mj = np.roll(m, (int(rng.normal(0, 4)), int(rng.normal(0, 4))), (0, 1)) if j else m
            a_ = cv2.GaussianBlur(mj, (0, 0), 2)[..., None] / 255.0
            out[j] = (out[j] * (1 - a_) + col * a_).astype(np.uint8)
        xi, yi = np.clip(p2.astype(int), 0, n - 1).T
        occl = inf & (m[yi, xi] > 0)
    for j in range(T):
        f = out[j]
        if rng.random() < 0.3:                                      # 低分辨率 / 聊天软件压缩
            k = rng.uniform(0.35, 0.7)
            f = cv2.resize(cv2.resize(f, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), (n, n))
        if rng.random() < 0.3:                                      # 运动模糊
            L = int(rng.integers(3, 11)); ker = np.zeros((L, L), np.float32); ker[L // 2] = 1.0 / L
            f = cv2.filter2D(f, -1, cv2.warpAffine(ker, cv2.getRotationMatrix2D((L / 2, L / 2), rng.uniform(0, 180), 1), (L, L)))
        if rng.random() < 0.5:                                      # 亮度、色调
            f = np.clip(f.astype(np.float32) * rng.uniform(0.7, 1.3) + rng.normal(0, 10, 3), 0, 255).astype(np.uint8)
        if rng.random() < 0.3:
            ok, buf = cv2.imencode('.jpg', f, [cv2.IMWRITE_JPEG_QUALITY, int(rng.integers(25, 70))])
            f = cv2.imdecode(buf, 1)
        out[j] = f
    return out, p2, inf, occl


# ---------------------------------------------------------------- 数据集

def load_index(data_dir):
    return [json.loads(l) for l in open(os.path.join(data_dir, 'index.jsonl'), encoding='utf-8') if l.strip()]


class DS:
    def __init__(self, data_dir, rows, train, seed=0):
        self.d, self.rows, self.train = data_dir, rows, train
        self.rng = np.random.default_rng(seed)

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, k):
        import torch
        z = np.load(os.path.join(self.d, self.rows[k]['file']))
        clip, pts, inf, vis = z['clip'], z['pts'], z['inframe'].astype(bool), z['vis'].astype(np.int8)
        occl = np.zeros(NPT, bool)
        if self.train:
            clip, pts, inf, occl = augment(clip, pts, inf, self.rng)
        vis = vis.copy(); vis[~inf] = 0; vis[occl] = 0
        keys_view = np.float32(inf[8:].mean())
        x = torch.from_numpy(M.to_input(clip)[0])
        return (x, torch.from_numpy(pts), torch.from_numpy(inf.astype(np.float32)), torch.from_numpy(vis.astype(np.float32)),
                torch.tensor(int(z['scene'])), torch.tensor(keys_view), torch.tensor(float(z['quality'])))


def targets(pts, inf, hw):
    """高斯热图目标 + 目标格子 + 格内偏移。"""
    import torch
    B, h, w = pts.shape[0], hw[0], hw[1]
    g = pts / M.OUT_STRIDE - 0.5
    ys = torch.arange(h, device=pts.device).view(1, 1, h, 1).float()
    xs = torch.arange(w, device=pts.device).view(1, 1, 1, w).float()
    hm = torch.exp(-((xs - g[..., 0, None, None]) ** 2 + (ys - g[..., 1, None, None]) ** 2) / (2 * M.SIGMA ** 2))
    hm = hm * inf[..., None, None]
    cell = g.round().clamp(0, w - 1).long()
    return hm, cell, g - cell.float()


def losses(out, batch):
    import torch
    import torch.nn.functional as F
    hm_p, off_p, vis_p, sc_p, key_p, q_p = out
    x, pts, inf, vis, scene, keys_view, qual = batch
    B, n, h, w = hm_p.shape
    hm_t, cell, off_t = targets(pts, inf, (h, w))
    p = torch.sigmoid(hm_p).clamp(1e-4, 1 - 1e-4)                  # CenterNet 式 focal 热图损失
    pos = hm_t > 0.99
    l_hm = -(torch.where(pos, (1 - p) ** 2 * torch.log(p), (1 - hm_t) ** 4 * p ** 2 * torch.log(1 - p))).sum() / max(1.0, inf.sum().item())
    bi = torch.arange(B, device=x.device)[:, None].expand(B, n); ni = torch.arange(n, device=x.device)[None].expand(B, n)
    cy, cx = cell[..., 1], cell[..., 0]
    ox = off_p[:, 0::2][bi, ni, cy, cx]; oy = off_p[:, 1::2][bi, ni, cy, cx]
    l_off = ((torch.abs(ox - off_t[..., 0]) + torch.abs(oy - off_t[..., 1])) * inf).sum() / max(1.0, inf.sum().item())
    vl = vis_p[bi, ni, cy, cx]
    known = (vis >= 0).float()
    l_vis = (F.binary_cross_entropy_with_logits(vl, vis.clamp(0, 1), reduction='none') * known).sum() / max(1.0, known.sum().item())
    l_sc = F.cross_entropy(sc_p, scene)
    l_key = F.mse_loss(torch.sigmoid(key_p[:, 0]), keys_view)
    l_q = F.binary_cross_entropy_with_logits(q_p[:, 0], qual)
    tot = l_hm + l_off + 0.5 * l_vis + 0.3 * l_sc + 0.3 * l_key + 0.3 * l_q
    return tot, dict(hm=l_hm.item(), off=l_off.item(), vis=l_vis.item(), scene=l_sc.item(), keys=l_key.item(), qual=l_q.item())


def evaluate(net, dev, ds, bs=16):
    """验证集：看得到的判定点 / 按键的像素误差（IN 坐标和换算到 1080 宽）、可见度和画面类型准确率。"""
    import torch
    net.eval()
    errs_d, errs_k, vis_ok, sc_ok, n_s = [], [], [], 0, 0
    loader = torch.utils.data.DataLoader(ds, batch_size=bs, shuffle=False, num_workers=0)
    with torch.no_grad():
        for batch in loader:
            batch = [b.to(dev) for b in batch]
            out = [o.float().cpu().numpy() for o in net(batch[0])]
            pts, inf, vis, scene = [b.cpu().numpy() for b in (batch[1], batch[2], batch[3], batch[4])]
            for b in range(len(pts)):
                p, _, vp = M.decode(out[0][b], out[1][b], out[2][b])
                e = np.linalg.norm(p - pts[b], axis=1)
                ok_d = (vis[b][:8] > 0.5)
                errs_d += list(e[:8][ok_d]); errs_k += list(e[8:][inf[b][8:] > 0.5])
                kv = vis[b] >= 0
                vis_ok += list(((vp > 0.5) == (vis[b] > 0.5))[kv])
                sc_ok += int(np.argmax(out[3][b]) == scene[b]); n_s += 1
    to1080 = 1080 / IN                                             # 把 IN 边长当 1080 算（竖拍的长边）
    q = lambda v, p_: float(np.percentile(v, p_)) if len(v) else float('nan')
    return dict(dot_p50=q(errs_d, 50) * to1080, dot_p90=q(errs_d, 90) * to1080, key_p50=q(errs_k, 50) * to1080,
                key_p90=q(errs_k, 90) * to1080, vis_acc=float(np.mean(vis_ok)) if vis_ok else float('nan'),
                scene_acc=sc_ok / max(1, n_s), n=n_s)


def export_onnx(net, path):
    import torch
    net = net.to('cpu').eval()
    x = torch.zeros(1, 3 * T, IN, IN)
    torch.onnx.export(net, x, path, input_names=['clip'], output_names=['hm', 'off', 'vis', 'scene', 'keys', 'quality'],
                      opset_version=17, dynamic_axes={'clip': {0: 'b'}}, dynamo=False)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('data'); ap.add_argument('out')
    ap.add_argument('--val', default='', help='不参加训练的视频名（逗号分隔，对应 index.jsonl 的 src）')
    ap.add_argument('--epochs', type=int, default=40); ap.add_argument('--bs', type=int, default=16)
    ap.add_argument('--lr', type=float, default=2e-3); ap.add_argument('--width', type=float, default=1.0)
    ap.add_argument('--device', default='auto'); ap.add_argument('--workers', type=int, default=2)
    ap.add_argument('--max-minutes', type=float, default=0, help='训练时长上限（0 = 不限）')
    ap.add_argument('--limit', type=int, default=0, help='只用前 N 个样本（试跑）')
    ap.add_argument('--val-max', type=int, default=480, help='验证集最多用多少个片段')
    a = ap.parse_args(argv)
    import torch
    torch.manual_seed(0); random.seed(0)
    os.makedirs(a.out, exist_ok=True)
    rows = load_index(a.data)
    val_src = set(s for s in a.val.split(',') if s)
    tr = [r for r in rows if r['src'] not in val_src]; va = [r for r in rows if r['src'] in val_src]
    if a.limit:
        tr, va = tr[:a.limit], va[:max(1, a.limit // 4)]
    if not va:                                                      # 没指定就留 10% 做验证（会偏乐观）
        random.shuffle(tr); k = max(1, len(tr) // 10); va, tr = tr[:k], tr[k:]
    if len(va) > a.val_max:                                         # 验证集均匀抽一部分，省时间
        va = [va[int(k)] for k in np.linspace(0, len(va) - 1, a.val_max)]
    dev = pick_device(a.device)
    print(f'设备 {dev}；训练 {len(tr)}，验证 {len(va)}（{",".join(sorted(val_src)) or "随机 10%"}）', flush=True)
    net = M.build(a.width).to(dev)
    opt = torch.optim.AdamW(net.parameters(), lr=a.lr, weight_decay=1e-4)
    steps = a.epochs * max(1, math.ceil(len(tr) / a.bs))
    sch = torch.optim.lr_scheduler.OneCycleLR(opt, a.lr, total_steps=steps, pct_start=0.1)
    dl = torch.utils.data.DataLoader(DS(a.data, tr, True), batch_size=a.bs, shuffle=True, num_workers=a.workers,
                                     drop_last=len(tr) > a.bs, persistent_workers=a.workers > 0)
    vds = DS(a.data, va, False)
    best, rep, t0 = None, [], time.time()
    for ep in range(a.epochs):
        net.train(); agg = {}
        for batch in dl:
            batch = [b.to(dev) for b in batch]
            loss, parts = losses(net(batch[0]), batch)
            opt.zero_grad(); loss.backward(); opt.step(); sch.step()
            for k_, v_ in parts.items():
                agg[k_] = agg.get(k_, 0) + v_ / len(dl)
        ev = evaluate(net, dev, vds)
        rep.append(dict(epoch=ep + 1, train=agg, val=ev, minutes=(time.time() - t0) / 60))
        print(f'第 {ep + 1} 轮  训练 hm {agg.get("hm", 0):.3f} off {agg.get("off", 0):.3f}  |  验证 判定点 p50 {ev["dot_p50"]:.1f} '
              f'p90 {ev["dot_p90"]:.1f} px，按键 p50 {ev["key_p50"]:.1f} px，可见度 {ev["vis_acc"]:.0%}，画面类型 {ev["scene_acc"]:.0%}'
              f'  （{(time.time() - t0) / 60:.1f} 分钟）', flush=True)
        score = ev['dot_p50'] + 0.25 * ev['dot_p90']                  # 中位和 p90 一起看（只看中位会错过后面更稳的一轮）
        if best is None or score < best:
            best = score
            torch.save(dict(state=net.state_dict(), width=a.width, IN=IN, T=T), os.path.join(a.out, 'best.pt'))
        json.dump(rep, open(os.path.join(a.out, 'report.json'), 'w'), ensure_ascii=False, indent=1)
        if a.max_minutes and (time.time() - t0) / 60 > a.max_minutes:
            print('到时间上限，停止', flush=True)
            break
    ck = torch.load(os.path.join(a.out, 'best.pt'), map_location='cpu')
    net = M.build(ck['width']); net.load_state_dict(ck['state'])
    export_onnx(net, os.path.join(a.out, 'mvnet.onnx'))
    bi = min(rep, key=lambda r: r['val']['dot_p50'] + 0.25 * r['val']['dot_p90'])
    print(f'最好一轮（第 {bi["epoch"]} 轮）判定点 p50 {bi["val"]["dot_p50"]:.1f} / p90 {bi["val"]["dot_p90"]:.1f} px（1080 宽）-> '
          f'{os.path.join(a.out, "mvnet.onnx")}', flush=True)


if __name__ == '__main__':
    main()
