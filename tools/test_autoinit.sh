#!/bin/bash
# 自动初始化回归测试（不需要原片）。DATASET 是 YOLO 训练集目录（含 images/ labels/）。
# 1) 留一法评估（单帧粗定位、挑参考帧、端到端模拟校准）；2) 5044 伪视频端到端：track.py auto -> calibrate.py
# 验收：两项里“校准后”8 点误差中位都应 ≤ 8px（1080 宽）。
set -e
DATASET=${1:?usage: tools/test_autoinit.sh DATASET_DIR [WORKDIR]}
WORK=${2:-/tmp/maimai_autoinit_test}
HERE=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$WORK"
python3 -W ignore "$HERE/tools/eval_autoinit.py" "$DATASET" --step 3
python3 "$HERE/tools/make_fake_video.py" "$DATASET" IMG_5044 "$WORK/fake5044.mp4" "$WORK/gt5044.npy"
(cd "$WORK" && python3 -W ignore "$HERE/maimai_rectify/track.py" fake5044.mp4 auto track.npz | grep -v '^  frame')
(cd "$WORK" && python3 -W ignore "$HERE/maimai_rectify/calibrate.py" fake5044.mp4 track.npz track_cal.npz --debug cal.jpg | grep -v 'iter ')
python3 "$HERE/tools/compare_track.py" "$WORK/gt5044.npy" "$WORK/track.npz" "$WORK/track_cal.npz"
