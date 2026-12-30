"""画面框定位器：在浏览器里手动标内框（判定环）、外框（按键圈：8 个按键的中心）、判定点和自定义分区。

  python marker.py 视频 [-o 输出目录] [--port 8765] [--no-browser]
  （安装后：maiig mark 视频）

在本机开一个只监听 127.0.0.1 的小网页（不联网、不上传），自动打开浏览器。标注自动保存到 <输出目录>/marks/marks.json。
坐标统一存成“转正后的源视频像素”（与 work/sdr.mp4、OpenCV 读到的帧一致）。

marks.json：
{ "version": 1, "video": "...", "frame_size": [w, h], "fps": 29.97,
  "keyframes": [ { "frame": 1234, "time": 41.17,
       "inner":  {"points": [[x, y], ...], "ellipse": [cx, cy, 半长轴, 半短轴, 角度°]},   # 判定环（规范半径 1）
       "outer":  {"points": [...], "ellipse": [...]},                                       # 按键圈：8 个按键的中心（不是外面的光圈）
       "dots":   [[x, y], ...],                                                             # 判定点（可选，任意顺序）
       "regions": [ {"name": "副屏", "points": [[x, y], ...]} ] } ] }
流水线（track.py auto）检测到有内框的关键帧时，直接用它初始化，不再自动找机台。
"""
import argparse, json, os, subprocess, sys, threading, time, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, 'marker.html')


def marks_path(out_dir):
    return os.path.join(out_dir, 'marks', 'marks.json')


def load_marks(out_dir):
    p = marks_path(out_dir)
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding='utf-8'))
        except Exception:
            return None
    return None


def video_info(path):
    import cv2
    c = cv2.VideoCapture(path)
    w, h = int(c.get(cv2.CAP_PROP_FRAME_WIDTH)), int(c.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = c.get(cv2.CAP_PROP_FPS) or 29.97
    n = int(c.get(cv2.CAP_PROP_FRAME_COUNT))
    c.release()
    return dict(width=w, height=h, fps=fps, frames=n)


def browser_playable(path):
    """浏览器能直接放的：H.264 + mp4/mov/m4v。其他（HEVC 等）转一个代理。"""
    try:
        out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name',
                              '-of', 'csv=p=0', path], capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception:
        return False
    return out.strip().strip(',').split(',')[0] == 'h264' and path.lower().endswith(('.mp4', '.m4v', '.mov'))


def make_proxy(video, out_dir, log=print):
    """浏览器用的 H.264 代理（转正、最长边 1280），坐标按比例换回源视频像素。"""
    d = os.path.join(out_dir, 'marks')
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, 'proxy.mp4')
    if os.path.exists(p) and os.path.getmtime(p) >= os.path.getmtime(video):
        return p
    log('浏览器放不了这个视频的编码，先转一个 H.264 代理（只在本机）…')
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', video, '-vf',
                    "scale='if(gt(iw,ih),min(1280,iw),-2)':'if(gt(iw,ih),-2,min(1280,ih))',format=yuv420p",
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-g', '15', '-c:a', 'aac', '-movflags', '+faststart', p],
                   check=True)
    return p


def fit_ellipse(points):
    import numpy as np, cv2
    if len(points) < 5:
        return None
    (cx, cy), (w, h), ang = cv2.fitEllipse(np.float32(points))
    return [float(cx), float(cy), float(w / 2), float(h / 2), float(ang)]


