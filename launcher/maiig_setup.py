"""一键启动的检查与安装（只用 Python 标准库；由 maiig.bat / maiig.command / maiig.sh 调用）。

做什么：
  1. 检查 ffmpeg；缺了就说明要装什么、用什么命令，用户确认后再装（winget / Homebrew / apt / dnf / pacman）
  2. 在 ~/.maiig/venv 建一个独立的 Python 环境（不动系统的 Python），装 maiig 和依赖；已经装好就跳过
  3. 可选：GPU 路线组件（按显卡选 onnxruntime-gpu / onnxruntime-directml / onnxruntime），也要用户确认
  4. 打开 maiig 交互界面（或把命令行参数原样交给 maiig）

先把所有项目检查一遍，缺的列成一张清单（必需 / 可选、要执行的命令），只问一次：全部装 / 只装必需的 / 都不装。
不会偷偷装东西。
  python maiig_setup.py [--yes] [--check] [--required] [maiig 的参数...]
    --yes       全部装，不问
    --required  只装必需的，不问（启动脚本装完 Python 后用，因为已经问过了）
    --check     只检查、列出缺什么，不安装、不启动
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
REQUIRED_ONLY = '--required' in sys.argv          # 启动脚本刚装完 Python 时用：必需的已经问过了，不再问
PASS = [a for a in sys.argv[1:] if a not in ('--yes', '--check', '--required')]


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


def winget_links():
    """winget 装好的命令放在这里；当前窗口的 PATH 还没刷新，手动补上，省得重开窗口。"""
    if SYS == 'Windows':
        d = os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Microsoft', 'WinGet', 'Links')
        if os.path.isdir(d) and d not in os.environ.get('PATH', ''):
            os.environ['PATH'] = d + os.pathsep + os.environ.get('PATH', '')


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


def maiig_steps():
    return [[sys.executable, '-m', 'venv', VENV], [venv_python(), '-m', 'pip', 'install', '-U', 'pip'],
            [venv_python(), '-m', 'pip', 'install'] + install_source()]


def install_maiig():
    os.makedirs(BASE, exist_ok=True)
    steps = maiig_steps()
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


# ---------------------------------------------------------------- 加进 PATH（新开窗口直接输入 maiig）

BIN = os.path.join(BASE, 'bin') if SYS == 'Windows' else os.path.join(HOME, '.local', 'bin')


def _win_user_path():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment', 0, winreg.KEY_READ) as k:
        try:
            return winreg.QueryValueEx(k, 'Path')[0]
        except FileNotFoundError:
            return ''


def _rc_files():
    shell = os.path.basename(os.environ.get('SHELL', ''))
    names = ['.zshrc'] if (shell == 'zsh' or SYS == 'Darwin') else []
    names += ['.bashrc', '.profile'] if shell != 'zsh' else ['.zprofile']
    return [os.path.join(HOME, n) for n in names]


PATH_LINE = 'export PATH="$HOME/.local/bin:$PATH"  # maiig'


def path_ok():
    if SYS == 'Windows':
        shim = os.path.join(BIN, 'maiig.cmd')
        try:
            return os.path.exists(shim) and BIN.lower() in _win_user_path().lower()
        except Exception:
            return False
    shim = os.path.join(BIN, 'maiig')
    if not os.path.exists(shim):
        return False
    if BIN in os.environ.get('PATH', '').split(os.pathsep):
        return True
    return any(os.path.exists(f) and '.local/bin' in open(f, encoding='utf-8', errors='ignore').read() for f in _rc_files())


def add_to_path():
    os.makedirs(BIN, exist_ok=True)
    if SYS == 'Windows':
        open(os.path.join(BIN, 'maiig.cmd'), 'w', encoding='utf-8').write(f'@echo off\r\n"{venv_maiig()}" %*\r\n')
        import winreg, ctypes
        cur = _win_user_path()
        if BIN.lower() not in cur.lower():
            new = (cur.rstrip(';') + ';' if cur else '') + BIN
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment', 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, 'Path', 0, winreg.REG_EXPAND_SZ, new)
            try:                                       # 通知系统环境变量变了（新开的窗口就能用）
                ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, 'Environment', 2, 5000, ctypes.byref(ctypes.c_ulong()))
            except Exception:
                pass
    else:
        shim = os.path.join(BIN, 'maiig')
        if os.path.lexists(shim):
            os.remove(shim)
        os.symlink(venv_maiig(), shim)
        if BIN not in os.environ.get('PATH', '').split(os.pathsep):
            f = _rc_files()[0]
            txt = open(f, encoding='utf-8', errors='ignore').read() if os.path.exists(f) else ''
            if '.local/bin' not in txt:
                with open(f, 'a', encoding='utf-8') as fh:
                    fh.write('\n' + PATH_LINE + '\n')
    os.environ['PATH'] = BIN + os.pathsep + os.environ.get('PATH', '')
    say(f'  已加进 PATH：{BIN}（新开一个窗口就能直接输入 maiig）')
    return True


GPU_NAMES = {'nvidia': 'NVIDIA 显卡', 'apple': 'Mac M 系列芯片', 'amd': 'AMD 显卡', 'intel': 'Intel 显卡'}


def gpu_pkg(vendor):
    return {'nvidia': 'onnxruntime-gpu', 'apple': 'onnxruntime', 'amd': 'onnxruntime-directml' if SYS == 'Windows' else None,
            'intel': 'onnxruntime-directml'}.get(vendor)


def plan():
    """先把所有项目检查一遍：返回 (已就绪说明, 要装的项目)。每项：dict(name, why, cmd 说明, required, do=安装函数)。"""
    winget_links()
    ready, todo = [], []
    if ffmpeg_ok():
        ready.append('ffmpeg')
    else:
        cmd = ffmpeg_install_cmd()
        if cmd is None:
            hint = {'Windows': '没有 winget：请从 https://www.gyan.dev/ffmpeg/builds/ 下载 ffmpeg 并加入 PATH',
                    'Darwin': '没有 Homebrew：请先装 Homebrew（https://brew.sh）', 'Linux': '请用系统的包管理器安装 ffmpeg'}.get(SYS, '请安装 ffmpeg')
            todo.append(dict(name='ffmpeg', why='读写视频要用', how=hint, required=True, do=None))
        else:
            def do_ff(cmd=cmd):
                rc = run(cmd)
                winget_links()
                return rc == 0 and ffmpeg_ok()
            todo.append(dict(name='ffmpeg', why='读写视频要用', how=' '.join(cmd), required=True, do=do_ff))
    if maiig_installed():
        ready.append(f'maiig（{VENV}）')
        have_ort = subprocess.call([venv_python(), '-c', 'import onnxruntime'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    else:
        todo.append(dict(name='maiig 本体和依赖', why=f'numpy、scipy、opencv、textual，约 150 MB，装在单独的环境 {VENV}（不影响系统 Python）',
                         how='pip install ' + ' '.join(install_source()), required=True, do=install_maiig))
        have_ort = False
    if not path_ok():
        where = '用户环境变量 Path' if SYS == 'Windows' else ('~/.zshrc' if _rc_files()[0].endswith('zshrc') else '~/' + os.path.basename(_rc_files()[0]))
        todo.append(dict(name='把 maiig 加进 PATH', why=f'以后新开任何命令行窗口都能直接输入 maiig（改的是 {where}，只影响你这个用户）',
                         how=f'{BIN} 加进 PATH', required=True, do=add_to_path))
    vendor = gpu_vendor()
    pkg = gpu_pkg(vendor) if vendor else None
    skipped = _cfg().get('skip_gpu_extras')
    if pkg and not have_ort and not skipped:
        todo.append(dict(name=f'GPU 推理组件 {pkg}', why=f'检测到 {GPU_NAMES[vendor]}；模型路线要用，不装也能用 CPU 路线',
                         how=f'pip install {pkg}', required=False,
                         do=lambda pkg=pkg: run([venv_python(), '-m', 'pip', 'install', pkg]) == 0))
    elif have_ort:
        ready.append('GPU 推理组件（onnxruntime）')
    return ready, todo


def _cfg():
    import json
    try:
        return json.load(open(os.path.join(BASE, 'config.json'), encoding='utf-8'))
    except Exception:
        return {}


def _set_cfg(**kw):
    import json
    c = _cfg(); c.update(kw)
    os.makedirs(BASE, exist_ok=True)
    json.dump(c, open(os.path.join(BASE, 'config.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def ask_once(todo):
    """一次问完：Y = 全部装，r = 只装必需的，n = 都不装。返回要装的项目。"""
    req = [t for t in todo if t['required']]
    if YES or REQUIRED_ONLY:
        return todo if YES else req
    has_opt = len(req) < len(todo)
    choices = '[Y=全部装' + (' / r=只装必需的' if has_opt and req else '') + ' / n=都不装]'
    try:
        a = input(f'要现在安装吗？{choices} ').strip().lower()
    except EOFError:
        a = 'n'
    if a in ('', 'y', 'yes', '是', '好', '全部'):
        return todo
    if a in ('r', '必需', '只装必需的'):
        return req
    return []


def main():
    say('maiig 一键启动：舞萌DX录像防抖与回正')
    say(f'仓库：{REPO_URL}')
    say('')
    say('检查中…')
    ready, todo = plan()
    for r in ready:
        say(f'  ✓ {r}')
    if todo:
        say('')
        say('需要安装下面这些（一次问完，装好后直接启动）：')
        for k, t in enumerate(todo, 1):
            say(f'  {k}. [{"必需" if t["required"] else "可选"}] {t["name"]}：{t["why"]}')
            say(f'       {t["how"]}')
        manual = [t for t in todo if t['required'] and t['do'] is None]
        if CHECK_ONLY:
            say('')
            say('检查完毕。上面列出的需要安装。')
            return 1
        if manual:
            say('')
            say('有必需的组件要你手动装（见上面的说明），装好后重新运行本脚本。')
            return 1
        say('')
        chosen = ask_once(todo)
        if chosen and any(not t['required'] for t in todo) and not any(not t['required'] for t in chosen):
            _set_cfg(skip_gpu_extras=True)          # 不装可选的 GPU 组件：以后不再问（maiig model check 里还能看到）
        failed = []
        for t in chosen:
            say(f'→ 安装 {t["name"]}')
            if not t['do']():
                failed.append(t)
        missing = [t for t in todo if t['required'] and (t not in chosen or t in failed)]
        if missing:
            say('')
            say('这些必需的组件没装好，先不启动：' + '、'.join(t['name'] for t in missing))
            if any(t['name'] == 'ffmpeg' for t in missing) and SYS == 'Windows':
                say('  如果 ffmpeg 刚装好但还提示缺：关掉这个窗口，重新双击 maiig.bat')
            return 1
    elif CHECK_ONLY:
        say('检查完毕，全部就绪。')
        return 0
    say('')
    check_updates()
    say('启动 maiig …')
    return subprocess.call([venv_maiig()] + PASS)


if __name__ == '__main__':
    sys.exit(main())
