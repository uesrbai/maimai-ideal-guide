"""网络视频链接：先下载到本机再处理。

- 直接指向视频文件的链接（.mp4 / .mov …，或服务器说是 video/*）：用标准库边下边写，显示进度。
- 视频网站的页面链接（B 站、YouTube 等）：用 yt-dlp（可选组件，`pip install yt-dlp`；一键启动脚本会问要不要装）。
只下载你自己有权使用的视频；网站的条款由你自己遵守。
"""
import os, re, sys, time, urllib.parse, urllib.request

try:
    from pickers import VIDEO_EXT
except ImportError:
    from maimai_rectify.pickers import VIDEO_EXT


def is_url(s):
    return bool(re.match(r'^https?://', str(s or '').strip(), re.I))


def _safe(name):
    name = ''.join(c if (c.isalnum() or c in ' ._-') else '_' for c in name).strip(' ._') or 'video'
    return name[:80]


def downloads_dir():
    from web import default_base
    d = os.path.join(default_base(), '_downloads')
    os.makedirs(d, exist_ok=True)
    return d


def _direct(url, dest, log):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 maiig'})
    with urllib.request.urlopen(req, timeout=30) as r:
        ctype = r.headers.get('Content-Type', '')
        path = urllib.parse.urlparse(r.geturl()).path
        ext = os.path.splitext(path)[1].lower()
        if not (ext in VIDEO_EXT or ctype.startswith('video/')):
            return None                                     # 不是视频文件，交给 yt-dlp
        name = _safe(os.path.splitext(os.path.basename(path))[0]) + (ext if ext in VIDEO_EXT else '.mp4')
        out = os.path.join(dest, name)
        total = int(r.headers.get('Content-Length') or 0)
        if total and os.path.exists(out) and os.path.getsize(out) == total:
            log(f'@progress 0 1 1 0 1')
            return out
        got, t0, last = 0, time.time(), 0
        with open(out + '.part', 'wb') as f:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b); got += len(b)
                if time.time() - last > 1:
                    last = time.time()
                    mb = got / 1e6
                    log(f'下载 {mb:.0f} MB' + (f' / {total / 1e6:.0f} MB' if total else '') + f'（{mb / max(0.1, time.time() - t0):.1f} MB/s）')
                    if total:
                        log(f'@progress 0 {got} {total} 0 1')
        os.replace(out + '.part', out)
        return out


def _ytdlp(url, dest, log):
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError('这个链接是网页，要用 yt-dlp 下载：先运行 pip install yt-dlp（或重新双击一键启动，按提示装上）')

    def hook(d):
        if d.get('status') == 'downloading':
            tot = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            got = d.get('downloaded_bytes') or 0
            if tot:
                log(f'@progress 0 {got} {tot} 0 1')
        elif d.get('status') == 'finished':
            log('下载完成，合并音视频…')

    opts = dict(outtmpl=os.path.join(dest, '%(title).70s [%(id)s].%(ext)s'), format='bv*[height<=2160]+ba/b',
                merge_output_format='mp4', noplaylist=True, progress_hooks=[hook], quiet=True, no_warnings=True,
                restrictfilenames=False, windowsfilenames=True)
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=True)
        path = y.prepare_filename(info)
    base = os.path.splitext(path)[0]
    for ext in ('.mp4', '.mkv', '.webm', os.path.splitext(path)[1]):
        if os.path.exists(base + ext):
            return base + ext
    raise RuntimeError('yt-dlp 说下载完了，但找不到文件')


def download(url, dest=None, log=print):
    """下载链接里的视频，返回本机路径。"""
    dest = dest or downloads_dir()
    os.makedirs(dest, exist_ok=True)
    log(f'下载网络视频：{url}')
    try:
        p = _direct(url, dest, log)
    except Exception as e:
        log(f'直接下载不行（{e}），改用 yt-dlp')
        p = None
    if p is None:
        p = _ytdlp(url, dest, log)
    log(f'已下载到：{p}')
    return p


if __name__ == '__main__':
    print(download(sys.argv[1]))
