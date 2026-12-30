#!/usr/bin/env bash
# maiig 一键启动（Linux）：检查 Python / ffmpeg / maiig，缺什么先问你，确认后再装，然后打开界面。
# 用法：bash maiig.sh            （也可以加 maiig 的参数，比如 bash maiig.sh run 视频.mp4）
#       bash maiig.sh --check    只检查，不安装
set -u
cd "$(dirname "$0")"
L="${MAIIG_LANG:-${LC_ALL:-${LANG:-zh}}}"; L="${L:0:2}"; case "$L" in ja|en) ;; *) L=zh ;; esac
msg() { case "$L" in ja) echo "$2" ;; en) echo "$3" ;; *) echo "$1" ;; esac; }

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
  else msg "✗ 没找到 Python 3.10 或更新的版本：请用系统的包管理器安装后重新运行" "✗ Python 3.10 以上が見つかりません：パッケージマネージャで入れてから再実行してください" "✗ Python 3.10+ not found: install it with your package manager and run again"; exit 1; fi
  msg "需要安装下面这些（一次问完，装好后直接启动）：" "次のものをインストールします（質問は一度だけ、終わったらそのまま起動）：" "These need to be installed (one question, then it starts):"
  msg "  · [必需] Python 3：运行 maiig 要用" "  · [必須] Python 3：maiig の実行に必要" "  · [required] Python 3: needed to run maiig"
  [ -n "$FF" ] && msg "  · [必需] ffmpeg：读写视频要用" "  · [必須] ffmpeg：動画の読み書きに必要" "  · [required] ffmpeg: needed to read and write video"
  msg "  · [必需] maiig 本体和依赖：约 150 MB，装在 ~/.maiig/venv（不影响系统 Python）" "  · [必須] maiig 本体と依存パッケージ：約 150 MB、~/.maiig/venv に入れます（システムの Python には影響しません）" "  · [required] maiig and its dependencies: about 150 MB in ~/.maiig/venv (system Python untouched)"
  echo "     $CMD; pip install maiig"
  read -r -p "$(msg "要现在安装吗？[Y/n] " "今インストールしますか？[Y/n] " "Install now? [Y/n] ")" a
  case "${a:-y}" in [Yy]*|是|はい) $CMD || exit 1 ;; *) exit 1 ;; esac
  PY=$(find_python) || { msg "  安装后仍找不到 Python 3.10+" "  インストール後も Python 3.10+ が見つかりません" "  Python 3.10+ still not found after installing"; exit 1; }
  EXTRA="--required"
}
exec "$PY" launcher/maiig_setup.py $EXTRA "$@"
