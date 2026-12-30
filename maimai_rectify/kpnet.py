"""模型后端（GPU 路线）：每帧直接找 8 个判定点 + 8 个按键参考点的关键点网络。

- 训练：PyTorch（kp_train.py）。设备自动选：NVIDIA（CUDA）/ AMD（ROCm 版 PyTorch，同样走 torch.cuda）/
  Mac M 系列（MPS）/ Windows 上的 AMD、Intel（torch-directml）/ 都没有就 CPU。
- 推理：导出 ONNX，用 ONNX Runtime 跑（kp_detect.py）。执行器自动选：CUDA / ROCm / MIGraphX / DirectML / CoreML / CPU。
  没装 onnxruntime 时退回 PyTorch。
- 输入：整帧等比缩放后居中补边到 IN_H x IN_W（默认 512 x 288，竖屏 9:16），RGB，0..1。
- 输出：16 张热力图（步长 4）。通道 0..7 = 判定点（22.5° + 45°·k，顺时针，从右上开始），8..15 = 按键参考点
  （按键层，规范半径 1.33，与 jointlock.KEYS 一致）。被手挡住的点也要预测位置（模型从整体结构推出来）。

本文件只依赖 numpy / cv2；torch、onnxruntime 用到时才导入（CPU 路线不需要装它们）。
"""
import os
import numpy as np
import cv2

N_KP = 16
STRIDE = 4
IN_H, IN_W = 512, 288
SIGMA = 2.0          # 热力图上的高斯半径（热力图像素）
MEAN = np.array([0.45, 0.42, 0.48], np.float32)
STD = np.array([0.25, 0.25, 0.25], np.float32)


# ---------------------------------------------------------------- 预处理 / 解码（numpy，训练和推理共用）

def letterbox_matrix(w, h, in_w=IN_W, in_h=IN_H):
    """原图像素 -> 网络输入像素 的 3x3 矩阵（等比缩放 + 居中）。"""
    s = min(in_w / w, in_h / h)
    return np.array([[s, 0, (in_w - s * w) / 2], [0, s, (in_h - s * h) / 2], [0, 0, 1]], np.float64)


def preprocess(bgr, M=None, in_w=IN_W, in_h=IN_H):
    """BGR 帧 -> (1,3,H,W) float32，和 letterbox 矩阵。"""
    h, w = bgr.shape[:2]
    if M is None:
        M = letterbox_matrix(w, h, in_w, in_h)
    img = cv2.warpAffine(bgr, M[:2], (in_w, in_h), flags=cv2.INTER_AREA if M[0, 0] < 1 else cv2.INTER_LINEAR,
                         borderValue=(0, 0, 0))
    x = (cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0 - MEAN) / STD
    return x.transpose(2, 0, 1)[None].copy(), M


def decode(hm, M):
    """hm: (16, h, w) 热力图；M: letterbox 矩阵。返回 pts (16,2) 原图像素、conf (16,)。
    取最大值，再用 3x3 邻域的加权质心做亚像素。"""
    k, hh, ww = hm.shape
    flat = hm.reshape(k, -1)
    idx = flat.argmax(1)
    ys, xs = idx // ww, idx % ww
    conf = flat[np.arange(k), idx].astype(np.float32)
    pts = np.zeros((k, 2), np.float64)
    for c in range(k):
        y0, x0 = ys[c], xs[c]
        ya, yb, xa, xb = max(0, y0 - 1), min(hh, y0 + 2), max(0, x0 - 1), min(ww, x0 + 2)
        patch = np.clip(hm[c, ya:yb, xa:xb], 0, None).astype(np.float64)
        s = patch.sum()
        if s > 1e-9:
            gy, gx = np.mgrid[ya:yb, xa:xb]
            pts[c] = [(gx * patch).sum() / s, (gy * patch).sum() / s]
        else:
            pts[c] = [x0, y0]
    pin = (pts + 0.5) * STRIDE - 0.5                     # 热力图像素 -> 输入像素（像素中心对齐）
    Mi = np.linalg.inv(M)
    src = (np.c_[pin, np.ones(k)] @ Mi.T)[:, :2]
    return src, conf


