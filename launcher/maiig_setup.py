"""一键启动的检查与安装（只用 Python 标准库；由 maiig.bat / maiig.command / maiig.sh 调用）。

做什么：
  1. 检查 ffmpeg；缺了就说明要装什么、用什么命令，用户确认后再装（winget / Homebrew / apt / dnf / pacman）
  2. 在 ~/.maiig/venv 建一个独立的 Python 环境（不动系统的 Python），装 maiig 和依赖；已经装好就跳过
  3. 可选：GPU 路线组件（按显卡选 onnxruntime-gpu / onnxruntime-directml / onnxruntime），也要用户确认
  4. 打开 maiig 交互界面（或把命令行参数原样交给 maiig）

每一项安装前都会列出要执行的命令并询问；回答 n 就跳过，不会偷偷装东西。
  python maiig_setup.py [--yes] [--check] [maiig 的参数...]
    --yes    所有询问都回答“是”（给熟悉的用户 / 脚本用）
    --check  只检查、列出缺什么，不安装、不启动
"""
import os, platform, shutil, subprocess, sys

REPO_URL = 'https://github.com/uesrbai/maimai-ideal-guide'
HOME = os.path.expanduser('~')
BASE = os.path.join(HOME, '.maiig')
VENV = os.path.join(BASE, 'venv')
SYS = platform.system()          # Windows / Darwin / Linux
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)      # 脚本在仓库里时，从本地装（改了代码立即生效）
YES = '--yes' in sys.argv
CHECK_ONLY = '--check' in sys.argv
PASS = [a for a in sys.argv[1:] if a not in ('--yes', '--check')]


def say(s=''):
    print(s, flush=True)


def ask(q, default_yes=True):
    if YES:
        say(f'{q} [自动：是]')
        return True
    try:
        a = input(f'{q} [{"Y/n" if default_yes else "y/N"}] ').strip().lower()
    except EOFError:
        return False
    return (a in ('', 'y', 'yes', '是', '好')) if default_yes else a in ('y', 'yes', '是', '好')


def run(cmd, **kw):
    say('  $ ' + ' '.join(cmd))
    return subprocess.call(cmd, **kw)


def venv_python():
    return os.path.join(VENV, 'Scripts', 'python.exe') if SYS == 'Windows' else os.path.join(VENV, 'bin', 'python')


def venv_maiig():
    return os.path.join(VENV, 'Scripts', 'maiig.exe') if SYS == 'Windows' else os.path.join(VENV, 'bin', 'maiig')


# ---------------------------------------------------------------- ffmpeg

def ffmpeg_ok():
    return shutil.which('ffmpeg') is not None and shutil.which('ffprobe') is not None


def ffmpeg_install_cmd():
    if SYS == 'Windows' and shutil.which('winget'):
        return ['winget', 'install', '-e', '--id', 'Gyan.FFmpeg', '--accept-package-agreements', '--accept-source-agreements']
    if SYS == 'Darwin' and shutil.which('brew'):
        return ['brew', 'install', 'ffmpeg']
    if SYS == 'Linux':
        sudo = [] if os.geteuid() == 0 else ['sudo']
        for pm, cmd in (('apt-get', ['apt-get', 'install', '-y', 'ffmpeg']), ('dnf', ['dnf', 'install', '-y', 'ffmpeg']),
                        ('pacman', ['pacman', '-S', '--noconfirm', 'ffmpeg']), ('zypper', ['zypper', 'install', '-y', 'ffmpeg'])):
            if shutil.which(pm):
                return sudo + cmd
    return None


def ensure_ffmpeg():
    if ffmpeg_ok():
        say('✓ ffmpeg 已安装')
        return True
    say('✗ 缺 ffmpeg（视频读写要用）')
    cmd = ffmpeg_install_cmd()
    if cmd is None:
        hint = {'Windows': '请先安装 winget（Windows 10/11 的“应用安装程序”），或从 https://www.gyan.dev/ffmpeg/builds/ 下载并加入 PATH',
                'Darwin': '请先安装 Homebrew（https://brew.sh），再重新运行本脚本',
                'Linux': '请用系统的包管理器安装 ffmpeg'}.get(SYS, '请安装 ffmpeg 并加入 PATH')
        say('  ' + hint)
        return False
    if CHECK_ONLY:
        say('  安装命令：' + ' '.join(cmd))
        return False
    if not ask(f'  要现在安装 ffmpeg 吗？将执行：{" ".join(cmd)}'):
        return False
    rc = run(cmd)
    if SYS == 'Windows' and rc == 0 and not ffmpeg_ok():
        say('  ffmpeg 装好了，但当前窗口还看不到它：请关掉这个窗口，重新双击 maiig.bat')
        return False
    return ffmpeg_ok()


# ---------------------------------------------------------------- maiig 本体

