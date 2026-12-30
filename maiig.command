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

PY=$(find_python) || {
  echo "✗ 没找到 Python 3.10 或更新的版本（macOS 自带的是 3.9，太旧）"
  if ! command -v brew >/dev/null; then
    echo "  需要先装 Homebrew（Mac 上最常用的软件安装工具，https://brew.sh）"
    read -r -p "  要现在安装 Homebrew 吗？会执行 brew.sh 上的官方安装命令，过程中要输入开机密码 [Y/n] " a
    case "${a:-y}" in [Yy]*|是) /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || exit 1 ;; *) exit 1 ;; esac
    for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$($b shellenv)"; done
  fi
  read -r -p "  要现在用 Homebrew 安装 Python 3.12 吗？将执行：brew install python@3.12 [Y/n] " a
  case "${a:-y}" in [Yy]*|是) brew install python@3.12 || exit 1 ;; *) exit 1 ;; esac
  PY=$(find_python) || { echo "  安装后仍找不到 Python 3.10+"; exit 1; }
}
"$PY" launcher/maiig_setup.py "$@"
echo
read -r -p "按回车关闭窗口" _
