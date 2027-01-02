"""mvnet 网络：多帧早融合 + 轻量编码器（深度可分离卷积）+ 上采样到 1/4 分辨率的热图头 + 全局头。

约 1M 参数，320×320×3 帧输入。只在用到时导入 torch（CPU 路线不依赖它）。
"""
import numpy as np
from mvnet import IN, T, NPT, SCENES

OUT_STRIDE = 4
SIGMA = 1.6          # 热图高斯（输出格子）


def build(width=1.0):
    import torch
    import torch.nn as nn

    def c(n):
        return max(8, int(round(n * width / 8)) * 8)

    class DW(nn.Module):
        def __init__(self, i, o, s=1):
            super().__init__()
            self.b = nn.Sequential(nn.Conv2d(i, i, 3, s, 1, groups=i, bias=False), nn.BatchNorm2d(i), nn.ReLU6(True),
                                   nn.Conv2d(i, o, 1, bias=False), nn.BatchNorm2d(o), nn.ReLU6(True))
            self.res = s == 1 and i == o

        def forward(self, x):
            y = self.b(x)
            return x + y if self.res else y

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            cin = 3 * T + 3 * (T - 1)                       # 各帧 + 相邻帧差（显式给运动信息）
            self.stem = nn.Sequential(nn.Conv2d(cin, c(32), 3, 2, 1, bias=False), nn.BatchNorm2d(c(32)), nn.ReLU6(True))
            self.s4 = nn.Sequential(DW(c(32), c(48), 2), DW(c(48), c(48)))                       # 1/4
            self.s8 = nn.Sequential(DW(c(48), c(80), 2), DW(c(80), c(80)), DW(c(80), c(80)))     # 1/8
            self.s16 = nn.Sequential(DW(c(80), c(128), 2), DW(c(128), c(128)), DW(c(128), c(128)), DW(c(128), c(128)))
            self.s32 = nn.Sequential(DW(c(128), c(192), 2), DW(c(192), c(192)))                  # 1/32（全局看整台机台）
            self.l16 = nn.Conv2d(c(128), c(96), 1); self.l8 = nn.Conv2d(c(80), c(96), 1); self.l4 = nn.Conv2d(c(48), c(96), 1)
            self.l32 = nn.Conv2d(c(192), c(96), 1)
            self.fuse = nn.Sequential(DW(c(96), c(96)), DW(c(96), c(96)))
            self.hm = nn.Conv2d(c(96), NPT, 1)
            self.off = nn.Conv2d(c(96), 2 * NPT, 1)
            self.vis = nn.Conv2d(c(96), NPT, 1)
            g = c(192)
            self.glob = nn.Sequential(nn.AdaptiveAvgPool2d(1), nn.Flatten(), nn.Linear(g, 128), nn.ReLU(True))
            self.scene = nn.Linear(128, len(SCENES)); self.keys = nn.Linear(128, 1); self.qual = nn.Linear(128, 1)
            nn.init.constant_(self.hm.bias, -4.0)

        def forward(self, x):                              # x: [B, 3T, IN, IN]，0..1
            fr = [x[:, 3 * j:3 * j + 3] for j in range(T)]
            x = torch.cat(fr + [fr[j] - fr[j + 1] for j in range(T - 1)], 1)
            f4 = self.s4(self.stem(x)); f8 = self.s8(f4); f16 = self.s16(f8); f32 = self.s32(f16)
            up = lambda a, b: nn.functional.interpolate(a, size=b.shape[-2:], mode='bilinear', align_corners=False)
            p = self.l32(f32)
            p = up(p, f16) + self.l16(f16); p = up(p, f8) + self.l8(f8); p = up(p, f4) + self.l4(f4)
            p = self.fuse(p)
            g = self.glob(f32)
            return self.hm(p), self.off(p), self.vis(p), self.scene(g), self.keys(g), self.qual(g)

    return Net()


def decode(hm, off, vis):
    """numpy: hm [16,h,w]（logit），off [32,h,w]，vis [16,h,w] -> pts [16,2]（IN 坐标）、conf [16]、visp [16]。"""
    n, h, w = hm.shape
    flat = hm.reshape(n, -1)
    idx = flat.argmax(1)
    ys, xs = idx // w, idx % w
    conf = 1 / (1 + np.exp(-flat[np.arange(n), idx]))
    ox = off[0::2][np.arange(n), ys, xs]; oy = off[1::2][np.arange(n), ys, xs]
    pts = np.stack([(xs + 0.5 + ox) * OUT_STRIDE, (ys + 0.5 + oy) * OUT_STRIDE], 1)
    visp = 1 / (1 + np.exp(-vis[np.arange(n), ys, xs]))
    return pts.astype(np.float32), conf.astype(np.float32), visp.astype(np.float32)


def to_input(clip):
    """clip: [T, IN, IN, 3] uint8（BGR）-> [1, 3T, IN, IN] float32。"""
    x = clip[..., ::-1].astype(np.float32) / 255.0
    return np.ascontiguousarray(x.transpose(0, 3, 1, 2).reshape(1, 3 * T, IN, IN))
