"""调起系统自己的选文件窗口（Windows 资源管理器 / Mac 访达 / Linux 的 zenity、kdialog 或 Tk）。

网页界面（本机打开时）和终端界面的“浏览”都用它；调不起来（远程访问、没有图形界面）就退回界面里自带的列表。
在单独的子进程里开窗口：Tk 必须在主线程跑，网页服务的请求线程里不能直接开。
"""
import json, os, platform, shutil, subprocess, sys

SYS = platform.system()
VIDEO_EXT = ('.mov', '.mp4', '.m4v', '.qt', '.mkv', '.avi', '.webm', '.flv', '.ts', '.m2ts', '.mts', '.wmv', '.mpg', '.mpeg',
             '.3gp', '.vob', '.ogv', '.f4v', '.asf', '.rmvb', '.rm')
IMG_EXT = ('.png', '.jpg', '.jpeg', '.webp', '.bmp')

_TK = r'''
import sys, json, tkinter as tk, tkinter.filedialog as fd
a = json.loads(sys.argv[1])
r = tk.Tk(); r.withdraw()
try:
    r.attributes('-topmost', True)
except Exception:
    pass
r.update()
p = fd.askopenfilename(parent=r, title=a['title'], initialdir=a['dir'] or None, filetypes=a['types'])
print(p or '')
'''


class Unavailable(RuntimeError):
    pass


def _types(kind):
    if kind == 'image':
        return [('Images', ' '.join('*' + e for e in IMG_EXT))]
    if kind == 'media':
        return [('Video / image', ' '.join('*' + e for e in VIDEO_EXT + IMG_EXT)), ('All', '*')]
    return [('Video', ' '.join('*' + e for e in VIDEO_EXT)), ('All', '*')]


def pick_file(kind='video', title='maiig', initial_dir=None, timeout=600):
    """返回选中的文件路径；用户取消返回 ''；调不起系统窗口抛 Unavailable。"""
    initial_dir = initial_dir if initial_dir and os.path.isdir(initial_dir) else os.path.expanduser('~')
    if SYS == 'Darwin':
        exts = VIDEO_EXT + IMG_EXT if kind == 'media' else IMG_EXT if kind == 'image' else VIDEO_EXT
        types = ', '.join(f'"{e[1:]}"' for e in exts)
        script = (f'set f to choose file with prompt "{title}" of type {{{types}}} '
                  f'default location (POSIX file "{initial_dir}")\nPOSIX path of f')
        r = subprocess.run(['osascript', '-e', script], capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ''
    if SYS == 'Linux' and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        raise Unavailable('no display')
    if SYS == 'Linux' and shutil.which('zenity'):
        pat = ' '.join('*' + e for e in (IMG_EXT if kind == 'image' else VIDEO_EXT + (IMG_EXT if kind == 'media' else ())))
        r = subprocess.run(['zenity', '--file-selection', f'--title={title}', f'--filename={initial_dir}/', f'--file-filter={pat}'],
                           capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip()
    if SYS == 'Linux' and shutil.which('kdialog'):
        r = subprocess.run(['kdialog', '--getopenfilename', initial_dir], capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip()
    try:
        r = subprocess.run([sys.executable, '-c', _TK, json.dumps(dict(title=title, dir=initial_dir, types=_types(kind)))],
                           capture_output=True, text=True, timeout=timeout)
    except Exception as e:
        raise Unavailable(str(e))
    if r.returncode != 0:
        raise Unavailable(r.stderr.strip().splitlines()[-1] if r.stderr.strip() else 'tk failed')
    return r.stdout.strip()
