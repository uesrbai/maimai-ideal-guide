"""版式合成：把已出好的成品（回正机台版 / 防抖版 / 纯屏幕版）排进一张画布，加焦点蒙版、区域外处理和叠加层。

不裁画面：焦点区域内是清晰的主画面，焦点外仍是同一画面，只做模糊 / 压暗 / 去色 / 着色（或换成纯色、图片），
画布多出来的部分用背景（默认是放大模糊的主画面）填满。叠加层可以是 PNG 贴图（带透明）或画中画（另一个成品，
圆形或圆角矩形窗口，可加边框和自定义框图）。改版式不用重跑锁定和渲染，单帧预览很快。

版式文件（JSON，坐标用画布比例 0~1，长度见各字段说明）：
{
  "canvas":   {"width": 1920, "height": 1080},
  "background": {"type": "blur" | "color" | "image", "source": "main", "blur": 0.04, "dim": 1.0,   # dim<1 压暗（默认不压）
                 "color": "#101018", "image": "bg.png"},
  "main":     {"layer": "cabinet" | "stab" | "screen", "fit": "height" | "width" | "contain",
               "scale": 1.0, "x": 0.5, "y": 0.5, "edge_feather": 0.03},
  "focus":    {"shape": "circle" | "ellipse" | "roundrect" | "image" | "none",
               "radius": 2.15,          # 回正版/纯屏幕版：判定环半径的倍数（以屏幕圆心为中心）；防抖版：主画面高度的比例
               "aspect": 1.0,           # 椭圆、圆角矩形的 宽/高
               "corner": 0.15,          # 圆角矩形的圆角（相对短边）
               "center": [0.5, 0.5],    # 防抖版的焦点中心（主画面比例）；回正版固定在屏幕圆心
               "feather": 0.25,         # 羽化宽度（同 radius 的单位）
               "image": "mask.png",     # shape=image：白=焦点、黑=区域外，会拉伸到画布大小
               "outside": {"blur": 0.012, "dim": 1.0, "desaturate": 0.0, "tint": "#000000", "tint_alpha": 0.0,
                           "color": null, "image": null}},
  "overlays": [
     {"type": "pip", "layer": "screen", "x": 0.12, "y": 0.22, "size": 0.34, "shape": "circle",
      "border": 0.008, "border_color": "#ffffff", "frame": null, "frame_scale": 1.35, "shadow": true},
     # frame：带透明洞的 PNG 框图，套在画中画外面（洞对准画中画中心）；有框图时默认不加投影
     {"type": "image", "path": "sticker.png", "x": 0.88, "y": 0.2, "width": 0.18},
     # 外部素材小窗（谱面示意视频、曲绘/成绩图……）：放在左/右槽位，视频按音频自动对齐时间线
     {"type": "media", "slot": "left" | "right", "path": "谱面.mp4" | "曲绘.png" | null,
      "default": "screen" | "none",   # 没给 path 时：放某个成品的画中画（如 screen），或不放
      "sync": "audio" | "none",       # 视频对齐方式：音频互相关自动对时（默认），或从头对齐
      "offset": null,                 # 手动偏移（秒）：素材第 0 秒在主视频第几秒；填了就不自动对时
      "shape": "roundrect" | "circle" | "rect", "border": 0.006, "border_color": "#ffffff", "frame": null}
  ]
}
槽位位置按画布横竖自动选（横屏在左右上方，竖屏在顶部两侧），也可以用 x / y / size 覆盖。
模糊半径等长度都是画布高度的比例，换分辨率不用改。版式文件里的相对路径按版式文件所在目录解析。

usage:
  python compose.py 输出目录 [--layout 预设名或 JSON 文件] [--preview 帧号] [--out 文件名]
  预设：landscape_blur（横屏，像抖音/B站常见的样式）、portrait_blur（竖屏）、screen_pip（横屏 + 纯屏幕画中画）、clean（只排版不加效果）
"""
import argparse, copy, json, os, subprocess, sys
import cv2
try:
    import cvio  # noqa: F401  中文路径也能读写图片（Windows）
except ImportError:
    from maimai_rectify import cvio  # noqa: F401
import numpy as np
try:
    from maimai_rectify import META as _META
except Exception:          # 直接用 python xxx.py 跑时
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        from maimai_rectify import META as _META
    except Exception:
        _META = []

HERE = os.path.dirname(os.path.abspath(__file__))
LAYOUT_DIR = os.path.join(HERE, 'layouts')
try:
    from pickers import VIDEO_EXT
except ImportError:
    from maimai_rectify.pickers import VIDEO_EXT
SLOTS = {                         # 槽位：x, y（画布比例）, size（画布高度比例）
    'landscape': {'left': (0.135, 0.30, 0.40), 'right': (0.865, 0.30, 0.40)},
    'portrait': {'left': (0.25, 0.135, 0.17), 'right': (0.75, 0.135, 0.17)},
}
LAYER_FILES = {'cabinet': ('cabinet', 'rectified.mp4'), 'stab': ('stab', 'stabilized.mp4'),
               'screen': ('screen', 'rectified.mp4')}
# 回正类成品的规范坐标取景（与 render3.VIEWS 一致）：x0, x1, y0, y1（判定环半径）
CANON_VIEW = {'cabinet': (-2.4, 2.4, -2.5, 2.5), 'screen': (-1.14, 1.14, -1.14, 1.14)}
CABINET_VIEWS = [(-2.4, 2.4, -2.5, 2.5), (-2.4, 2.4, -3.3, 2.5)]     # 不带 / 带歌曲屏（按画面宽高比认）


def canon_view(layer, shape):
    if layer != 'cabinet':
        return CANON_VIEW.get(layer)
    h, w = shape
    return min(CABINET_VIEWS, key=lambda v: abs((v[3] - v[2]) / (v[1] - v[0]) - h / w))

