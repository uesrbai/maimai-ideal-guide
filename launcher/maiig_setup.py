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

# Windows 控制台默认不是 UTF-8（中文系统 GBK、英文系统 cp1252），打印 ✓ 等字符会崩：切到 UTF-8，实在打不出的字换成 ?
if os.name == 'nt':
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

REPO_URL = 'https://github.com/uesrbai/maimai-ideal-guide'
HOME = os.path.expanduser('~')
BASE = os.path.join(HOME, '.maiig')
VENV = os.path.join(BASE, 'venv')
SYS = platform.system()          # Windows / Darwin / Linux
FROZEN = getattr(sys, 'frozen', False)     # 打包成 Windows 安装程序 maiig-setup.exe（PyInstaller）时
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = sys._MEIPASS if FROZEN else os.path.dirname(HERE)      # 脚本在仓库里时，从本地装（改了代码立即生效）
YES = '--yes' in sys.argv
CHECK_ONLY = '--check' in sys.argv
REQUIRED_ONLY = '--required' in sys.argv          # 启动脚本刚装完 Python 时用：必需的已经问过了，不再问
UNINSTALL = '--uninstall' in sys.argv
PASS = [a for a in sys.argv[1:] if a not in ('--yes', '--check', '--required', '--uninstall')]

# ---------------------------------------------------------------- 三种语言（中文 / 日本語 / English）

def _lang():
    try:
        sys.path.insert(0, os.path.join(REPO, 'maimai_rectify'))
        import i18n
        return i18n.get_lang()
    except Exception:
        return 'zh'