class Handler(BaseHTTPRequestHandler):
    ctx = {}

    def log_message(self, *a):
        pass

    def _send(self, code, body=b'', ctype='application/json', extra=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body and self.command != 'HEAD':
            self.wfile.write(body)

    def do_GET(self):
        c = self.ctx
        if self.path in ('/', '/index.html'):
            return self._send(200, open(PAGE, 'rb').read(), 'text/html; charset=utf-8')
        if self.path == '/info':
            return self._send(200, json.dumps(dict(c['info'], video=os.path.basename(c['video']),
                                                   play_w=c['play_info']['width'], play_h=c['play_info']['height']),
                                              ensure_ascii=False).encode())
        if self.path == '/marks':
            m = load_marks(c['out']) or {}
            return self._send(200, json.dumps(m, ensure_ascii=False).encode())
        if self.path.startswith('/video'):
            return self._video(c['play'])
        return self._send(404, b'{}')

    def _video(self, path):
        size = os.path.getsize(path)
        rng = self.headers.get('Range')
        start, end = 0, size - 1
        if rng and rng.startswith('bytes='):
            a, b = rng[6:].split('-')
            start = int(a) if a else 0
            end = int(b) if b else size - 1
        end = min(end, size - 1)
        length = end - start + 1
        self.send_response(206 if rng else 200)
        self.send_header('Content-Type', 'video/mp4')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(length))
        if rng:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        with open(path, 'rb') as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(chunk)

    def do_POST(self):
        c = self.ctx
        n = int(self.headers.get('Content-Length', 0))
        data = json.loads(self.rfile.read(n) or b'{}')
        if self.path == '/fit':
            return self._send(200, json.dumps(dict(ellipse=fit_ellipse(data.get('points', [])))).encode())
        if self.path == '/marks':
            return self._send(200, json.dumps(save_marks(c, data), ensure_ascii=False).encode())
        return self._send(404, b'{}')


def make_context(video, out_dir, log=print):
    """一个视频的标注上下文（浏览器放不了的编码先转代理）。网页服务和单独的定位器共用。"""
    video, out_dir = os.path.abspath(video), os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    info = video_info(video)
    play = video if browser_playable(video) else make_proxy(video, out_dir, log)
    return dict(video=video, out=out_dir, info=info, play=play, play_info=video_info(play))


def info_payload(c):
    return dict(c['info'], video=os.path.basename(c['video']), play_w=c['play_info']['width'], play_h=c['play_info']['height'])


def marks_payload(c):
    """页面加载用：已存的标注换成播放像素。"""
    return to_play_coords(load_marks(c['out']), c['info'], c['play_info'])


