"""mvnet 推理：流式读视频，逐帧给出 16 个点（原片像素）、每点可见概率和把握、画面类型、按键在不在画面里、整帧可靠度。

  python -m maimai_rectify.mvnet.infer 视频 模型(.onnx 或 .pt) 输出.npz

ONNX Runtime 会按 NVIDIA CUDA → Windows DirectML（AMD / Intel）→ Mac CoreML → CPU 的顺序选；.pt 用 PyTorch（CUDA / MPS / CPU）。
输出 npz：pts [n,16,2]、visp [n,16]、conf [n,16]、scene [n,3]（概率）、keys_view [n]、quality [n]。
"""
import argparse, os, sys, time
import numpy as np
import cv2

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from mvnet import IN, T, STRIDE, NPT, SCENES      # noqa: E402
from mvnet import model as M                      # noqa: E402
from mvnet.data import letterbox, warp_in         # noqa: E402


class Runner:
    def __init__(self, path):
        self.kind = 'onnx' if path.endswith('.onnx') else 'torch'
        if self.kind == 'onnx':
            import onnxruntime as ort
            want = ['CUDAExecutionProvider', 'DmlExecutionProvider', 'CoreMLExecutionProvider', 'CPUExecutionProvider']
            prov = [p for p in want if p in ort.get_available_providers()]
            so = ort.SessionOptions()
            if os.environ.get('MAIIG_ORT_THREADS'):                 # 实时模式留核给解码 / 编码
                so.intra_op_num_threads = int(os.environ['MAIIG_ORT_THREADS'])
            self.sess = ort.InferenceSession(path, sess_options=so, providers=prov)
            self.device = self.sess.get_providers()[0]
        else:
            import torch
            from mvnet.train import pick_device
            ck = torch.load(path, map_location='cpu')
            self.net = M.build(ck.get('width', 1.0)); self.net.load_state_dict(ck['state']); self.net.eval()
            self.dev = pick_device(); self.net.to(self.dev); self.device = str(self.dev)

    def __call__(self, x):
        if self.kind == 'onnx':
            return self.sess.run(None, {'clip': x})
        import torch
        with torch.no_grad():
            return [o.float().cpu().numpy() for o in self.net(torch.from_numpy(x).to(self.dev))]


def sigmoid(v):
    return 1 / (1 + np.exp(-v))


def run(video, model_path, out_path=None, log=print):
    R = Runner(model_path)
    cap = cv2.VideoCapture(video)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)); w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    Mx = letterbox(w, h); Mi = np.linalg.inv(Mx)
    res = dict(pts=np.full((n, NPT, 2), np.nan, np.float32), visp=np.zeros((n, NPT), np.float32), conf=np.zeros((n, NPT), np.float32),
               scene=np.zeros((n, len(SCENES)), np.float32), keys_view=np.zeros(n, np.float32), quality=np.zeros(n, np.float32))
    buf, need, t0 = [], (T - 1) * STRIDE, time.time()
    for i in range(n):
        ok, fr = cap.read()
        if not ok:
            break
        buf.append(warp_in(fr, Mx))
        if len(buf) > need + 1:
            buf.pop(0)
        clip = np.stack([buf[max(0, len(buf) - 1 - j * STRIDE)] for j in range(T)])   # 开头几帧不够就用最早的
        hm, off, vis, sc, kv, q = R(M.to_input(clip))
        p, c, vp = M.decode(hm[0], off[0], vis[0])
        res['pts'][i] = cv2.perspectiveTransform(p[None].astype(np.float64), Mi)[0]
        res['conf'][i], res['visp'][i] = c, vp
        e = np.exp(sc[0] - sc[0].max()); res['scene'][i] = e / e.sum()
        res['keys_view'][i], res['quality'][i] = sigmoid(kv[0, 0]), sigmoid(q[0, 0])
        if i % 500 == 0:
            log(f'mvnet {i}/{n}  ({(i + 1) / max(1e-6, time.time() - t0):.0f} 帧/秒，{R.device})')
    fps = n / max(1e-6, time.time() - t0)
    log(f'mvnet 完成：{n} 帧，{fps:.0f} 帧/秒（{R.device}）')
    if out_path:
        np.savez(out_path, **res, fps=fps, device=R.device)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('video'); ap.add_argument('model'); ap.add_argument('out')
    a = ap.parse_args(argv)
    run(a.video, a.model, a.out)


if __name__ == '__main__':
    main()