LANG = _lang()
MSG = {
    'auto_yes': ('[自动：是]', '[自動：はい]', '[auto: yes]'),
    'venv_fail': ('  建环境失败。Linux 上可能缺 python3-venv：sudo apt-get install python3-venv', '  環境の作成に失敗しました。Linux では python3-venv が必要かもしれません：sudo apt-get install python3-venv',
                  '  Could not create the environment. On Linux you may need python3-venv: sudo apt-get install python3-venv'),
    'install_fail': ('  安装失败，见上面的错误信息', '  インストールに失敗しました。上のエラーを確認してください', '  Installation failed; see the error above'),
    'updated': ('已更新到最新版本', '最新版に更新しました', 'Updated to the latest version'),
    'path_done': ('  已加进 PATH：{bin}（新开一个窗口就能直接输入 maiig）', '  PATH に追加しました：{bin}（新しいウィンドウで maiig と入力できます）',
                  '  Added to PATH: {bin} (open a new window and type maiig)'),
    'ff_hint_win': ('没有 winget：请从 https://www.gyan.dev/ffmpeg/builds/ 下载 ffmpeg 并加入 PATH', 'winget がありません：https://www.gyan.dev/ffmpeg/builds/ から ffmpeg を入手して PATH に追加してください',
                    'No winget: download ffmpeg from https://www.gyan.dev/ffmpeg/builds/ and add it to PATH'),
    'ff_hint_mac': ('没有 Homebrew：请先装 Homebrew（https://brew.sh）', 'Homebrew がありません：先に Homebrew（https://brew.sh）を入れてください', 'No Homebrew: install Homebrew first (https://brew.sh)'),
    'ff_hint_linux': ('请用系统的包管理器安装 ffmpeg', 'システムのパッケージマネージャで ffmpeg を入れてください', 'Install ffmpeg with your system package manager'),
    'ff_why': ('读写视频要用', '動画の読み書きに必要', 'needed to read and write video'),
    'maiig_name': ('maiig 本体和依赖', 'maiig 本体と依存パッケージ', 'maiig and its dependencies'),
    'maiig_why': ('numpy、scipy、opencv、textual，约 150 MB，装在单独的环境 {venv}（不影响系统 Python）', 'numpy・scipy・opencv・textual、約 150 MB。専用環境 {venv} に入れます（システムの Python には影響しません）',
                  'numpy, scipy, opencv, textual, about 150 MB, in a separate environment {venv} (your system Python is untouched)'),
    'path_name': ('把 maiig 加进 PATH', 'maiig を PATH に追加', 'Add maiig to PATH'),
    'path_why': ('以后新开任何命令行窗口都能直接输入 maiig（改的是 {where}，只影响你这个用户）', '新しいコマンドウィンドウでいつでも maiig と入力できるようにします（{where} を変更、このユーザーだけ）',
                 'type maiig in any new terminal window (changes {where}, for your user only)'),
    'path_how': ('{bin} 加进 PATH', '{bin} を PATH に追加', 'add {bin} to PATH'),
    'win_env': ('用户环境变量 Path', 'ユーザー環境変数 Path', 'the user Path environment variable'),
    'gpu_name': ('GPU 推理组件 {pkg}', 'GPU 推論コンポーネント {pkg}', 'GPU inference component {pkg}'),
    'gpu_why': ('检测到 {gpu}；模型路线要用，不装也能用 CPU 路线', '{gpu} を検出。モデルルートで使います（なくても CPU ルートは使えます）', 'detected {gpu}; used by the model route (the CPU route works without it)'),
    'sep': ('：', '：', ': '),
    'gpu_nvidia': ('NVIDIA 显卡', 'NVIDIA GPU', 'an NVIDIA GPU'), 'gpu_apple': ('Mac M 系列芯片', 'Apple M シリーズ', 'an Apple M-series chip'),
    'gpu_amd': ('AMD 显卡', 'AMD GPU', 'an AMD GPU'), 'gpu_intel': ('Intel 显卡', 'Intel GPU', 'an Intel GPU'),
    'ask': ('要现在安装吗？', '今インストールしますか？', 'Install now?'),
    'opt_all': ('Y=全部装', 'Y=すべて', 'Y=all'), 'opt_req': (' / r=只装必需的', ' / r=必須のみ', ' / r=required only'), 'opt_none': (' / n=都不装', ' / n=何もしない', ' / n=none'),
    'title': ('maiig 一键启动：舞萌DX录像防抖与回正', 'maiig ワンクリック起動：maimai DX 録画の手ぶれ補正・正面補正', 'maiig launcher: maimai DX video stabilization and rectification'),
    'repo': ('仓库：{url}', 'リポジトリ：{url}', 'Repository: {url}'),
    'checking': ('检查中…', '確認中…', 'Checking…'),
    'need': ('需要安装下面这些（一次问完，装好后直接启动）：', '次のものをインストールします（質問は一度だけ、終わったらそのまま起動）：', 'These need to be installed (one question, then it starts):'),
    'req': ('必需', '必須', 'required'), 'opt': ('可选', '任意', 'optional'),
    'check_done_missing': ('检查完毕。上面列出的需要安装。', '確認完了。上の項目のインストールが必要です。', 'Check done. The items above need installing.'),
    'manual': ('有必需的组件要你手动装（见上面的说明），装好后重新运行本脚本。', '手動で入れる必要がある必須コンポーネントがあります（上の説明を参照）。入れたらもう一度実行してください。',
               'Some required components must be installed by hand (see above); run this script again afterwards.'),
    'installing': ('→ 安装 {x}', '→ インストール：{x}', '→ Installing {x}'),
    'missing': ('这些必需的组件没装好，先不启动：', '必須コンポーネントが入っていないため起動しません：', 'Not starting; these required components are missing: '),
    'ff_reopen': ('  如果 ffmpeg 刚装好但还提示缺：关掉这个窗口，重新双击 maiig.bat', '  ffmpeg を入れた直後なのに足りないと出る場合：このウィンドウを閉じて maiig.bat をもう一度ダブルクリック',
                  '  If ffmpeg was just installed but still shows as missing: close this window and double-click maiig.bat again'),
    'all_ok': ('检查完毕，全部就绪。', '確認完了。すべて準備できています。', 'Check done. Everything is ready.'),
    'py_why': ('运行 maiig 要用（装好后 maiig 在自己单独的环境里，不影响别的软件）', 'maiig の実行に必要（maiig は専用環境に入り、他のソフトに影響しません）',
               'needed to run maiig (maiig gets its own environment; other software is unaffected)'),
    'py_manual': ('没有 winget：请从 https://www.python.org/downloads/ 安装 Python 3.12（勾选 Add python.exe to PATH）', 'winget がありません：https://www.python.org/downloads/ から Python 3.12 を入れてください',
                  'No winget: install Python 3.12 from https://www.python.org/downloads/ (tick Add python.exe to PATH)'),
    'ytdlp_why': ('可选：直接贴 B 站 / YouTube 等视频网站的链接时用来下载（只下载你有权使用的视频）', '任意：YouTube / bilibili などのリンクを貼ったときのダウンロードに使用',
                  'optional: downloads videos when you paste a YouTube / bilibili link (only videos you may use)'),
    'close': ('按回车关闭窗口', 'Enter で閉じます', 'Press Enter to close'),
    'starting': ('启动 maiig …', 'maiig を起動します…', 'Starting maiig…'),
}
_I = {'zh': 0, 'ja': 1, 'en': 2}


