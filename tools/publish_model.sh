#!/usr/bin/env bash
# 维护者用：把训练好的模型发布到 Release `models`，所有客户端下次启动（或 maiig update）会自动下载到 ~/.maiig/models/。
#   bash tools/publish_model.sh 模型文件...      文件名决定是哪种：
#     kpnet.onnx（GPU 路线）  yolo_pose.pt 或 best.pt（YOLO 路线）  mvnet.onnx（新视觉模型，实时模式用）
# 需要已登录的 gh（gh auth login）。发布前请先在没参与训练的视频上验收（tools/eval_e2e.py、mvnet 训练日志的验证集）。
set -euo pipefail
gh release view models >/dev/null 2>&1 || gh release create models --prerelease --title "模型（客户端自动下载）" \
  --notes "maiig 的模型：GPU 路线（kpnet.onnx）、YOLO 路线（yolo_pose.pt）、新视觉模型（mvnet.onnx，实时模式）。客户端启动时或 maiig update 自动下载到 ~/.maiig/models/。"
tmp=$(mktemp -d); files=()
for f in "$@"; do
  case "$(basename "$f")" in
    kpnet*.onnx) n=kpnet.onnx ;;
    mvnet*.onnx) n=mvnet.onnx ;;
    *.pt) n=yolo_pose.pt ;;
    *) echo "不认识的模型文件：$f（文件名要以 kpnet / mvnet 开头，或是 .pt）"; exit 1 ;;
  esac
  cp "$f" "$tmp/$n"; files+=("$tmp/$n")
done
gh release upload models "${files[@]}" --clobber
echo "已发布：$(printf '%s ' "${files[@]##*/}")"