def gaussian_targets(pts_in, valid, hh, ww, sigma=SIGMA):
    """pts_in：输入像素坐标 (16,2)；返回 (16,hh,ww) 目标热力图。"""
    out = np.zeros((len(pts_in), hh, ww), np.float32)
    gy, gx = np.mgrid[0:hh, 0:ww].astype(np.float32)
    for c, (p, v) in enumerate(zip(pts_in, valid)):
        if not v:
            continue
        cx, cy = (p[0] + 0.5) / STRIDE - 0.5, (p[1] + 0.5) / STRIDE - 0.5
        out[c] = np.exp(-((gx - cx) ** 2 + (gy - cy) ** 2) / (2 * sigma ** 2))
    return out


# ---------------------------------------------------------------- 网络（PyTorch）

def build_model(width=1.0):
    import torch.nn as nn
    import torch.nn.functional as F

    def ch(c):
        return max(8, int(round(c * width / 8)) * 8)

    def cbr(i, o, s=1):
        return nn.Sequential(nn.Conv2d(i, o, 3, s, 1, bias=False), nn.BatchNorm2d(o), nn.ReLU(inplace=True))

    class Res(nn.Module):
        def __init__(self, c):
            super().__init__()
            self.a = cbr(c, c)
            self.b = nn.Sequential(nn.Conv2d(c, c, 3, 1, 1, bias=False), nn.BatchNorm2d(c))

        def forward(self, x):
            return F.relu(x + self.b(self.a(x)))

    class KPNet(nn.Module):
        """编码器 1/2 .. 1/32，自顶向下融合回 1/4 出热力图。约 1.5M 参数（width=1）。"""
        def __init__(self):
            super().__init__()
            c = [ch(24), ch(48), ch(64), ch(96), ch(160)]
            self.s1 = cbr(3, c[0], 2)                                        # 1/2
            self.s2 = nn.Sequential(cbr(c[0], c[1], 2), Res(c[1]))           # 1/4
            self.s3 = nn.Sequential(cbr(c[1], c[2], 2), Res(c[2]), Res(c[2]))  # 1/8
            self.s4 = nn.Sequential(cbr(c[2], c[3], 2), Res(c[3]), Res(c[3]))  # 1/16
            self.s5 = nn.Sequential(cbr(c[3], c[4], 2), Res(c[4]), Res(c[4]))  # 1/32（感受野覆盖整个机台，用来推被挡住的点）
            d = ch(64)
            self.l2, self.l3, self.l4, self.l5 = (nn.Conv2d(c[i], d, 1) for i in (1, 2, 3, 4))
            self.f4, self.f3, self.f2 = cbr(d, d), cbr(d, d), cbr(d, d)
            self.head = nn.Sequential(cbr(d, d), nn.Conv2d(d, N_KP, 1))

        def forward(self, x):
            x2 = self.s2(self.s1(x)); x3 = self.s3(x2); x4 = self.s4(x3); x5 = self.s5(x4)
            up = lambda a, b: F.interpolate(a, size=b.shape[-2:], mode='bilinear', align_corners=False)
            p = self.l5(x5)
            p = self.f4(self.l4(x4) + up(p, x4))
            p = self.f3(self.l3(x3) + up(p, x3))
            p = self.f2(self.l2(x2) + up(p, x2))
            return self.head(p)

    return KPNet()


def torch_device(prefer=None):
    """训练 / torch 推理用的设备：cuda（NVIDIA 或 AMD ROCm）> mps（Mac）> directml（Windows AMD/Intel）> cpu。"""
    import torch
    if prefer:
        if prefer == 'directml':
            import torch_directml
            return torch_directml.device()
        return torch.device(prefer)
    if torch.cuda.is_available():
        return torch.device('cuda')
    if getattr(torch.backends, 'mps', None) is not None and torch.backends.mps.is_available():
        return torch.device('mps')
    try:
        import torch_directml
        return torch_directml.device()
    except Exception:
        pass
    return torch.device('cpu')


