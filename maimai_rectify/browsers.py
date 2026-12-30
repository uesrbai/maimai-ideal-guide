"""打开网页界面前问用哪个浏览器（每次都问）。只用标准库。"""
import os, platform, shutil, subprocess, sys, webbrowser

SYS = platform.system()


def _win_candidates():
    pf = [os.environ.get(k) for k in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA')]
    rel = [('Microsoft Edge', r'Microsoft\Edge\Application\msedge.exe'), ('Google Chrome', r'Google\Chrome\Application\chrome.exe'),
           ('Firefox', r'Mozilla Firefox\firefox.exe'), ('Brave', r'BraveSoftware\Brave-Browser\Application\brave.exe'),
           ('Opera', r'Programs\Opera\launcher.exe'), ('Vivaldi', r'Vivaldi\Application\vivaldi.exe'),
           ('360 安全浏览器', r'360\360se6\Application\360se.exe'), ('360 极速浏览器', r'360Chrome\Chrome\Application\360chrome.exe'),
           ('QQ 浏览器', r'Tencent\QQBrowser\QQBrowser.exe')]
    out, seen = [], set()
    for name, r in rel:
        for base in pf:
            if base and os.path.isfile(os.path.join(base, r)) and name not in seen:
                out.append((name, [os.path.join(base, r)])); seen.add(name)
    return out


def _mac_candidates():
    apps = ['Safari', 'Google Chrome', 'Microsoft Edge', 'Firefox', 'Arc', 'Brave Browser', 'Opera', 'Vivaldi']
    return [(a, ['open', '-a', a]) for a in apps
            if os.path.isdir(f'/Applications/{a}.app') or os.path.isdir(os.path.expanduser(f'~/Applications/{a}.app'))]


def _linux_candidates():
    cmds = [('Firefox', 'firefox'), ('Google Chrome', 'google-chrome'), ('Chromium', 'chromium'), ('Chromium', 'chromium-browser'),
            ('Microsoft Edge', 'microsoft-edge'), ('Brave', 'brave-browser'), ('Vivaldi', 'vivaldi')]
    out, seen = [], set()
    for name, c in cmds:
        p = shutil.which(c)
        if p and name not in seen:
            out.append((name, [p])); seen.add(name)
    return out


def installed():
    try:
        return {'Windows': _win_candidates, 'Darwin': _mac_candidates}.get(SYS, _linux_candidates)()
    except Exception:
        return []


def choose_and_open(url, ask=input, log=print):
    """列出浏览器让用户选；0 = 不打开（自己复制地址）。不是交互终端时用系统默认浏览器。"""
    from i18n import t
    found = installed()
    if not sys.stdin or not sys.stdin.isatty():
        webbrowser.open(url)
        return
    log(t('br_title'))
    log(f'  1. {t("br_default")}')
    for k, (name, _) in enumerate(found, 2):
        log(f'  {k}. {name}')
    log(f'  0. {t("br_none")}')
    try:
        a = ask(t('br_ask')).strip()
    except (EOFError, KeyboardInterrupt):
        a = '0'
    if a in ('', '1'):
        webbrowser.open(url)
    elif a.isdigit() and 2 <= int(a) < 2 + len(found):
        name, cmd = found[int(a) - 2]
        try:
            subprocess.Popen(cmd + [url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            log(f'{name}: {e}')
            webbrowser.open(url)
    else:
        log(t('br_copy', url=url))
