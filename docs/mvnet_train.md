# 在自己电脑上训练新视觉模型（mvnet）

[项目首页](../README.md) · [交接文档](HANDOFF.md) · [开发记录](dev_log_README.md)

mvnet 只负责“找点 + 打分”（8 个判定点、8 个按键、看不看得到、画面类型、可靠度）；透视、平滑、出片仍用算法。
实时模式（`maiig live`）的回正要用它。训练数据从完整流程跑完的结果自动生成，不用手标。

## 需要什么

- Mac（M 系列芯片）、NVIDIA 或 AMD 显卡的电脑；没有显卡也能用 CPU 训练，只是慢很多。
- **不需要任何证书**：证书只在把软件打包发给别人时才用，自己训练用不上。
- 视频越多越好：不同机位（正、斜、近拍）、不同皮肤、不同光线。每段最好 1 分钟以上，用手机相册里的原片（聊天软件压缩过的副本精度差）。

## 步骤

1. 装训练用的库（一次）：

```bash
pip install torch onnx onnxruntime
```

2. 每段视频用完整流程跑一遍，得到锁定结果（CPU 路线，一段 3 分钟的视频大约 20～40 分钟）：

```bash
maiig run 视频1.mov -o runs/v1 -m stab
```

   跑完用 `maiig metric runs/v1` 或看对比视频确认没锁错；锁错的那段不要拿来训练（标注会是错的）。

3. 生成训练片段（每 3 帧取 1 个，3 分钟视频约 1900 个，约 750 MB）：

```bash
maiig model mv-data mvdata runs/v1 runs/v2 runs/v3
```

4. 训练。留一段视频不参加训练、只用来评估（`--val` 填它的输出目录名），这样得到的误差才是“没见过的视频”上的：

```bash
maiig model mv-train mvdata mvnet_out --val v3 --epochs 40
```

   会自动用 Mac 的显卡（mps）或 NVIDIA / AMD；每轮打印验证集上判定点、按键的误差（换算到 1080 宽的像素）、可见度和画面类型准确率。
   `--max-minutes 120` 可以限制时长。中途停了也没关系，`mvnet_out/best.pt` 是目前最好的一版。

5. 装上（实时模式会自动用它）：

```bash
maiig model mv-install mvnet_out/mvnet.onnx
```

## 看结果

- 训练日志里“验证 判定点 p50 / p90”：越小越好。离线完整流程的精度大约是 1～2 px。
- 实时模式试一段：`maiig live 视频 --mode buttons --out 试.mp4 --fast`，看成品，再看 `试_events.jsonl` 里“识别不可靠、用前后帧补”的总时长。
