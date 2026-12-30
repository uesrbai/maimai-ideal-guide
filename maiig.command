#!/usr/bin/env bash
# maiig 一键启动（Mac）：在“访达”里双击即可。检查 Python / ffmpeg / maiig，缺什么先问你，确认后再装，然后打开界面。
# 第一次双击如果提示“无法验证开发者”：右键 -> 打开。
set -u
cd "$(dirname "$0")"

find_python() {
  for p in python3.13 python3.12 python3.11 python3.10 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      echo "$p"; return 0
    fi
  done
  return 1
}

for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$($b shellenv)"; done

EXTRA=""
PY=$(find_python) || {
  PKGS="python@3.12"; command -v ffmpeg >/dev/null || PKGS="$PKGS ffmpeg"
  echo "需要安装下面这些（一次问完，装好后直接启动）："
  command -v brew >/dev/null || echo "  · [必需] Homebrew：Mac 上最常用的软件安装工具（https://brew.sh 的官方安装命令，过程中要输入开机密码）"
  echo "  · [必需] Python 3.12：macOS 自带的 3.9 太旧"
  case "$PKGS" in *ffmpeg*) echo "  · [必需] ffmpeg：读写视频要用" ;; esac
  echo "  · [必需] maiig 本体和依赖：约 150 MB，装在 ~/.maiig/venv（不影响系统 Python）"
  echo "     brew install $PKGS；然后 pip 安装 maiig"
  read -r -p "要现在安装吗？[Y/n] " a
  case "${a:-y}" in [Yy]*|是) ;; *) exit 1 ;; esac
  if ! command -v brew >/dev/null; then
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || exit 1
    for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$($b shellenv)"; done
  fi
  brew install $PKGS || exit 1
  PY=$(find_python) || { echo "  安装后仍找不到 Python 3.10+"; exit 1; }
  EXTRA="--required"
}
"$PY" launcher/maiig_setup.py $EXTRA "$@"
echo
read -r -p "按回车关闭窗口" _