def _(key, **kw):
    v = MSG.get(key)
    s = v[_I.get(LANG, 0)] if v else key
    return s.format(**kw) if kw else s



def say(s=''):
    print(s, flush=True)


def ask(q, default_yes=True):
    if YES:
        say(f'{q} {_("auto_yes")}')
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


def _py_ok(cmd):
    try:
        return subprocess.call(cmd + ['-c', 'import sys, venv; sys.exit(0 if sys.version_info >= (3, 10) else 1)'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20) == 0
    except Exception:
        return False


def system_python():
    """用来建 ~/.maiig/venv 的 Python。脚本本身就跑在 Python 里时用它；打包成 exe 时去找系统里装的 Python 3.10+。"""
    if not FROZEN:
        return [sys.executable]
    la = os.environ.get('LOCALAPPDATA', '')
    cands = [['py', '-3.12'], ['py', '-3'], ['python']] + [[os.path.join(la, 'Programs', 'Python', f'Python3{v}', 'python.exe')]
                                                          for v in (13, 12, 11, 10)]
    for c in cands:
        if (os.path.isabs(c[0]) and not os.path.isfile(c[0])) or (not os.path.isabs(c[0]) and not shutil.which(c[0])):
            continue
        if 'WindowsApps' in (shutil.which(c[0]) or ''):        # 微软商店的占位 python.exe，不是真的 Python
            continue
        if _py_ok(c):
            return c
    return None


def install_python():
    rc = run(['winget', 'install', '-e', '--id', 'Python.Python.3.12', '--accept-package-agreements', '--accept-source-agreements'])
    return rc == 0 and system_python() is not None


def maiig_steps():
    return [(system_python() or ['python']) + ['-m', 'venv', VENV], [venv_python(), '-m', 'pip', 'install', '-U', 'pip'],
            [venv_python(), '-m', 'pip', 'install'] + install_source()]


def install_maiig():
    os.makedirs(BASE, exist_ok=True)
    steps = maiig_steps()
    if not os.path.exists(venv_python()) and run(steps[0]) != 0:
        say(_('venv_fail'))
        return False
    for c in steps[1:]:
        if run(c) != 0:
            say(_('install_fail'))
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
        say(_('updated'))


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
    say(_('path_done', bin=BIN))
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
            hint = {'Windows': _('ff_hint_win'), 'Darwin': _('ff_hint_mac'), 'Linux': _('ff_hint_linux')}.get(SYS, _('ff_hint_linux'))
            todo.append(dict(name='ffmpeg', why=_('ff_why'), how=hint, required=True, do=None))
        else:
            def do_ff(cmd=cmd):
                rc = run(cmd)
                winget_links()
                return rc == 0 and ffmpeg_ok()
            todo.append(dict(name='ffmpeg', why=_('ff_why'), how=' '.join(cmd), required=True, do=do_ff))
    if FROZEN and not maiig_installed():
        if system_python():
            ready.append('Python ' + ' '.join(system_python()))
        elif shutil.which('winget'):
            todo.append(dict(name='Python 3.12', why=_('py_why'), how='winget install Python.Python.3.12', required=True, do=install_python))
        else:
            todo.append(dict(name='Python 3.12', why=_('py_why'), how=_('py_manual'), required=True, do=None))
    if maiig_installed():
        ready.append(f'maiig（{VENV}）')
        have_ort = subprocess.call([venv_python(), '-c', 'import onnxruntime'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    else:
        todo.append(dict(name=_('maiig_name'), why=_('maiig_why', venv=VENV),
                         how='pip install ' + ' '.join(install_source()), required=True, do=install_maiig))
        have_ort = False
    if not path_ok():
        where = _('win_env') if SYS == 'Windows' else ('~/.zshrc' if _rc_files()[0].endswith('zshrc') else '~/' + os.path.basename(_rc_files()[0]))
        todo.append(dict(name=_('path_name'), why=_('path_why', where=where),
                         how=_('path_how', bin=BIN), required=True, do=add_to_path))
    vendor = gpu_vendor()
    pkg = gpu_pkg(vendor) if vendor else None
    skipped = _cfg().get('skip_gpu_extras')
    if pkg and not have_ort and not skipped:
        todo.append(dict(name=_('gpu_name', pkg=pkg), why=_('gpu_why', gpu=_('gpu_' + vendor)),
                         how=f'pip install {pkg}', required=False,
                         do=lambda pkg=pkg: run([venv_python(), '-m', 'pip', 'install', pkg]) == 0))
    elif have_ort:
        ready.append('GPU 推理组件（onnxruntime）')
    have_ytdlp = os.path.exists(venv_python()) and subprocess.call([venv_python(), '-c', 'import yt_dlp'], stdout=subprocess.DEVNULL,
                                                                    stderr=subprocess.DEVNULL) == 0
    if not have_ytdlp and not _cfg().get('skip_ytdlp'):
        todo.append(dict(name='yt-dlp', why=_('ytdlp_why'), how='pip install yt-dlp', required=False,
                         do=lambda: run([venv_python(), '-m', 'pip', 'install', 'yt-dlp']) == 0))
    elif have_ytdlp:
        ready.append('yt-dlp')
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
    choices = '[' + _('opt_all') + (_('opt_req') if has_opt and req else '') + _('opt_none') + ']'
    try:
        a = input(f'{_("ask")}{choices} ').strip().lower()
    except EOFError:
        a = 'n'
    if a in ('', 'y', 'yes', '是', '好', '全部', 'はい', 'すべて'):
        return todo
    if a in ('r', '必需', '只装必需的', '必須'):
        return req
    return []


def main():
    say(_('title'))
    say(_('repo', url=REPO_URL))
    say('')
    say(_('checking'))
    ready, todo = plan()
    for r in ready:
        say(f'  ✓ {r}')
    if todo:
        say('')
        say(_('need'))
        for k, t in enumerate(todo, 1):
            say(f'  {k}. [{_("req") if t["required"] else _("opt")}] {t["name"]}{_("sep")}{t["why"]}')
            say(f'       {t["how"]}')
        manual = [t for t in todo if t['required'] and t['do'] is None]
        if CHECK_ONLY:
            say('')
            say(_('check_done_missing'))
            return 1
        if manual:
            say('')
            say(_('manual'))
            return 1
        say('')
        chosen = ask_once(todo)
        if chosen and any(not t['required'] for t in todo) and not any(not t['required'] for t in chosen):
            _set_cfg(skip_gpu_extras=True, skip_ytdlp=True)          # 不装可选的 GPU 组件：以后不再问（maiig model check 里还能看到）
        failed = []
        for t in chosen:
            say(_('installing', x=t['name']))
            if not t['do']():
                failed.append(t)
        missing = [t for t in todo if t['required'] and (t not in chosen or t in failed)]
        if missing:
            say('')
            say(_('missing') + ', '.join(t['name'] for t in missing))
            if any(t['name'] == 'ffmpeg' for t in missing) and SYS == 'Windows':
                say(_('ff_reopen'))
            return 1
    elif CHECK_ONLY:
        say(_('all_ok'))
        return 0
    say('')
    check_updates()
    say(_('starting'))
    return subprocess.call([venv_maiig()] + PASS)


def entry():
    if UNINSTALL:
        sys.path.insert(0, os.path.join(REPO, 'maimai_rectify'))
        import uninstall
        rc = uninstall.main(YES)
    else:
        try:
            rc = main()
        except KeyboardInterrupt:
            rc = 1
    if FROZEN:                     # 双击 exe 打开的窗口：结束后停一下，别一闪就关
        try:
            input(_('close'))
        except Exception:
            pass
    return rc


if __name__ == '__main__':
    sys.exit(entry())