def device_name(dev):
    import torch
    s = str(dev)
    if s.startswith('cuda'):
        name = torch.cuda.get_device_name(0)
        rocm = getattr(torch.version, 'hip', None)
        return f'{"AMD ROCm" if rocm else "NVIDIA CUDA"}：{name}'
    if s.startswith('mps'):
        return 'Mac（MPS）'
    if 'dml' in s or 'privateuseone' in s:
        return 'DirectML（Windows GPU）'
    return 'CPU'


# ---------------------------------------------------------------- 推理（ONNX Runtime 优先）

ORT_ORDER = ['CUDAExecutionProvider', 'ROCMExecutionProvider', 'MIGraphXExecutionProvider',
             'DmlExecutionProvider', 'CoreMLExecutionProvider', 'CPUExecutionProvider']


class Detector:
    """加载 .onnx（优先）或 .pt，逐帧 / 批量出 16 个点。"""

    def __init__(self, path, provider=None):
        self.path = path
        self.kind = None
        if path.endswith('.onnx'):
            import onnxruntime as ort
            avail = ort.get_available_providers()
            order = [provider] if provider else [p for p in ORT_ORDER if p in avail]
            so = ort.SessionOptions()
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            self.sess = ort.InferenceSession(path, so, providers=order)
            self.provider = self.sess.get_providers()[0]
            self.inp = self.sess.get_inputs()[0].name
            shp = self.sess.get_inputs()[0].shape
            self.in_h, self.in_w = int(shp[2]), int(shp[3])
            self.kind = 'onnx'
        else:
            import torch
            ck = torch.load(path, map_location='cpu')
            self.net = build_model(ck.get('width', 1.0))
            self.net.load_state_dict(ck['model'])
            self.dev = torch_device()
            self.net.to(self.dev).eval()
            self.in_h, self.in_w = ck.get('in_h', IN_H), ck.get('in_w', IN_W)
            self.provider = device_name(self.dev)
            self.kind = 'torch'

    def heatmaps(self, x):
        if self.kind == 'onnx':
            return self.sess.run(None, {self.inp: x})[0]
        import torch
        with torch.no_grad():
            return self.net(torch.from_numpy(x).to(self.dev)).float().cpu().numpy()

    def detect_batch(self, frames):
        """frames：BGR 列表（同尺寸）。返回 [(pts (16,2), conf (16,))]。"""
        xs, Ms = zip(*[preprocess(f, None, self.in_w, self.in_h) for f in frames])
        hm = self.heatmaps(np.concatenate(xs, 0))
        return [decode(hm[i], Ms[i]) for i in range(len(frames))]


def default_model_path():
    """模型文件位置：环境变量 MAIIG_MODEL，或用户目录 ~/.maiig/models/kpnet.onnx，或包内 assets/kpnet.onnx。"""
    for p in (os.environ.get('MAIIG_MODEL'), os.path.expanduser('~/.maiig/models/kpnet.onnx'),
              os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets', 'kpnet.onnx')):
        if p and os.path.exists(p):
            return p
    return None


def gpu_report():
    """环境检查用：有没有能用的 GPU（训练 / 推理），各是什么。"""
    rows = []
    try:
        import torch
        dev = torch_device()
        rows.append(('PyTorch（训练）', str(dev) != 'cpu', f'{torch.__version__}，{device_name(dev)}'))
    except Exception as e:
        rows.append(('PyTorch（训练）', False, f'没装（{type(e).__name__}）'))
    try:
        import onnxruntime as ort
        av = [p for p in ORT_ORDER if p in ort.get_available_providers()]
        rows.append(('ONNX Runtime（推理）', av[0] != 'CPUExecutionProvider', f'{ort.__version__}，{", ".join(av)}'))
    except Exception as e:
        rows.append(('ONNX Runtime（推理）', False, f'没装（{type(e).__name__}）'))
    p = default_model_path()
    rows.append(('关键点模型', p is not None, p or '没有（先训练：maiig model train）'))
    try:
        import ultralytics
        import kp_yolo
        yp = kp_yolo.default_yolo_path()
        rows.append(('YOLO 路线（可选）', yp is not None, f'ultralytics {ultralytics.__version__}，模型：{yp or "没有（maiig model yolo-train）"}'))
    except Exception:
        rows.append(('YOLO 路线（可选）', False, '没装 ultralytics（pip install ultralytics）'))
    return rows
