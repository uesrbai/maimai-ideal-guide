#!/usr/bin/env bash
# 维护者用：把训练好的模型发布到 Release `models`，所有客户端下次启动（或 maiig update）会自动下载。
#   bash tools/publish_model.sh maiig_model/kpnet.onnx [maiig_yolo/yolo/weights/best.pt]
# 需要已登录的 gh（gh auth login）。发布前请先在几段没参与训练的视频上验收（tools/eval_e2e.py）。
set -euo pipefail
gh release view models >/dev/null 2>&1 || gh release create models --prerelease --title "模型（客户端自动下载）" \
  --notes "maiig 的 GPU 路线（kpnet.onnx）和 YOLO 路线（yolo_pose.pt）模型。客户端启动时或 maiig update 自动下载到 ~/.maiig/models/。"
tmp=$(mktemp -d)
cp "$1" "$tmp/kpnet.onnx"; files=("$tmp/kpnet.onnx")
if [ $# -ge 2 ]; then cp "$2" "$tmp/yolo_pose.pt"; files+=("$tmp/yolo_pose.pt"); fi
gh release upload models "${files[@]}" --clobber
echo "已发布：$(printf '%s ' "${files[@]##*/}")"
