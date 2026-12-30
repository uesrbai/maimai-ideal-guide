#!/usr/bin/env bash
# maiig 一键启动（Linux）：检查 Python / ffmpeg / maiig，缺什么先问你，确认后再装，然后打开界面。
# 用法：bash maiig.sh            （也可以加 maiig 的参数，比如 bash maiig.sh run 视频.mp4）
#       bash maiig.sh --check    只检查，不安装
set -u
cd "$(dirname "$0")"

find_python() {
  for p in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      echo "$p"; return 0
    fi
  done
  return 1
}

EXTRA=""
PY=$(find_python) || {
  SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"
  FF=""; command -v ffmpeg >/dev/null || FF=" ffmpeg"
  if command -v apt-get >/dev/null; then CMD="$SUDO apt-get install -y python3 python3-venv python3-pip$FF"
  elif command -v dnf >/dev/null; then CMD="$SUDO dnf install -y python3 python3-pip$FF"
  elif command -v pacman >/dev/null; then CMD="$SUDO pacman -S --noconfirm python python-pip$FF"
  else echo "✗ 没找到 Python 3.10 或更新的版本：请用系统的包管理器安装后重新运行"; exit 1; fi
  echo "需要安装下面这些（一次问完，装好后直接启动）："
  echo "  1. [必需] Python 3：运行 maiig 要用"
  [ -n "$FF" ] && echo "  2. [必需] ffmpeg：读写视频要用"
  echo "  · [必需] maiig 本体和依赖：约 150 MB，装在 ~/.maiig/venv（不影响系统 Python）"
  echo "     $CMD；然后 pip 安装 maiig"
  read -r -p "要现在安装吗？[Y/n] " a
  case "${a:-y}" in [Yy]*|是) $CMD || exit 1 ;; *) exit 1 ;; esac
  PY=$(find_python) || { echo "  安装后仍找不到 Python 3.10+"; exit 1; }
  EXTRA="--required"
}
exec "$PY" launcher/maiig_setup.py $EXTRA "$@"