DEFAULT = {
    'canvas': {'width': 1920, 'height': 1080},
    'background': {'type': 'blur', 'source': 'main', 'blur': 0.04, 'dim': 1.0, 'color': '#101018', 'image': None},
    'main': {'layer': 'cabinet', 'fit': 'height', 'scale': 1.0, 'x': 0.5, 'y': 0.5, 'edge_feather': 0.03},
    'focus': {'shape': 'circle', 'radius': 2.15, 'aspect': 1.0, 'corner': 0.15, 'center': [0.5, 0.5],
              'feather': 0.25, 'image': None,
              'outside': {'blur': 0.012, 'dim': 1.0, 'desaturate': 0.0, 'tint': '#000000', 'tint_alpha': 0.0,
                          'color': None, 'image': None}},
    'overlays': [],
}


# ---------------------------------------------------------------- 版式

def deep_merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


# 预设的显示名称和一句话说明：中文 / 日本語 / English
PRESET_INFO = {
    'landscape_blur': (('横屏 · 模糊背景', '横 · ぼかし背景', 'Landscape · blurred background'),
                       ('16:9 画布，主画面居中，两侧是放大模糊的同一画面（不压暗）', '16:9。メイン画面を中央に、左右は同じ映像を拡大ぼかし（暗くしない）',
                        '16:9; main picture centred, sides filled with the same picture enlarged and blurred (not darkened)')),
    'portrait_blur': (('竖屏 · 模糊背景', '縦 · ぼかし背景', 'Portrait · blurred background'),
                      ('9:16 画布（手机竖屏），上下用放大模糊的同一画面填满', '9:16（スマホ縦）。上下は同じ映像を拡大ぼかし', '9:16 for phones; top and bottom filled with the blurred picture')),
    'screen_pip': (('横屏 · 屏幕画中画', '横 · 画面ワイプ', 'Landscape · screen picture-in-picture'),
                   ('横屏模糊背景，左上角加一个圆形的纯屏幕小窗', '横のぼかし背景に、左上へ円形の画面のみワイプ', 'Landscape blur with a round screen-only window at the top left')),
    'chart_landscape': (('横屏 · 谱面视频', '横 · 譜面動画', 'Landscape · chart video'),
                        ('横屏，左侧放外部谱面示意视频（按音频自动对齐），右侧可放曲绘 / 成绩图', '横。左に外部の譜面動画（音声で自動同期）、右に曲絵や成績画像',
                         'Landscape; external chart video on the left (synced by audio), jacket or score image on the right')),
    'chart_portrait': (('竖屏 · 谱面视频', '縦 · 譜面動画', 'Portrait · chart video'),
                       ('竖屏，顶部两侧放谱面视频和素材', '縦。上部の左右に譜面動画と素材', 'Portrait; chart video and media at the top')),
    'clean': (('干净排版', 'シンプル', 'Clean'),
              ('只排版，纯色背景，不加模糊和蒙版效果', 'レイアウトのみ。単色背景、ぼかしやマスクなし', 'Layout only: plain background, no blur or mask effects')),
}


def _li():
    try:
        import i18n
        return {'zh': 0, 'ja': 1, 'en': 2}.get(i18n.get_lang(), 0)
    except Exception:
        return 0


def preset_title(key):
    v = PRESET_INFO.get(key)
    return v[0][_li()] if v else key


def preset_desc(key):
    v = PRESET_INFO.get(key)
    return v[1][_li()] if v else ''


def presets():
    if not os.path.isdir(LAYOUT_DIR):
        return []
    return sorted(f[:-5] for f in os.listdir(LAYOUT_DIR) if f.endswith('.json'))


def load_layout(spec=None):
    """spec：预设名、JSON 文件路径、dict 或 None（默认横屏模糊）。返回 (layout, 相对路径的基准目录)。"""
    base_dir = os.getcwd()
    if spec is None:
        spec = 'landscape_blur'
    if isinstance(spec, dict):
        d = spec
    else:
        path = spec if os.path.isfile(spec) else os.path.join(LAYOUT_DIR, f'{spec}.json')
        if not os.path.isfile(path):
            raise FileNotFoundError(f'找不到版式：{spec}（预设有：{", ".join(presets())}）')
        d = json.load(open(path, encoding='utf-8'))
        base_dir = os.path.dirname(os.path.abspath(path)) if os.path.isfile(spec) else os.getcwd()
    d = {k: v for k, v in d.items() if not k.startswith('_')}
    return deep_merge(DEFAULT, d), base_dir


def hex_bgr(h):
    h = (h or '#000000').lstrip('#')
    return (int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16))


def resolve(path, base):
    if not path:
        return None
    p = os.path.expanduser(path)
    return p if os.path.isabs(p) else os.path.join(base, p)


# ---------------------------------------------------------------- 图像工具