def maiig_installed():
    if not os.path.exists(venv_python()):
        return False
    return subprocess.call([venv_python(), '-c', 'import maimai_rectify, cv2, numpy, scipy, textual'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0


def install_source():
    """脚本所在目录是 git 仓库（开发者）：装本地源码（可编辑）；否则装 GitHub main 分支最新源码包（不需要 git，之后能自动更新）。"""
    if os.path.isdir(os.path.join(REPO, '.git')):
        return ['-e', REPO]
    return [f'{REPO_URL}/archive/refs/heads/main.zip']


def ensure_maiig():
    if maiig_installed():
        say(f'✓ maiig 已安装（{VENV}）')
        return True
    say('✗ maiig 还没装')
    steps = [[sys.executable, '-m', 'venv', VENV], [venv_python(), '-m', 'pip', 'install', '-U', 'pip'],
             [venv_python(), '-m', 'pip', 'install'] + install_source()]
    if CHECK_ONLY:
        for c in steps:
            say('  安装命令：' + ' '.join(c))
        return False
    say(f'  会在 {VENV} 建一个独立的 Python 环境（不影响系统里的 Python），然后装 maiig 和依赖（numpy、scipy、opencv、textual，约 150 MB）。')
    if not ask('  要现在安装吗？'):
        return False
    os.makedirs(BASE, exist_ok=True)
    if not os.path.exists(venv_python()) and run(steps[0]) != 0:
        say('  建环境失败。Linux 上可能缺 python3-venv：sudo apt-get install python3-venv')
        return False
    for c in steps[1:]:
        if run(c) != 0:
            say('  安装失败，见上面的错误信息')
            return False
    if maiig_installed():
        subprocess.call([venv_python(), '-c', 'from maimai_rectify import updater; updater.record_install(); updater.mark_checked()'])
        return True
    return False


def check_updates():
    """按设置（~/.maiig/config.json：ask 先问 / auto 自动 / off 不查）检查程序和模型更新；连不上网就跳过。"""
    if CHECK_ONLY:
        return
    rc = subprocess.call([venv_python(), '-m', 'maimai_rectify.updater', '--startup'] + (['--yes'] if YES else []))
    if rc == 3:
        say('已更新到最新版本')


# ---------------------------------------------------------------- GPU 路线（可选）

def gpu_vendor():
    if SYS == 'Darwin' and platform.machine() == 'arm64':
        return 'apple'
    if shutil.which('nvidia-smi'):
        return 'nvidia'
    if SYS == 'Windows':
        try:
            out = subprocess.run(['powershell', '-NoProfile', '-Command',
                                  '(Get-CimInstance Win32_VideoController).Name'], capture_output=True, text=True, timeout=20).stdout
            if 'AMD' in out or 'Radeon' in out:
                return 'amd'
            if 'Intel' in out:
                return 'intel'
        except Exception:
            pass
    if SYS == 'Linux' and (shutil.which('rocminfo') or os.path.exists('/opt/rocm')):
        return 'amd'
    return None


def ensure_gpu_extras():
    vendor = gpu_vendor()
    if vendor is None:
        return
    pkg = {'nvidia': 'onnxruntime-gpu', 'apple': 'onnxruntime',
           'amd': 'onnxruntime-directml' if SYS == 'Windows' else 'onnxruntime-rocm',
           'intel': 'onnxruntime-directml'}[vendor]
    have = subprocess.call([venv_python(), '-c', 'import onnxruntime'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    if have:
        say('✓ GPU 路线推理组件（onnxruntime）已安装')
        return
    name = {'nvidia': 'NVIDIA 显卡', 'apple': 'Mac M 系列芯片', 'amd': 'AMD 显卡', 'intel': 'Intel 显卡'}[vendor]
    say(f'· 检测到 {name}。GPU 路线（关键点模型）还需要推理组件 {pkg}（可选，不装也能用 CPU 路线）')
    if CHECK_ONLY:
        return
    if pkg == 'onnxruntime-rocm':
        say('  AMD（Linux）的 ROCm 版 onnxruntime 需要按 ROCm 版本单独安装，见 https://onnxruntime.ai ；先跳过')
        return
    if ask(f'  要装 {pkg} 吗？', default_yes=False):
        run([venv_python(), '-m', 'pip', 'install', pkg])


def main():
    say('maiig 一键启动：舞萌DX录像防抖与回正')
    say(f'仓库：{REPO_URL}')
    say('')
    ok = ensure_ffmpeg()
    ok = ensure_maiig() and ok
    if ok and not CHECK_ONLY:
        ensure_gpu_extras()
    say('')
    if CHECK_ONLY:
        say('检查完毕。' + ('全部就绪。' if ok else '上面打 ✗ 的需要安装。'))
        return 0 if ok else 1
    if not ok:
        say('还有组件没装好，所以先不启动。装好后重新运行本脚本。')
        return 1
    check_updates()
    say('启动 maiig …')
    return subprocess.call([venv_maiig()] + PASS)


if __name__ == '__main__':
    sys.exit(main())
