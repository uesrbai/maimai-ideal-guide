#!/usr/bin/env bash
# maiig 一键启动（Mac）：在“访达”里双击即可。检查 Python / ffmpeg / maiig，缺什么先问你，确认后再装，然后打开界面。
# 第一次双击如果提示“无法验证开发者”：右键 -> 打开。
set -u
cd "$(dirname "$0")"
L="${MAIIG_LANG:-${LC_ALL:-${LANG:-zh}}}"; L="${L:0:2}"; case "$L" in ja|en) ;; *) L=zh ;; esac
msg() { case "$L" in ja) echo "$2" ;; en) echo "$3" ;; *) echo "$1" ;; esac; }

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
  msg "需要安装下面这些（一次问完，装好后直接启动）：" "次のものをインストールします（質問は一度だけ、終わったらそのまま起動）：" "These need to be installed (one question, then it starts):"
  command -v brew >/dev/null || msg "  · [必需] Homebrew：Mac 上最常用的软件安装工具（https://brew.sh 的官方安装命令，过程中要输入开机密码）" "  · [必須] Homebrew：Mac の定番インストーラ（https://brew.sh の公式コマンド、途中でログインパスワードを入力）" "  · [required] Homebrew: the usual Mac installer (official command from https://brew.sh; asks for your login password)"
  msg "  · [必需] Python 3.12：macOS 自带的 3.9 太旧" "  · [必須] Python 3.12：macOS 付属の 3.9 は古すぎます" "  · [required] Python 3.12: the 3.9 that ships with macOS is too old"
  case "$PKGS" in *ffmpeg*) msg "  · [必需] ffmpeg：读写视频要用" "  · [必須] ffmpeg：動画の読み書きに必要" "  · [required] ffmpeg: needed to read and write video" ;; esac
  msg "  · [必需] maiig 本体和依赖：约 150 MB，装在 ~/.maiig/venv（不影响系统 Python）" "  · [必須] maiig 本体と依存パッケージ：約 150 MB、~/.maiig/venv に入れます" "  · [required] maiig and its dependencies: about 150 MB in ~/.maiig/venv"
  echo "     brew install $PKGS; pip install maiig"
  read -r -p "$(msg "要现在安装吗？[Y/n] " "今インストールしますか？[Y/n] " "Install now? [Y/n] ")" a
  case "${a:-y}" in [Yy]*|是|はい) ;; *) exit 1 ;; esac
  if ! command -v brew >/dev/null; then
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || exit 1
    for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$($b shellenv)"; done
  fi
  brew install $PKGS || exit 1
  PY=$(find_python) || { msg "  安装后仍找不到 Python 3.10+" "  インストール後も Python 3.10+ が見つかりません" "  Python 3.10+ still not found after installing"; exit 1; }
  EXTRA="--required"
}
"$PY" launcher/maiig_setup.py $EXTRA "$@"
echo
read -r -p "$(msg "按回车关闭窗口" "Enter で閉じます" "Press Enter to close")" _