def save_marks(c, data):
    """页面上是播放视频（可能是代理）的像素，换成源视频像素再存。"""
    sx = c['info']['width'] / c['play_info']['width']
    sy = c['info']['height'] / c['play_info']['height']
    out = dict(version=1, video=os.path.abspath(c['video']), frame_size=[c['info']['width'], c['info']['height']],
               fps=c['info']['fps'], saved=time.strftime('%Y-%m-%d %H:%M:%S'), keyframes=[])
    for kf in data.get('keyframes', []):
        sc = lambda pts: [[round(x * sx, 2), round(y * sy, 2)] for x, y in pts]
        k = dict(frame=int(kf['frame']), time=round(kf['frame'] / c['info']['fps'], 3))
        for key in ('inner', 'outer'):
            if kf.get(key) and kf[key].get('points'):
                pts = sc(kf[key]['points'])
                k[key] = dict(points=pts, ellipse=fit_ellipse(pts))
        if kf.get('dots'):
            k['dots'] = sc(kf['dots'])
        if kf.get('regions'):
            k['regions'] = [dict(name=r.get('name', '分区'), points=sc(r['points'])) for r in kf['regions'] if r.get('points')]
        if len(k) > 2:
            out['keyframes'].append(k)
    os.makedirs(os.path.dirname(marks_path(c['out'])), exist_ok=True)
    json.dump(out, open(marks_path(c['out']), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return dict(ok=True, path=marks_path(c['out']), keyframes=len(out['keyframes']))


def to_play_coords(marks, info, play_info):
    """已存的标注（源像素）换成页面上的播放像素，供页面加载。"""
    if not marks:
        return {}
    sx = play_info['width'] / info['width']
    sy = play_info['height'] / info['height']
    sc = lambda pts: [[x * sx, y * sy] for x, y in pts]
    kfs = []
    for kf in marks.get('keyframes', []):
        k = dict(frame=kf['frame'])
        for key in ('inner', 'outer'):
            if kf.get(key):
                k[key] = dict(points=sc(kf[key]['points']))
        if kf.get('dots'):
            k['dots'] = sc(kf['dots'])
        if kf.get('regions'):
            k['regions'] = [dict(name=r['name'], points=sc(r['points'])) for r in kf['regions']]
        kfs.append(k)
    return dict(keyframes=kfs)


def serve(video, out_dir, port=8765, open_browser=True, log=print, block=True):
    video = os.path.abspath(video)
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    info = video_info(video)
    play = video if browser_playable(video) else make_proxy(video, out_dir, log)
    play_info = video_info(play)
    Handler.ctx = dict(video=video, out=out_dir, info=info, play=play, play_info=play_info)
    # 页面加载时要的是播放像素：GET /marks 返回换算后的
    orig_get = Handler.do_GET

    def do_GET(self):
        if self.path == '/marks':
            m = to_play_coords(load_marks(out_dir), info, play_info)
            return self._send(200, json.dumps(m, ensure_ascii=False).encode())
        return orig_get(self)
    Handler.do_GET = do_GET
    srv = None
    for p in range(port, port + 20):
        try:
            srv = ThreadingHTTPServer(('127.0.0.1', p), Handler)
            port = p
            break
        except OSError:
            continue
    if srv is None:
        raise RuntimeError('找不到空闲端口')
    url = f'http://127.0.0.1:{port}/'
    log(f'画面框定位器：{url}（只在本机，关掉这个窗口或按 Ctrl+C 结束）')
    log(f'标注保存到：{marks_path(out_dir)}')
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    if block:
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        srv.server_close()
        return None
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, url


# ---------------------------------------------------------------- 分析包

PACK_README = """maiig 分析包
================
用途：把你的标注和这次运行的诊断信息发给开发者，用来改进算法。不含整段视频。

marks.json            你的标注（内框 / 外框 / 判定点 / 分区，源视频像素坐标）
frames/*.jpg          每个标注帧的对照图：彩色是你的标注，白色细线是算法当前的结果（判定环、按键圈）
contact_sheet.jpg     整段视频每 5 秒一帧的缩略图
summary.json          环境、视频信息、锁定统计、每个标注帧“标注 vs 算法”：把你点的点换到算法的正视坐标里，
                      圆心偏了多少（center_offset，环半径 / 像素）、圆不圆（radius_spread）。按键圈偏心就是“外圈按键变形”
logs/                 运行日志、各步状态、校准诊断图、黑边标定、防抖报告、对时结果

项目仓库：https://github.com/uesrbai/maimai-ideal-guide

注意：frames、contact_sheet 是视频里的画面（可能拍到手、手臂、周围的人），发送前请自己看一眼。
"""


def _ellipse_pts(el, n=180):
    import numpy as np
    cx, cy, a, b, ang = el
    t = np.linspace(0, 2 * np.pi, n)
    c, s = np.cos(np.deg2rad(ang)), np.sin(np.deg2rad(ang))
    x, y = a * np.cos(t), b * np.sin(t)
    return np.stack([cx + c * x - s * y, cy + s * x + c * y], 1)


def _lock_ring(out_dir, frame, radius, layer='S'):
    """算法在这一帧预测的同心圆（规范半径 radius）在画面里的位置；没有锁定结果返回 None。"""
    import numpy as np, cv2
    name = {'S': ('lockJ.npz', 'lockS.npz', 'lockA.npz'), 'B': ('lockJB.npz', 'lockBf.npz', 'lockB.npz')}[layer]
    for n in name:
        p = os.path.join(out_dir, 'work', n)
        if os.path.exists(p):
            H = np.load(p)['Hcan']
            if frame < len(H) and np.isfinite(H[frame]).all():
                t = np.linspace(0, 2 * np.pi, 180)
                P = np.float32(np.stack([radius * np.sin(t), -radius * np.cos(t)], 1))
                return cv2.perspectiveTransform(P[None], np.linalg.inv(H[frame]))[0], n
    return None, None


def _layer_H(out_dir, frame, layer):
    import numpy as np
    for n in {'S': ('lockJ.npz', 'lockS.npz', 'lockA.npz'), 'B': ('lockJB.npz', 'lockBf.npz', 'lockB.npz')}[layer]:
        p = os.path.join(out_dir, 'work', n)
        if os.path.exists(p):
            H = np.load(p)['Hcan']
            if frame < len(H) and np.isfinite(H[frame]).all():
                return H[frame], n
    return None, None


def _canon_check(points, H, ring_px):
    """把用户点的点换到算法的规范坐标里：理想情况下是以原点为圆心的圆。
    返回 圆心偏移（环半径）、半径、半径离散（环半径）和换成像素的近似值。"""
    import numpy as np, cv2
    q = cv2.perspectiveTransform(np.float32(points)[None], H)[0].astype(np.float64)
    if len(q) >= 3:
        A = np.c_[2 * q, np.ones(len(q))]
        cx, cy, c = np.linalg.lstsq(A, (q ** 2).sum(1), rcond=None)[0]
        r = float(np.sqrt(max(c + cx * cx + cy * cy, 1e-9)))
    else:
        cx = cy = 0.0
        r = float(np.median(np.hypot(q[:, 0], q[:, 1])))
    rr = np.hypot(q[:, 0], q[:, 1])
    return dict(center_offset=round(float(np.hypot(cx, cy)), 4), center_offset_px=round(float(np.hypot(cx, cy)) * ring_px, 1),
                radius=round(r, 4), radius_spread=round(float(rr.std()), 4), radius_spread_px=round(float(rr.std()) * ring_px, 1),
                points=len(q))


def _ring_dev(marked_el, pred_pts):
    """标注椭圆和预测曲线的平均距离（像素，近似）。"""
    import numpy as np
    M = _ellipse_pts(marked_el, 360)
    d = np.sqrt(((pred_pts[:, None, :] - M[None]) ** 2).sum(-1)).min(1)
    return float(np.median(d)), float(np.percentile(d, 95))


def pack(out_dir, dest=None, video=None, log=print):
    import numpy as np, cv2, shutil, zipfile, platform
    out_dir = os.path.abspath(out_dir)
    marks = load_marks(out_dir) or {}
    video = video or marks.get('video') or os.path.join(out_dir, 'work', 'sdr.mp4')
    stem = os.path.basename(out_dir.rstrip('/'))
    dest = dest or os.path.join(out_dir, f'maiig_pack_{stem}_{time.strftime("%Y%m%d_%H%M")}.zip')
    tmp = os.path.join(out_dir, 'pack_tmp')
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.join(tmp, 'frames')); os.makedirs(os.path.join(tmp, 'logs'))
    open(os.path.join(tmp, 'README.txt'), 'w', encoding='utf-8').write(PACK_README)
    summary = dict(created=time.strftime('%Y-%m-%d %H:%M:%S'), out_dir=stem, keyframes=[])
    try:
        from cli import env_report
        from maimai_rectify import __version__
        summary['maiig'] = __version__
        summary['env'] = [dict(item=k, ok=o, info=str(v)) for k, o, v in env_report()]
    except Exception:
        pass
    summary['platform'] = platform.platform()
    if os.path.exists(video):
        summary['video'] = dict(name=os.path.basename(video), **video_info(video))
    if marks:
        json.dump(marks, open(os.path.join(tmp, 'marks.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    # 锁定统计
    for n in ('lockA.npz', 'lockJ.npz'):
        p = os.path.join(out_dir, 'work', n)
        if os.path.exists(p):
            L = np.load(p)
            st = L['status'] if 'status' in L.files else None
            summary[f'{n}_status'] = None if st is None else {str(k): int((st == k).sum()) for k in (0, 1, 2)}
            if 'score_before' in L.files:
                summary[f'{n}_dots_seen_median'] = float(np.median((L['score_before'] > 0.65).sum(1)))
    # 标注帧对照图
    cap = cv2.VideoCapture(video) if os.path.exists(video) else None
    colors = dict(inner=(255, 225, 56), outer=(61, 166, 255))
    for kf in marks.get('keyframes', []):
        f = int(kf['frame'])
        rec = dict(frame=f, time=kf.get('time'))
        img = None
        if cap is not None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, f)
            ok, img = cap.read()
        if img is None:
            continue
        ring_px = None
        Hs, _ = _layer_H(out_dir, f, 'S')
        if Hs is not None:                               # 判定环半径在画面里大约多少像素（换算用）
            t = np.linspace(0, 2 * np.pi, 64)
            P = cv2.perspectiveTransform(np.float32(np.stack([np.sin(t), -np.cos(t)], 1))[None], np.linalg.inv(Hs))[0]
            ring_px = float(np.sqrt(cv2.contourArea(P) / np.pi))
        for key, layer in (('inner', 'S'), ('outer', 'B')):   # 外框 = 按键圈（按键层），不是外面的光圈
            o = kf.get(key) or {}
            H, src = _layer_H(out_dir, f, layer)
            chk = _canon_check(o['points'], H, ring_px or 1.0) if (H is not None and o.get('points')) else None
            radius = 1.0 if key == 'inner' else (chk['radius'] if chk else 1.33)
            pred, _ = _lock_ring(out_dir, f, radius, layer)    # 白线：算法在“你标的半径”处的圈
            if pred is not None:
                cv2.polylines(img, [pred.astype(np.int32)], True, (255, 255, 255), 1, cv2.LINE_AA)
            if o.get('ellipse'):
                cv2.polylines(img, [_ellipse_pts(o['ellipse']).astype(np.int32)], True, colors[key], 2, cv2.LINE_AA)
            for x, y in o.get('points', []):
                cv2.circle(img, (int(x), int(y)), 4, colors[key], -1)
            if chk:
                chk['lock'] = src
                if key == 'inner':
                    chk['radius_error'] = round(chk['radius'] - 1.0, 4)
                rec[f'{key}_vs_algorithm'] = chk
        for i, (x, y) in enumerate(kf.get('dots') or []):
            cv2.circle(img, (int(x), int(y)), 6, (77, 225, 255), 2)
            cv2.putText(img, str(i + 1), (int(x) + 7, int(y) - 7), 0, 0.6, (77, 225, 255), 2)
        for rg in kf.get('regions') or []:
            pts = np.int32(rg['points'])
            cv2.polylines(img, [pts], True, (210, 95, 255), 2)
            cv2.putText(img, 'region', tuple(pts[0]), 0, 0.6, (210, 95, 255), 2)
        h, w = img.shape[:2]
        s = min(1.0, 1280 / max(h, w))
        cv2.imwrite(os.path.join(tmp, 'frames', f'frame_{f:06d}.jpg'), cv2.resize(img, (int(w * s), int(h * s))),
                    [cv2.IMWRITE_JPEG_QUALITY, 88])
        summary['keyframes'].append(rec)
    if os.path.exists(video):
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', video, '-vf', 'fps=1/5,scale=240:-2,tile=8x6', '-frames:v', '1',
                        os.path.join(tmp, 'contact_sheet.jpg')])
    for rel in ('work/run.log', 'work/state.json', 'work/calibrate.jpg', 'cabinet/relief.txt', 'screen/relief.txt',
                'stab/stab_report.txt', 'compose/layout_used.json', 'compose/sync_cache.json'):
        p = os.path.join(out_dir, rel)
        if os.path.exists(p):
            shutil.copy(p, os.path.join(tmp, 'logs', rel.replace('/', '_')))
    json.dump(summary, open(os.path.join(tmp, 'summary.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    with zipfile.ZipFile(dest, 'w', zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(tmp):
            for fn in files:
                full = os.path.join(root, fn)
                z.write(full, os.path.relpath(full, tmp))
    shutil.rmtree(tmp, ignore_errors=True)
    log(f'分析包：{dest}（{os.path.getsize(dest) / 1e6:.1f} MB，{len(summary["keyframes"])} 个标注帧）')
    return dest


def main():
    ap = argparse.ArgumentParser(description='画面框定位器（浏览器里手动标内框、外框、判定点、分区）')
    ap.add_argument('video')
    ap.add_argument('-o', '--out')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--no-browser', action='store_true')
    a = ap.parse_args()
    out = a.out
    if not out:
        stem = os.path.splitext(os.path.basename(a.video))[0]
        out = os.path.join(os.getcwd(), 'maiig_out', ''.join(ch if (ch.isalnum() or ch in ' ._-') else '_' for ch in stem))
    serve(a.video, out, a.port, not a.no_browser)


if __name__ == '__main__':
    main()
