"""卸载 maiig（只用 Python 标准库）：`maiig uninstall`，或 Windows 安装程序 `maiig-setup.exe --uninstall`。

删掉的：~/.maiig（独立的 Python 环境、模型、设置、更新记录）、PATH 里加的 maiig 入口。
不删的：你出好的成品（maiig_out 等输出目录）、ffmpeg 和 Python（可能别的软件也在用）。
"""
import os, platform, shutil, subprocess, sys

HOME = os.path.expanduser('~')
BASE = os.path.join(HOME, '.maiig')
SYS = platform.system()
BIN = os.path.join(BASE, 'bin') if SYS == 'Windows' else os.path.join(HOME, '.local', 'bin')
PATH_LINE = 'export PATH="$HOME/.local/bin:$PATH"  # maiig'

MSG = {
    'title': ('卸载 maiig', 'maiig のアンインストール', 'Uninstall maiig'),
    'will': ('会删除：', '削除するもの：', 'This removes:'),
    'keep': ('不会删除：你出好的成品（maiig_out 等输出目录）、ffmpeg、Python', '削除しないもの：作成済みの出力（maiig_out など）、ffmpeg、Python',
             'Kept: your outputs (maiig_out and other output folders), ffmpeg, Python'),
    'ask': ('确定卸载吗？[y/N] ', 'アンインストールしますか？[y/N] ', 'Uninstall now? [y/N] '),
    'cancel': ('已取消，什么都没删', 'キャンセルしました（何も削除していません）', 'Cancelled; nothing was removed'),
    'path': ('PATH 里的 maiig 入口', 'PATH の maiig エントリ', 'the maiig entry in PATH'),
    'done': ('卸载完成。新开的命令行窗口里就没有 maiig 命令了。', 'アンインストールしました。新しいウィンドウでは maiig コマンドは使えません。',
             'Uninstalled. New terminal windows no longer have the maiig command.'),
    'later': ('（正在运行的程序文件会在这个窗口关闭后几秒内删掉）', '（実行中のファイルはこのウィンドウを閉じた数秒後に削除されます）',
              '(files in use are removed a few seconds after this window closes)'),
}


def _(k):
    try:
        import i18n
        lang = i18n.get_lang()
    except Exception:
        try:
            from maimai_rectify import i18n
            lang = i18n.get_lang()
        except Exception:
            lang = 'zh'
    return MSG[k][{'zh': 0, 'ja': 1, 'en': 2}.get(lang, 0)]


def remove_path_entry():
    if SYS == 'Windows':
        import winreg, ctypes
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment', 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            try:
                cur, typ = winreg.QueryValueEx(k, 'Path')
            except FileNotFoundError:
                return
            parts = [p for p in cur.split(';') if p and os.path.normcase(p.rstrip('\\')) != os.path.normcase(BIN)]
            if len(parts) != len([p for p in cur.split(';') if p]):
                winreg.SetValueEx(k, 'Path', 0, typ, ';'.join(parts))
        try:
            ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, 'Environment', 2, 5000, ctypes.byref(ctypes.c_ulong()))
        except Exception:
            pass
        return
    shim = os.path.join(BIN, 'maiig')
    if os.path.islink(shim) and '.maiig' in os.readlink(shim):
        os.remove(shim)
    for n in ('.zshrc', '.bashrc', '.profile', '.zprofile'):
        f = os.path.join(HOME, n)
        if os.path.exists(f):
            txt = open(f, encoding='utf-8', errors='ignore').read()
            if PATH_LINE in txt:
                open(f, 'w', encoding='utf-8').write(txt.replace('\n' + PATH_LINE + '\n', '\n').replace(PATH_LINE, ''))


def main(yes=False):
    print(_('title'))
    print(_('will'))
    print(f'  - {BASE}')
    print(f'  - {_("path")}')
    print(_('keep'))
    if not yes:
        try:
            a = input(_('ask')).strip().lower()
        except EOFError:
            a = ''
        if a not in ('y', 'yes', '是', 'はい'):
            print(_('cancel'))
            return 1
    remove_path_entry()
    in_use = os.path.normcase(os.path.abspath(sys.executable)).startswith(os.path.normcase(BASE))
    if SYS == 'Windows' and in_use:
        # 自己正在从 ~/.maiig 里运行：Windows 不让删正在用的文件，交给一个等几秒再删的后台命令
        subprocess.Popen(f'cmd /c ping -n 4 127.0.0.1 >nul & rmdir /s /q "{BASE}"', shell=True,
                         creationflags=0x00000008 | 0x00000200)      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        print(_('done'))
        print(_('later'))
        return 0
    shutil.rmtree(BASE, ignore_errors=True)
    print(_('done'))
    return 0


if __name__ == '__main__':
    sys.exit(main('--yes' in sys.argv))