def fast_blur(img, sigma):
    """大半径模糊：缩小后模糊再放大（流式处理每帧都要做，必须快）。sigma 为像素。"""
    if sigma < 0.5:
        return img
    h, w = img.shape[:2]
    f = max(1, int(sigma / 4))
    small = cv2.resize(img, (max(1, w // f), max(1, h // f)), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), sigma / f)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)


def cover_resize(img, W, H):
    """等比放大铺满 W×H 后居中裁切（背景用）。"""
    h, w = img.shape[:2]
    s = max(W / w, H / h)
    r = cv2.resize(img, (int(np.ceil(w * s)), int(np.ceil(h * s))), interpolation=cv2.INTER_LINEAR)
    y0, x0 = (r.shape[0] - H) // 2, (r.shape[1] - W) // 2
    return r[y0:y0 + H, x0:x0 + W]


def load_rgba(path):
    im = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if im is None:
        raise FileNotFoundError(f'读不了图片：{path}')
    if im.ndim == 2:
        im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGRA)
    elif im.shape[2] == 3:
        im = cv2.cvtColor(im, cv2.COLOR_BGR2BGRA)
    return im


def paste(canvas, img, alpha, x0, y0):
    """把 img（h×w×3 float）按 alpha（h×w float 0~1）贴到 canvas 的 (x0,y0)，自动裁到画布内。"""
    H, W = canvas.shape[:2]
    h, w = img.shape[:2]
    ax0, ay0 = max(0, x0), max(0, y0)
    ax1, ay1 = min(W, x0 + w), min(H, y0 + h)
    if ax1 <= ax0 or ay1 <= ay0:
        return
    sub = img[ay0 - y0: ay1 - y0, ax0 - x0: ax1 - x0]
    a = alpha[ay0 - y0: ay1 - y0, ax0 - x0: ax1 - x0][..., None]
    canvas[ay0:ay1, ax0:ax1] = canvas[ay0:ay1, ax0:ax1] * (1 - a) + sub * a


def shape_alpha(w, h, shape, cx, cy, rx, ry, feather, corner=0.15):
    """w×h 的软蒙版：形状内 1，外 0，边缘按 feather（像素）羽化。"""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    if shape in ('circle', 'ellipse'):
        d = np.sqrt(((xx - cx) / max(rx, 1)) ** 2 + ((yy - cy) / max(ry, 1)) ** 2)
        sd = (d - 1) * min(rx, ry)                     # 近似有符号距离（像素）
    elif shape == 'roundrect':
        r = corner * min(rx, ry) * 2
        qx = np.abs(xx - cx) - (rx - r)
        qy = np.abs(yy - cy) - (ry - r)
        sd = np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2) + np.minimum(np.maximum(qx, qy), 0) - r
    else:
        return np.ones((h, w), np.float32)
    if feather <= 0.5:
        return (sd <= 0).astype(np.float32)
    t = np.clip(0.5 - sd / feather, 0, 1)
    return (t * t * (3 - 2 * t)).astype(np.float32)        # smoothstep


# ---------------------------------------------------------------- 外部素材（视频按音频对时）

def audio_offset(main_av, media, cache_dir, log=print):
    """素材和主视频的时间对应（audio_sync 分段对齐）。返回 dict(segments=[{start,end,shift}], confidence, ...)：
    主视频时间 t（start<=t<end）对应素材时间 t+shift。剪辑过的视频（先放高光再放完整）会有多段。结果缓存在 cache_dir。"""
    import audio_sync as asy
    st, sm = os.stat(media), os.stat(main_av)
    key = f'v2_{os.path.basename(media)}_{st.st_size}_{int(st.st_mtime)}_{sm.st_size}'
    cache = os.path.join(cache_dir, 'sync_cache.json')
    data = json.load(open(cache, encoding='utf-8')) if os.path.exists(cache) else {}
    if key in data:
        return data[key]
    log(f'对时：{os.path.basename(media)} 和主视频的音频做分段互相关…')
    try:
        va, mu = asy.load(main_av), asy.load(media)
        segs = asy.align_segments(va, mu)
        if segs:
            best = max(s['corr'] for s in segs)
            r = dict(segments=segs, confidence='high' if best > 0.5 else 'medium' if best > 0.35 else 'low')
        else:                                        # 分段没找到：退回整体互相关
            g = asy.find_offset(va, mu)
            conf = 'high' if g['peak_ratio'] > 1.5 else 'medium' if g['peak_ratio'] > 1.2 else 'low'
            r = dict(segments=[dict(start=-1e9, end=1e9, shift=-g['offset_s'], corr=g['peak'])], confidence=conf, whole=g)
        ms_main, ms_media = asy.music_start(va), asy.music_start(mu)
        r['music_start'] = dict(main=ms_main['start'], media=ms_media['start'],
                                main_count_in=len(ms_main['count_in']), media_count_in=len(ms_media['count_in']))
    except Exception as e:
        log(f'对时失败（{e}），按从头对齐处理')
        return dict(segments=[dict(start=-1e9, end=1e9, shift=0.0, corr=0)], confidence='failed')
    for s in r['segments']:
        if s['start'] > -1e8:
            log(f'  主视频 {s["start"]:.2f}~{s["end"]:.2f} s  ->  素材 {s["start"] + s["shift"]:.2f}~{s["end"] + s["shift"]:.2f} s')
        else:
            log(f'  整体：素材时间 = 主视频时间 {s["shift"]:+.3f} s')
    ms = r.get('music_start', {})
    if ms.get('main') is not None and ms.get('media') is not None:
        log(f'  开歌时间（音频）：主视频 {ms["main"]:.2f} s，素材 {ms["media"]:.2f} s（开歌前节拍 {ms["main_count_in"]} / {ms["media_count_in"]} 下）')
    spans = gameplay_spans(os.path.dirname(cache_dir))
    if spans:
        r['gameplay_spans'] = spans
        log('  画面上的打歌段（判定环可见）：' + '，'.join(f'{a:.1f}~{b:.1f} s' for a, b in spans))
    log(f'  可信度 {r["confidence"]}')
    os.makedirs(cache_dir, exist_ok=True)
    data[key] = r
    json.dump(data, open(cache, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return r


def gameplay_spans(out_dir, fps=29.97, min_dots=3, min_len_s=3.0, gap_s=2.0):
    """画面上的打歌段：锁定时连续能看到 >= min_dots 个判定点的时段（选歌、结算没有判定环）。
    返回 [(开始秒, 结束秒)]；没有锁定结果时返回 []。"""
    p = os.path.join(out_dir, 'work', 'lockA.npz')
    if not os.path.exists(p):
        return []
    L = np.load(p)
    if 'score_before' not in L.files:
        return []
    seen = (L['score_before'] > 0.65).sum(1) >= min_dots
    # 小空档（手挡住几帧）填上
    from scipy.ndimage import binary_closing
    seen = binary_closing(seen, np.ones(int(gap_s * fps) | 1, bool))
    spans, i, n = [], 0, len(seen)
    while i < n:
        if seen[i]:
            j = i
            while j < n and seen[j]:
                j += 1
            if (j - i) / fps >= min_len_s:
                spans.append((i / fps, j / fps))
            i = j
        else:
            i += 1
    return spans


class MediaVideo:
    """按主视频时间取外部视频的帧；素材时间线外返回 None。顺序读取时只往前 grab（流式）。"""
    FADE_S = 0.3

    def __init__(self, path, offset, segments=None):
        """offset：素材第 0 秒在主视频第几秒（整体对齐）；segments：分段对应（优先）。"""
        self.segments = segments or [dict(start=-1e9, end=1e9, shift=-float(offset))]
        self.cap = cv2.VideoCapture(path)
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.n = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self.offset = float(offset)
        self.pos = -1
        self.last = None
        self.w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)); self.h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    def get(self, t):
        seg = next((s for s in self.segments if s['start'] <= t < s['end']), None)
        if seg is None:
            return None, 0.0
        tm = t + seg['shift']
        edge = min(t - seg['start'], seg['end'] - t)    # 段首段尾淡入淡出
        idx = int(round(tm * self.fps))
        if idx < 0 or idx >= self.n:
            return None, 0.0
        if idx < self.pos or idx > self.pos + 60:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            self.pos = idx - 1
        while self.pos < idx:
            if not self.cap.grab():
                return self.last, 1.0
            self.pos += 1
        if self.pos == idx:
            ok, fr = self.cap.retrieve()
            if ok:
                self.last = fr
        dur = self.n / self.fps
        fade = min(1.0, tm / self.FADE_S, (dur - tm) / self.FADE_S, edge / self.FADE_S)
        return self.last, max(0.0, fade)


FONT_CANDIDATES = [
    'C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/msyhbd.ttc', 'C:/Windows/Fonts/YuGothM.ttc', 'C:/Windows/Fonts/meiryo.ttc',
    '/System/Library/Fonts/PingFang.ttc', '/System/Library/Fonts/Hiragino Sans GB.ttc', '/System/Library/Fonts/ヒラギノ角ゴシック W4.ttc',
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', '/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc', '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
]


def render_text(text, height_px, color='#ffffff', stroke='#000000', font=None):
    """文字组件：渲染成带透明的 RGBA（中文 / 日文要系统里有 CJK 字体；找不到就用 Pillow 自带字体）。"""
    from PIL import Image, ImageDraw, ImageFont
    size = max(8, int(height_px))
    f = None
    for path in ([font] if font else []) + FONT_CANDIDATES:
        if path and os.path.exists(path):
            try:
                f = ImageFont.truetype(path, size); break
            except Exception:
                pass
    if f is None:
        try:
            f = ImageFont.load_default(size)
        except TypeError:
            f = ImageFont.load_default()
    sw = max(1, size // 14) if stroke else 0
    lines = str(text).split('\n')
    d0 = ImageDraw.Draw(Image.new('RGBA', (1, 1)))
    boxes = [d0.textbbox((0, 0), ln or ' ', font=f, stroke_width=sw) for ln in lines]
    w = max(b[2] - b[0] for b in boxes) + 2 * sw + 4
    lh = int(size * 1.25)
    im = Image.new('RGBA', (w, lh * len(lines) + 2 * sw + 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    rgb = tuple(int(color.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4))
    srgb = tuple(int(stroke.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4)) if stroke else None
    for k, ln in enumerate(lines):
        d.text((sw + 2 - boxes[k][0], sw + 2 + k * lh), ln, font=f, fill=rgb + (255,), stroke_width=sw, stroke_fill=srgb)
    a = np.array(im)
    return np.dstack([a[..., 2], a[..., 1], a[..., 0], a[..., 3]])     # RGBA -> BGRA


def contain(img, W, H, bg=(0, 0, 0)):
    h, w = img.shape[:2]
    s = min(W / w, H / h)
    r = cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA)
    out = np.full((H, W, 3), bg, np.uint8)
    y0, x0 = (H - r.shape[0]) // 2, (W - r.shape[1]) // 2
    out[y0:y0 + r.shape[0], x0:x0 + r.shape[1]] = r[..., :3]
    return out


# ---------------------------------------------------------------- 合成器

class Composer:
    def __init__(self, layout, base_dir, layer_shapes, out_dir=None, log=print):
        """layer_shapes: {层名: (h, w)}，用于预先算好所有蒙版。out_dir：用来找原片音频做对时。"""
        L = self.L = layout
        self.fps = 29.97
        self.base = base_dir
        self.W, self.H = int(L['canvas']['width']) // 2 * 2, int(L['canvas']['height']) // 2 * 2
        m = L['main']
        self.main = m['layer']
        lh, lw = layer_shapes[self.main]
        if m['fit'] == 'width':
            s = self.W / lw
        elif m['fit'] == 'contain':
            s = min(self.W / lw, self.H / lh)
        else:
            s = self.H / lh
        s *= float(m.get('scale', 1.0))
        self.mw, self.mh = max(2, int(round(lw * s))), max(2, int(round(lh * s)))
        self.mx0 = int(round(m['x'] * self.W - self.mw / 2))
        self.my0 = int(round(m['y'] * self.H - self.mh / 2))
        # 主画面在画布上的软边（防抖版、画布比主画面宽时和背景自然过渡）
        ef = float(m.get('edge_feather', 0.03)) * self.H
        self.main_alpha = shape_alpha(self.mw, self.mh, 'roundrect', self.mw / 2, self.mh / 2, self.mw / 2, self.mh / 2,
                                      ef, corner=0.0) if ef > 0.5 else np.ones((self.mh, self.mw), np.float32)
        # 焦点蒙版（主画面坐标）
        f = L['focus']
        self.focus = None
        if f['shape'] == 'image' and f.get('image'):
            im = cv2.imread(resolve(f['image'], base_dir), cv2.IMREAD_GRAYSCALE)
            if im is None:
                raise FileNotFoundError(f'读不了蒙版图片：{f["image"]}')
            full = cv2.resize(im, (self.W, self.H), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
            self.focus_canvas = full
        else:
            self.focus_canvas = None
            if f['shape'] != 'none':
                if self.main in CANON_VIEW:
                    x0, x1, y0, y1 = canon_view(self.main, (lh, lw))
                    unit = self.mw / (x1 - x0)               # 每个判定环半径的像素
                    cx, cy = -x0 * unit, -y0 * unit
                else:
                    unit = self.mh
                    cx, cy = f['center'][0] * self.mw, f['center'][1] * self.mh
                ry = f['radius'] * unit
                rx = ry * float(f.get('aspect', 1.0)) if f['shape'] != 'circle' else ry
                self.focus = shape_alpha(self.mw, self.mh, f['shape'], cx, cy, rx, ry, f['feather'] * unit,
                                         float(f.get('corner', 0.15)))
        o = f['outside']
        self.out_img = None
        if o.get('image'):
            self.out_img = cover_resize(cv2.imread(resolve(o['image'], base_dir)), self.mw, self.mh).astype(np.float32)
        self.bg_img = None
        b = L['background']
        if b['type'] == 'image' and b.get('image'):
            self.bg_img = cover_resize(cv2.imread(resolve(b['image'], base_dir)), self.W, self.H).astype(np.float32)
        # 叠加层：先把 media 槽位展开（没给素材 -> 默认成品的画中画或不放）
        orient = 'landscape' if self.W >= self.H else 'portrait'
        expanded = []
        for ov in L.get('overlays', []):
            if ov.get('type') != 'media':
                expanded.append(ov); continue
            sx, sy, ss = SLOTS[orient].get(ov.get('slot', 'left'), SLOTS[orient]['left'])
            g = dict(x=ov.get('x', sx), y=ov.get('y', sy), size=ov.get('size', ss))
            path = resolve(ov.get('path'), base_dir)
            if not path or not os.path.exists(path):
                if path:
                    log(f'找不到素材 {path}，用默认')
                dflt = ov.get('default', 'none')
                if dflt in layer_shapes:
                    expanded.append(dict(type='pip', layer=dflt, shape='circle', border=ov.get('border', 0.008),
                                         border_color=ov.get('border_color', '#ffffff'), frame=ov.get('frame'), **g))
                continue
            expanded.append(dict(ov, path=path, **g))
        self.overlays = []
        # 套图框先画（在主画面之上、其他组件之下），文字、贴图、画中画都在它上面
        expanded = [ov for ov in expanded if ov.get('type') == 'template'] + [ov for ov in expanded if ov.get('type') != 'template']
        for ov in expanded:
            if ov.get('type') == 'media':
                self.overlays.append(self._media(ov, base_dir, out_dir, log))
                continue
            if ov.get('type') in ('image', 'text', 'template'):
                if ov['type'] == 'text':
                    if not str(ov.get('text', '')).strip():
                        continue
                    im = render_text(ov['text'], ov.get('size', 0.05) * self.H, ov.get('color', '#ffffff'),
                                     ov.get('stroke', '#000000'), ov.get('font'))
                    w, h = im.shape[1], im.shape[0]
                elif ov['type'] == 'template':          # 套图：整张画布大小的框图（带透明），盖在最上面
                    im = cv2.resize(load_rgba(resolve(ov['path'], base_dir)), (self.W, self.H), interpolation=cv2.INTER_AREA)
                    w, h = self.W, self.H
                    ov = dict(ov, x=0.5, y=0.5)
                else:
                    im = load_rgba(resolve(ov['path'], base_dir))
                    w = int(round(ov.get('width', 0.2) * self.W))
                    h = int(round(im.shape[0] * w / im.shape[1]))
                    im = cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA)
                self.overlays.append(dict(kind='image', rgb=im[..., :3].astype(np.float32),
                                          a=im[..., 3].astype(np.float32) / 255,
                                          x0=int(ov['x'] * self.W - w / 2), y0=int(ov['y'] * self.H - h / 2)))
            elif ov.get('type') == 'pip':
                layer = ov.get('layer', 'screen')
                if layer not in layer_shapes:
                    continue
                size = int(round(ov.get('size', 0.3) * self.H)) // 2 * 2
                lh2, lw2 = layer_shapes[layer]
                pw, ph = (size, size) if ov.get('shape', 'circle') == 'circle' else (int(size * lw2 / lh2), size)
                feather = 1.5
                a = shape_alpha(pw, ph, 'circle' if ov.get('shape', 'circle') == 'circle' else 'roundrect',
                                pw / 2, ph / 2, pw / 2, ph / 2, feather, 0.12)
                bw = ov.get('border', 0.008) * self.H
                ring = None
                if bw > 0.5:
                    outer = shape_alpha(pw, ph, 'circle' if ov.get('shape', 'circle') == 'circle' else 'roundrect',
                                        pw / 2, ph / 2, pw / 2, ph / 2, feather, 0.12)
                    inner = shape_alpha(pw, ph, 'circle' if ov.get('shape', 'circle') == 'circle' else 'roundrect',
                                        pw / 2, ph / 2, pw / 2 - bw, ph / 2 - bw, feather, 0.12)
                    ring = np.clip(outer - inner, 0, 1)
                    a = inner
                frame = None
                if ov.get('frame'):
                    fi = load_rgba(resolve(ov['frame'], base_dir))
                    fs = float(ov.get('frame_scale', 1.35))
                    fw = int(round(pw * fs))
                    fh = int(round(fi.shape[0] * fw / fi.shape[1]))
                    fi = cv2.resize(fi, (fw, fh), interpolation=cv2.INTER_AREA)
                    frame = dict(rgb=fi[..., :3].astype(np.float32), a=fi[..., 3].astype(np.float32) / 255)
                cxp, cyp = ov['x'] * self.W, ov['y'] * self.H
                shadow_on = ov.get('shadow', frame is None)
                shadow = None
                if shadow_on:                            # 投影只算一次
                    shadow = cv2.GaussianBlur(a if ring is None else np.clip(a + ring, 0, 1), (0, 0), max(2, pw * 0.03)) * 0.55
                self.overlays.append(dict(kind='pip', layer=layer, w=pw, h=ph, a=a, ring=ring, shadow_a=shadow,
                                          ring_color=np.array(hex_bgr(ov.get('border_color', '#ffffff')), np.float32),
                                          shadow=shadow_on, frame=frame,
                                          x0=int(cxp - pw / 2), y0=int(cyp - ph / 2), cx=cxp, cy=cyp))

    def _media(self, ov, base_dir, out_dir, log):
        path = ov['path']
        is_video = path.lower().endswith(VIDEO_EXT)
        if is_video:
            off = ov.get('offset')
            info = None
            if off is None and ov.get('sync', 'audio') == 'audio' and out_dir:
                main_av = os.path.join(out_dir, 'work', 'sdr.mp4')
                if os.path.exists(main_av):
                    info = audio_offset(main_av, path, os.path.join(out_dir, 'compose'), log)
                    off = 0.0                        # 分段对应在 info['segments'] 里
            src = MediaVideo(path, off or 0.0, None if ov.get('offset') is not None or not info else info.get('segments'))
            ah, aw = src.h, src.w
        else:
            im = cv2.imread(path, cv2.IMREAD_UNCHANGED)
            if im is None:
                raise FileNotFoundError(f'读不了素材：{path}')
            src, info = im, None
            ah, aw = im.shape[:2]
        shape = ov.get('shape', 'roundrect')
        bh = int(round(ov['size'] * self.H)) // 2 * 2
        bw = bh if shape == 'circle' else int(round(bh * aw / ah)) // 2 * 2
        maxw = int(0.25 * self.W if self.W >= self.H else 0.46 * self.W)
        if bw > maxw:
            bh = int(bh * maxw / bw) // 2 * 2; bw = maxw // 2 * 2
        geo = 'circle' if shape == 'circle' else 'roundrect'
        corner = 0.0 if shape == 'rect' else 0.08
        a = shape_alpha(bw, bh, geo, bw / 2, bh / 2, bw / 2, bh / 2, 1.5, corner)
        bwid = ov.get('border', 0.006) * self.H
        ring = None
        if bwid > 0.5:
            inner = shape_alpha(bw, bh, geo, bw / 2, bh / 2, bw / 2 - bwid, bh / 2 - bwid, 1.5, corner)
            ring, a = np.clip(a - inner, 0, 1), inner
        frame = None
        if ov.get('frame'):
            fi = load_rgba(resolve(ov['frame'], base_dir))
            fw = int(round(bw * float(ov.get('frame_scale', 1.3))))
            fi = cv2.resize(fi, (fw, int(round(fi.shape[0] * fw / fi.shape[1]))), interpolation=cv2.INTER_AREA)
            frame = dict(rgb=fi[..., :3].astype(np.float32), a=fi[..., 3].astype(np.float32) / 255)
        shadow = None
        if ov.get('shadow', frame is None):
            shadow = cv2.GaussianBlur(np.clip(a + (ring if ring is not None else 0), 0, 1), (0, 0), max(2, bw * 0.03)) * 0.5
        cx, cy = ov['x'] * self.W, ov['y'] * self.H
        if not is_video:                                 # 静态图：先排好
            img = src
            if img.ndim == 3 and img.shape[2] == 4:
                img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
            img = contain(img, bw, bh) if shape != 'circle' else cover_resize(img, bw, bh)
            src = img.astype(np.float32)
        return dict(kind='media', video=is_video, src=src, w=bw, h=bh, a=a, ring=ring, shadow_a=shadow, frame=frame,
                    ring_color=np.array(hex_bgr(ov.get('border_color', '#ffffff')), np.float32), circle=shape == 'circle',
                    x0=int(cx - bw / 2), y0=int(cy - bh / 2), cx=cx, cy=cy, path=path, sync=info,
                    offset=getattr(src, 'offset', None))

    def layers_needed(self):
        need = {self.main}
        need |= {o['layer'] for o in self.overlays if o['kind'] == 'pip'}
        return need

    def outside(self, M):
        o = self.L['focus']['outside']
        if self.out_img is not None:
            return self.out_img
        if o.get('color'):
            return np.full_like(M, hex_bgr(o['color']), dtype=np.float32)
        X = fast_blur(M, float(o.get('blur', 0)) * self.H)
        ds = float(o.get('desaturate', 0))
        if ds > 0:
            g = cv2.cvtColor(np.clip(X, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY).astype(np.float32)[..., None]
            X = X * (1 - ds) + g * ds
        X = X * float(o.get('dim', 1.0))
        ta = float(o.get('tint_alpha', 0))
        if ta > 0:
            X = X * (1 - ta) + np.array(hex_bgr(o.get('tint', '#000000')), np.float32) * ta
        return X

    def background(self, M):
        b = self.L['background']
        if b['type'] == 'color':
            return np.full((self.H, self.W, 3), hex_bgr(b.get('color')), np.float32)
        if self.bg_img is not None:
            return self.bg_img.copy()
        sigma = float(b.get('blur', 0.04)) * self.H
        f = max(1, int(sigma / 4))                       # 直接在缩小的图上铺满、模糊，再放大
        small = cover_resize(cv2.resize(M, (max(2, self.mw // f), max(2, self.mh // f)), interpolation=cv2.INTER_AREA),
                             max(2, self.W // f), max(2, self.H // f))
        small = cv2.GaussianBlur(small, (0, 0), max(0.5, sigma / f)) * float(b.get('dim', 1.0))
        return cv2.resize(small, (self.W, self.H), interpolation=cv2.INTER_LINEAR)

    def __call__(self, frames, t=0.0):
        """frames: {层名: BGR uint8 图}，t：主视频时间（秒，外部视频按它取帧）。返回画布 BGR uint8。"""
        M = cv2.resize(frames[self.main], (self.mw, self.mh), interpolation=cv2.INTER_AREA).astype(np.float32)
        canvas = self.background(M)
        if self.focus is not None:
            Mo = self.outside(M)
            Mc = M * self.focus[..., None] + Mo * (1 - self.focus[..., None])
        else:
            Mc = M
        if self.focus_canvas is not None:              # 画布大小的自定义蒙版：先把整块主画面贴上，再在画布上混合
            full_in = canvas.copy()
            paste(full_in, M, self.main_alpha, self.mx0, self.my0)
            full_out = canvas.copy()
            paste(full_out, self.outside(M), self.main_alpha, self.mx0, self.my0)
            a = self.focus_canvas[..., None]
            canvas = full_in * a + full_out * (1 - a)
        else:
            paste(canvas, Mc, self.main_alpha, self.mx0, self.my0)
        for ov in self.overlays:
            if ov['kind'] == 'image':
                paste(canvas, ov['rgb'], ov['a'], ov['x0'], ov['y0'])
                continue
            if ov['kind'] == 'media':
                if ov['video']:
                    fr, vis = ov['src'].get(t)
                    if fr is None or vis <= 0:
                        continue
                    P = (cover_resize(fr, ov['w'], ov['h']) if ov['circle'] else contain(fr, ov['w'], ov['h'])).astype(np.float32)
                else:
                    P, vis = ov['src'], 1.0
                if ov['shadow_a'] is not None:
                    paste(canvas, np.zeros_like(P), ov['shadow_a'] * vis, ov['x0'] + int(ov['w'] * 0.02), ov['y0'] + int(ov['w'] * 0.03))
                paste(canvas, P, ov['a'] * vis, ov['x0'], ov['y0'])
                if ov['ring'] is not None:
                    paste(canvas, np.broadcast_to(ov['ring_color'], P.shape).copy(), ov['ring'] * vis, ov['x0'], ov['y0'])
                if ov['frame'] is not None:
                    fr_ = ov['frame']; fh, fw = fr_['a'].shape
                    paste(canvas, fr_['rgb'], fr_['a'] * vis, int(ov['cx'] - fw / 2), int(ov['cy'] - fh / 2))
                continue
            src = frames.get(ov['layer'])
            if src is None:
                continue
            P = cv2.resize(src, (ov['w'], ov['h']), interpolation=cv2.INTER_AREA).astype(np.float32)
            if ov['shadow_a'] is not None:
                paste(canvas, np.zeros_like(P), ov['shadow_a'], ov['x0'] + int(ov['w'] * 0.02), ov['y0'] + int(ov['w'] * 0.03))
            paste(canvas, P, ov['a'], ov['x0'], ov['y0'])
            if ov['ring'] is not None:
                paste(canvas, np.broadcast_to(ov['ring_color'], P.shape).copy(), ov['ring'], ov['x0'], ov['y0'])
            if ov['frame'] is not None:
                fr = ov['frame']
                fh, fw = fr['a'].shape
                paste(canvas, fr['rgb'], fr['a'], int(ov['cx'] - fw / 2), int(ov['cy'] - fh / 2))
        return np.clip(canvas, 0, 255).astype(np.uint8)


# ---------------------------------------------------------------- 流式合成

def layers_for(layout_spec=None):
    """版式要用到哪些成品（主画面 + 画中画）。"""
    L, _ = load_layout(layout_spec)
    need = [L['main']['layer']]
    for ov in L.get('overlays', []):
        if ov.get('type') == 'pip' and ov.get('layer', 'screen') not in need:
            need.append(ov.get('layer', 'screen'))
        if ov.get('type') == 'media' and not ov.get('path') and ov.get('default', 'none') in LAYER_FILES \
                and ov['default'] not in need:
            need.append(ov['default'])                  # 没给素材时要用默认成品的画中画
    return need


def layer_path(out_dir, layer):
    d, f = LAYER_FILES[layer]
    return os.path.join(out_dir, d, f)


def available_layers(out_dir):
    return [k for k in LAYER_FILES if os.path.exists(layer_path(out_dir, k))]


def open_layers(out_dir, names):
    caps = {}
    for n in names:
        p = layer_path(out_dir, n)
        if not os.path.exists(p):
            raise FileNotFoundError(f'还没有这个成品：{p}（先出 {n}）')
        caps[n] = cv2.VideoCapture(p)
    return caps


def layer_shapes(out_dir):
    out = {}
    for n in available_layers(out_dir):
        c = cv2.VideoCapture(layer_path(out_dir, n))
        out[n] = (int(c.get(cv2.CAP_PROP_FRAME_HEIGHT)), int(c.get(cv2.CAP_PROP_FRAME_WIDTH)))
        c.release()
    return out


def build(out_dir, layout_spec=None, log=print, media=None):
    """media：{'left': 路径, 'right': 路径}，覆盖版式里同名槽位的素材（命令行 --chart / --right 用）。"""
    L, base = load_layout(layout_spec)
    for slot, path in (media or {}).items():
        if not path:
            continue
        hit = [ov for ov in L.get('overlays', []) if ov.get('type') == 'media' and ov.get('slot') == slot]
        if hit:
            hit[0]['path'] = os.path.abspath(os.path.expanduser(path))
        else:
            L.setdefault('overlays', []).append({'type': 'media', 'slot': slot, 'path': os.path.abspath(os.path.expanduser(path))})
    shapes = layer_shapes(out_dir)
    if L['main']['layer'] not in shapes:
        raise FileNotFoundError(f'版式的主画面是 {L["main"]["layer"]}，但输出目录里还没有这个成品（有：{", ".join(shapes) or "无"}）')
    return Composer(L, base, shapes, out_dir, log), L


def preview(out_dir, layout_spec=None, frame=None, path=None, log=print, media=None):
    """单帧预览，返回写出的 PNG 路径。"""
    C, L = build(out_dir, layout_spec, log, media)
    caps = open_layers(out_dir, C.layers_needed())
    n = int(min(c.get(cv2.CAP_PROP_FRAME_COUNT) for c in caps.values()))
    i = n // 2 if frame is None else max(0, min(int(frame), n - 1))
    frames = {}
    for k, c in caps.items():
        c.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, fr = c.read()
        if not ok:
            raise RuntimeError(f'读不到 {k} 的第 {i} 帧')
        frames[k] = fr
    fps = caps[C.main].get(cv2.CAP_PROP_FPS) or 29.97
    path = path or os.path.join(out_dir, 'compose', f'preview_{i:05d}.png')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cv2.imwrite(path, C(frames, i / fps))
    return path


def compose(out_dir, layout_spec=None, log=print, out_name='composed.mp4', with_compare=True, original=None, media=None):
    """整段合成（流式），写出 compose/composed.mp4 和 compose/compare.mp4（左原片、右合成）。"""
    C, L = build(out_dir, layout_spec, log, media)
    caps = open_layers(out_dir, C.layers_needed())
    n = int(min(c.get(cv2.CAP_PROP_FRAME_COUNT) for c in caps.values()))
    fps = caps[C.main].get(cv2.CAP_PROP_FPS) or 29.97
    d = os.path.join(out_dir, 'compose')
    os.makedirs(d, exist_ok=True)
    json.dump(L, open(os.path.join(d, 'layout_used.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    for ov in C.overlays:
        if ov['kind'] == 'media' and ov['video']:
            segs = ov['src'].segments
            log(f'素材 {os.path.basename(ov["path"])}：' + (f'{len(segs)} 段对应（自动对时，可信度 {ov["sync"]["confidence"]}）'
                if ov.get('sync') else f'第 0 秒对齐到主视频 {ov["offset"]:+.3f} 秒（手动 / 从头对齐）'))
    original = original or os.path.join(out_dir, 'work', 'sdr.mp4')
    audio = original if os.path.exists(original) else layer_path(out_dir, C.main)

    def enc(path, w, h):
        return subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{w}x{h}',
                                 '-r', f'{fps}', '-i', '-', '-i', audio, '-map', '0:v', '-map', '1:a?', *_META, '-c:v', 'libx264',
                                 '-preset', 'veryfast', '-crf', '19', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k',
                                 '-shortest', path], stdin=subprocess.PIPE)
    e1 = enc(os.path.join(d, out_name), C.W, C.H)
    e2 = None
    orig = None
    if with_compare and os.path.exists(original):
        orig = cv2.VideoCapture(original)
        ow, oh = int(orig.get(cv2.CAP_PROP_FRAME_WIDTH)), int(orig.get(cv2.CAP_PROP_FRAME_HEIGHT))
        lw = int(round(ow * C.H / oh)) // 2 * 2
        e2 = enc(os.path.join(d, 'compare.mp4'), lw + C.W, C.H)
    for i in range(n):
        frames = {}
        for k, c in caps.items():
            ok, fr = c.read()
            if not ok:
                break
            frames[k] = fr
        if len(frames) < len(caps):
            break
        out = C(frames, i / fps)
        e1.stdin.write(out.tobytes())
        if e2 is not None:
            ok, of = orig.read()
            left = cv2.resize(of, (lw, C.H), interpolation=cv2.INTER_AREA) if ok else np.zeros((C.H, lw, 3), np.uint8)
            e2.stdin.write(np.hstack([left, out]).tobytes())
        if i % 300 == 0:
            log(f'compose {i}/{n}')
    for e in (e1, e2):
        if e is not None:
            e.stdin.close(); e.wait()
    log(f'合成完成：{os.path.join(d, out_name)}')
    return os.path.join(d, out_name)


def main():
    ap = argparse.ArgumentParser(description='版式合成：画布、焦点蒙版、区域外处理、叠加层')
    ap.add_argument('out_dir')
    ap.add_argument('--layout', default='landscape_blur', help=f'预设名（{", ".join(presets())}）或 JSON 文件')
    ap.add_argument('--preview', type=int, nargs='?', const=-1, help='只出一帧预览 PNG（可给帧号）')
    ap.add_argument('--out', default='composed.mp4')
    ap.add_argument('--chart', help='左侧槽位的外部素材（谱面示意视频等），自动按音频对时')
    ap.add_argument('--right', help='右侧槽位的外部素材（图片或视频）；不给就按版式默认')
    a = ap.parse_args()
    media = {'left': a.chart, 'right': a.right}
    if a.preview is not None:
        print(preview(a.out_dir, a.layout, None if a.preview < 0 else a.preview, media=media))
    else:
        compose(a.out_dir, a.layout, out_name=a.out, media=media)


if __name__ == '__main__':
    main()
