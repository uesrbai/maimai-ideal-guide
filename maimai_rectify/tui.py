"""maiig 的终端交互界面（Textual）。在终端输入 maiig 打开。

键盘：Tab / Shift+Tab 切换控件，方向键选择，回车确认，空格勾选；也可以用鼠标。
  q 退出 · F2 使用说明 · Ctrl+O 打开输出目录
"""
import os, platform, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, HorizontalScroll, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (Button, Checkbox, ContentSwitcher, DataTable, DirectoryTree, Footer, Header, Input,
                             Label, Markdown, OptionList, RichLog, Select, Static)
from textual.widgets.option_list import Option

import pipeline as pl
from tui_i18n import tr
import compose as cp
import json

from pickers import VIDEO_EXT
SPIN = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
ICON = {'wait': '·', 'skip': tr('↷ 跳过'), 'run': tr('▶ 进行中'), 'done': tr('✓ 完成'), 'fail': tr('✗ 失败'), 'fallback': tr('! 用了退路')}

HELP = """\
# maiig 使用说明

**舞萌DX打歌录像的防抖与正视角还原。** 纯传统算法，CPU 就能跑，不需要显卡。

## 三种成品
- **防抖版**（推荐）：保留拍摄视角，只去掉手抖。
- **回正机台版**：转成正对机台的画面（屏幕 + 8 个按键 + 机台）。
- **纯屏幕版**：只有圆形屏幕，8 个判定点对齐（做谱面、判定识别用）。
- **版式合成版**：把上面的成品排进画布（横屏 / 竖屏），加焦点蒙版、画中画、贴图，见“版式与蒙版”。

每种都会同时出一个**对比视频**（左原片、右成品）。

## 怎么用
1. 左边选 **一键出片**。
2. 填视频路径，或点 **浏览** 选文件（iPhone 的 .mov 可以直接用，HDR 会自动转换）。
3. 勾选要出的成品，点 **开始**。
4. 等步骤表格全部变成 ✓，点 **打开输出目录** 看成品。

处理时间：默认用全部 CPU 核，4 核实测三种成品全出约为视频时长的 11 倍（2.4 分钟视频 26 分钟），核越多越快；只出一种会快一些。
中途可以点 **停止**；下次再点开始，已经完成的步骤会自动跳过（断点续跑）。

## 其他
- **单步执行**：只重跑某一步（比如改了参数后只重新出片）。
- **检查与指标**：对已出的成品测独立稳定性指标（抖动多少像素）。
- **环境检查**：看 Python 依赖和 ffmpeg 是否装好。
- **版式与蒙版**：把成品排进横屏 / 竖屏画布，焦点外模糊压暗（不裁画面），可加自定义蒙版、画中画、贴图；先“预览一帧”，再“合成整段”。

命令行：`maiig run 视频.mov`（一条命令跑完），`maiig --help` 看全部用法。
"""


def open_path(p):
    if not os.path.exists(p):
        return False
    try:
        if platform.system() == 'Darwin':
            subprocess.Popen(['open', p])
        elif platform.system() == 'Windows':
            os.startfile(p)  # noqa
        else:
            subprocess.Popen(['xdg-open', p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


class VideoTree(DirectoryTree):
    def filter_paths(self, paths):
        return [p for p in paths if not p.name.startswith('.') and (p.is_dir() or p.suffix.lower() in VIDEO_EXT)]


class PickVideo(ModalScreen):
    """选视频文件的弹窗。"""
    BINDINGS = [Binding('escape', 'dismiss_none', tr('取消'))]

    def __init__(self, start):
        super().__init__()
        self.start = start

    def compose(self) -> ComposeResult:
        with Vertical(id='picker'):
            yield Label(tr('选择视频文件（回车或双击选中，Esc 取消）'))
            yield Input(value=self.start, placeholder=tr('目录'), id='picker-dir')
            yield VideoTree(self.start, id='picker-tree')
            with HorizontalScroll(classes='row'):
                yield Button(tr('上一级'), id='picker-up')
                yield Button(tr('取消'), id='picker-cancel')

    def action_dismiss_none(self):
        self.dismiss(None)

    @on(DirectoryTree.FileSelected)
    def picked(self, ev):
        self.dismiss(str(ev.path))

    @on(Input.Submitted, '#picker-dir')
    def go_dir(self, ev):
        d = os.path.expanduser(ev.value.strip())
        if os.path.isdir(d):
            self.query_one(VideoTree).path = d

    @on(Button.Pressed, '#picker-up')
    def up(self):
        t = self.query_one(VideoTree)
        parent = os.path.dirname(os.path.abspath(str(t.path)))
        t.path = parent
        self.query_one('#picker-dir', Input).value = parent

    @on(Button.Pressed, '#picker-cancel')
    def cancel(self):
        self.dismiss(None)


class MaiigApp(App):
    TITLE = 'maiig'
    ENABLE_COMMAND_PALETTE = False
    SUB_TITLE = tr('舞萌DX录像防抖 / 正视角还原')
    def notify(self, message, *, title='', severity='information', timeout=None, markup=True):
        """提示不挡操作：同时写进状态栏；提示框窄、靠右上，错误也几秒后自己消失（点一下也能关）。"""
        try:
            self.query_one('#status', Static).update(str(message))
        except Exception:
            pass
        if timeout is None:
            timeout = 6 if severity == 'error' else 4
        return super().notify(message, title=title, severity=severity, timeout=timeout, markup=markup)

    CSS = """
    ToastRack { margin-bottom: 1; }
    Toast { width: 48; max-width: 40%; }
    #menu { width: 22; border: round $primary; }
    #main { padding: 0 1; }
    .row { height: auto; margin: 0 0 1 0; scrollbar-size-horizontal: 1; }
    .row Input { width: 1fr; min-width: 24; }
    .row Select { min-width: 30; }
    .row Label { width: 10; padding: 1 0 0 0; }
    .row Checkbox { width: auto; margin-right: 1; }
    .row Button { margin-right: 1; }
    #steps { height: 17; border: round $secondary; }
    #layout VerticalScroll { height: 1fr; }
    #layout .row Select { width: 30; }
    #layout .row Input.short { width: 14; }
    #layout .row Label.wide { width: 14; }
    #compose-log { height: 10; border: round $secondary; }
    #log, #metric-log { height: 1fr; min-height: 8; border: round $secondary; }
    #run #log { height: 18; }
    #env-table { height: auto; border: round $secondary; }
    #status { height: 1; color: $text-muted; }
    #picker { width: 90%; height: 85%; border: thick $primary; background: $surface; padding: 1; }
    #picker-tree { height: 1fr; }
    PickVideo { align: center middle; }
    .hint { color: $text-muted; margin: 0 0 1 0; }
    """
    BINDINGS = [Binding('q', 'quit', tr('退出')), Binding('f2', 'show_help', tr('使用说明')),
                Binding('ctrl+o', 'open_out', tr('打开输出目录')), Binding('ctrl+u', 'update', tr('检查更新')), Binding('ctrl+l', 'next_lang', tr('语言'))]

    def __init__(self, video=''):
        super().__init__()
        self.init_video = video
        self.running = False
        self.procs = []
        self.cancel = threading.Event()

    # ------------------------------------------------------------ 布局
    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            yield OptionList(Option(tr('一键出片'), id='run'), Option(tr('单步执行'), id='single'),
                             Option(tr('检查与指标'), id='metric'), Option(tr('环境检查'), id='env'),
                             Option(tr('版式与蒙版'), id='layout'), Option(tr('使用说明'), id='help'), id='menu')
            with ContentSwitcher(initial='run', id='main'):
                with VerticalScroll(id='run'):
                    with HorizontalScroll(classes='row'):
                        yield Label(tr('视频'))
                        yield Input(value=self.init_video, placeholder=tr('视频文件路径或网络视频链接'), id='video')
                        yield Button(tr('浏览'), id='browse')
                    with HorizontalScroll(classes='row'):
                        yield Label(tr('输出目录'))
                        yield Input(placeholder=tr('默认：') + __import__('web').default_base(), id='out')
                    with HorizontalScroll(classes='row'):
                        yield Label(tr('成品'))
                        yield Checkbox(tr('防抖版'), True, id='m-stab')
                        yield Checkbox(tr('回正机台版'), True, id='m-cabinet')
                        yield Checkbox(tr('纯屏幕版'), False, id='m-screen')
                        yield Checkbox(tr('版式合成版'), False, id='m-compose')
                    with HorizontalScroll(classes='row'):
                        yield Label(tr('选项'))
                        yield Checkbox(tr('回正机台版带歌曲屏'), True, id='song')
                        yield Checkbox(tr('全部重做'), False, id='force')
                    with HorizontalScroll(classes='row'):
                        yield Label(tr('路线'))
                        yield Select([(tr('自动（有模型且有 GPU 用模型）'), 'auto'), (tr('CPU：传统算法'), 'cpu'), (tr('GPU：关键点模型'), 'gpu'),
                                      (tr('YOLO：YOLO-pose 模型（可选）'), 'yolo')],
                                     value='auto', allow_blank=False, id='backend')
                    with HorizontalScroll(classes='row'):
                        yield Button(tr('开始'), variant='success', id='start')
                        yield Button(tr('停止'), variant='error', id='stop', disabled=True)
                        yield Button(tr('打开输出目录'), id='open')
                        yield Button(tr('画面框定位器'), id='marker')
                        yield Button(tr('打包分析包'), id='pack')
                        yield Button(tr('贡献数据'), id='contrib')
                    yield Static('', id='status')
                    yield DataTable(id='steps', cursor_type='none', zebra_stripes=True)
                    yield RichLog(id='log', wrap=True, markup=False, max_lines=5000)
                with Vertical(id='single'):
                    yield Static(tr('用“一键出片”页填好的视频和输出目录，只跑选中的一步（前面的步骤要已经跑过）。'), classes='hint')
                    with HorizontalScroll(classes='row'):
                        yield Label(tr('步骤'))
                        yield Select([(f'{k}  {t}', k) for k, t in pl.step_list()], allow_blank=False, id='step-select')
                        yield Button(tr('运行这一步'), variant='primary', id='run-one')
                    yield Static(tr('运行后切回“一键出片”页看进度和日志。'), classes='hint')
                with Vertical(id='layout'):
                    yield Static(tr('把已出好的成品排进画布：焦点内清晰，焦点外模糊/压暗/着色（不裁画面），可加自定义蒙版、画中画、贴图。'
                                 '改完点“预览一帧”看效果，满意再“合成整段”。“一键出片”勾选“版式合成版”也用这里的设置。'), classes='hint')
                    with VerticalScroll():
                        with HorizontalScroll(classes='row'):
                            yield Label(tr('版式'), classes='wide')
                            yield Select([(cp.preset_title(n), n) for n in cp.presets()] + [(tr('自定义 JSON 文件'), '__file__')],
                                         value='chart_landscape', allow_blank=False, id='lay-preset')
                            yield Static(cp.preset_desc('chart_landscape'), id='lay-preset-desc', classes='hint')
                            yield Input(placeholder=tr('自定义版式 JSON 路径（选“自定义 JSON 文件”时用）'), id='lay-file')
                        with HorizontalScroll(classes='row'):
                            yield Label(tr('画布'), classes='wide')
                            yield Select([(tr('跟随版式'), ''), (tr('横屏 1920×1080'), '1920x1080'), (tr('竖屏 1080×1920'), '1080x1920'),
                                          (tr('方形 1080×1080'), '1080x1080'), (tr('横屏 3840×2160'), '3840x2160')],
                                         value='', allow_blank=False, id='lay-canvas')
                            yield Label(tr('主画面'), classes='wide')
                            yield Select([(tr('跟随版式'), ''), (tr('回正机台版'), 'cabinet'), (tr('防抖版'), 'stab'), (tr('纯屏幕版'), 'screen')],
                                         value='', allow_blank=False, id='lay-main')
                        with HorizontalScroll(classes='row'):
                            yield Label(tr('焦点形状'), classes='wide')
                            yield Select([(tr('跟随版式'), ''), (tr('圆'), 'circle'), (tr('椭圆'), 'ellipse'), (tr('圆角矩形'), 'roundrect'),
                                          (tr('自定义蒙版图片'), 'image'), (tr('不加'), 'none')], value='', allow_blank=False, id='lay-shape')
                            yield Label(tr('大小'), classes='wide')
                            yield Input(placeholder=tr('如 2.15'), id='lay-radius', classes='short')
                            yield Label(tr('羽化'), classes='wide')
                            yield Input(placeholder=tr('如 0.25'), id='lay-feather', classes='short')
                        with HorizontalScroll(classes='row'):
                            yield Label(tr('区域外模糊'), classes='wide')
                            yield Input(placeholder=tr('如 0.012'), id='lay-oblur', classes='short')
                            yield Label(tr('压暗'), classes='wide')
                            yield Input(placeholder=tr('0~1，如 0.75'), id='lay-odim', classes='short')
                            yield Label(tr('去色'), classes='wide')
                            yield Input(placeholder='0~1', id='lay-odesat', classes='short')
                        with HorizontalScroll(classes='row'):
                            yield Label(tr('区域外着色'), classes='wide')
                            yield Input(placeholder=tr('颜色，如 #5020a0'), id='lay-tint', classes='short')
                            yield Label(tr('着色强度'), classes='wide')
                            yield Input(placeholder='0~1', id='lay-tinta', classes='short')
                            yield Label(tr('换成图片'), classes='wide')
                            yield Input(placeholder=tr('区域外整块换成这张图（可空）'), id='lay-oimg')
                        with HorizontalScroll(classes='row'):
                            yield Label(tr('自定义蒙版'), classes='wide')
                            yield Input(placeholder=tr('蒙版 PNG：白=焦点、黑=区域外（焦点形状选“自定义蒙版图片”）'), id='lay-mask')
                        with HorizontalScroll(classes='row'):
                            yield Checkbox(tr('纯屏幕画中画'), False, id='lay-pip')
                            yield Label(tr('框图'), classes='wide')
                            yield Input(placeholder=tr('带透明洞的 PNG（可空，默认白边圆形）'), id='lay-frame')
                        with HorizontalScroll(classes='row'):
                            yield Label(tr('谱面视频'), classes='wide')
                            yield Input(placeholder=tr('左侧槽位：外部谱面示意视频（按音频自动对齐时间线；可空=纯屏幕画中画）'), id='lay-chart')
                            yield Label(tr('偏移(秒)'), classes='wide')
                            yield Input(placeholder=tr('空=自动'), id='lay-chart-off', classes='short')
                        with HorizontalScroll(classes='row'):
                            yield Label(tr('右侧素材'), classes='wide')
                            yield Input(placeholder=tr('右侧槽位：图片或视频（可空=保持默认）'), id='lay-right')
                        with HorizontalScroll(classes='row'):
                            yield Label(tr('贴图'), classes='wide')
                            yield Input(placeholder=tr('PNG 贴图（可空）'), id='lay-sticker')
                            yield Select([(tr('右上'), 'tr'), (tr('左上'), 'tl'), (tr('右下'), 'br'), (tr('左下'), 'bl')], value='tr',
                                         allow_blank=False, id='lay-sticker-pos')
                        with HorizontalScroll(classes='row'):
                            yield Button(tr('预览一帧'), variant='primary', id='lay-preview')
                            yield Button(tr('合成整段'), variant='success', id='lay-compose')
                            yield Button(tr('另存版式'), id='lay-save')
                        yield RichLog(id='compose-log', wrap=True, markup=False)
                with Vertical(id='metric'):
                    yield Static(tr('独立稳定性指标：只看成品画面（不读锁定文件），量高频抖动（px，按 1080 宽换算）。'), classes='hint')
                    with HorizontalScroll(classes='row'):
                        yield Label(tr('输出目录'))
                        yield Input(placeholder=tr('一键出片的输出目录'), id='metric-dir')
                        yield Button(tr('测量'), variant='primary', id='measure')
                    yield RichLog(id='metric-log', wrap=True, markup=False)
                with Vertical(id='env'):
                    with HorizontalScroll(classes='row'):
                        yield Button(tr('重新检查'), id='env-refresh')
                    yield DataTable(id='env-table', cursor_type='none')
                    yield Static(tr('缺 ffmpeg：Mac 用 brew install ffmpeg，Windows 去 ffmpeg.org 下载并加入 PATH，'
                                 'Linux 用 apt install ffmpeg。缺 Python 包：pip install maimai-ideal-guide 会自动装。'),
                                 classes='hint')
                with VerticalScroll(id='help'):
                    yield Markdown(HELP)
        yield Footer()

    def on_mount(self):
        self.update_check()
        t = self.query_one('#steps', DataTable)
        t.add_column(tr('步骤'), key='title', width=30)
        t.add_column(tr('状态'), key='state', width=10)
        t.add_column(tr('预计 / 进度'), key='info', width=34)
        t.add_column(tr('这一步在做什么'), key='desc')
        self.fill_steps()
        e = self.query_one('#env-table', DataTable)
        e.add_column(tr('项目'), key='k', width=16)
        e.add_column('', key='ok', width=3)
        e.add_column(tr('说明'), key='v')
        try:
            import updater
            self.sub_title = f'{tr("舞萌DX录像防抖 / 正视角还原")}  ·  {updater.version_string()}'
        except Exception:
            pass
        self.refresh_env()
        if self.init_video:
            self.video_changed(self.init_video)
        self.query_one('#video', Input).focus()

    # ------------------------------------------------------------ 工具
    def modes(self):
        return [m for m in ('stab', 'cabinet', 'screen', 'compose') if self.query_one(f'#m-{m}', Checkbox).value]

    # ------------------------------------------------------------ 版式
    def layout_spec(self):
        """“版式与蒙版”页的设置 -> 版式 dict（预设或自定义文件为底，再叠加页面上填了的项）。"""
        q = lambda s: self.query_one(s)
        preset = q('#lay-preset').value
        if preset == '__file__':
            f = os.path.expanduser(q('#lay-file').value.strip())
            if not os.path.isfile(f):
                raise FileNotFoundError(f'{tr("找不到版式文件：")}{f}')
            L, base = cp.load_layout(f)
        else:
            L, base = cp.load_layout(preset)
        num = lambda s: float(q(s).value) if q(s).value.strip() else None
        txt = lambda s: os.path.abspath(os.path.expanduser(q(s).value.strip())) if q(s).value.strip() else None
        if q('#lay-canvas').value:
            w, h = q('#lay-canvas').value.split('x')
            L['canvas'] = {'width': int(w), 'height': int(h)}
            L['main']['fit'] = 'width' if int(h) > int(w) else 'height'
        if q('#lay-main').value:
            L['main']['layer'] = q('#lay-main').value
        if q('#lay-shape').value:
            L['focus']['shape'] = q('#lay-shape').value
        for key, sel in (('radius', '#lay-radius'), ('feather', '#lay-feather')):
            if num(sel) is not None:
                L['focus'][key] = num(sel)
        o = L['focus']['outside']
        for key, sel in (('blur', '#lay-oblur'), ('dim', '#lay-odim'), ('desaturate', '#lay-odesat'), ('tint_alpha', '#lay-tinta')):
            if num(sel) is not None:
                o[key] = num(sel)
        if q('#lay-tint').value.strip():
            o['tint'] = q('#lay-tint').value.strip()
            o.setdefault('tint_alpha', 0.3)
            if not o.get('tint_alpha'):
                o['tint_alpha'] = 0.3
        if txt('#lay-oimg'):
            o['image'] = txt('#lay-oimg')
        if txt('#lay-mask'):
            L['focus']['image'] = txt('#lay-mask')
            L['focus']['shape'] = 'image'
        ovs = [ov for ov in L.get('overlays', [])]
        if q('#lay-pip').value and not any(ov.get('type') == 'pip' for ov in ovs):
            ovs.append({'type': 'pip', 'layer': 'screen', 'x': 0.13, 'y': 0.27, 'size': 0.38, 'shape': 'circle',
                        'border': 0 if txt('#lay-frame') else 0.008, 'border_color': '#ffffff',
                        'frame': txt('#lay-frame'), 'frame_scale': 1.32})
        elif txt('#lay-frame'):
            for ov in ovs:
                if ov.get('type') == 'pip':
                    ov['frame'], ov['border'] = txt('#lay-frame'), 0
        for slot, sel in (('left', '#lay-chart'), ('right', '#lay-right')):
            if txt(sel):
                hit = [ov for ov in ovs if ov.get('type') == 'media' and ov.get('slot') == slot]
                ov = hit[0] if hit else {'type': 'media', 'slot': slot, 'shape': 'roundrect', 'border': 0.006}
                if not hit:
                    ovs.append(ov)
                ov['path'] = txt(sel)
                if slot == 'left' and num('#lay-chart-off') is not None:
                    ov['offset'] = num('#lay-chart-off')
                if slot == 'left':                     # 谱面视频占了左侧槽位，就不再放默认的纯屏幕画中画
                    ovs[:] = [o for o in ovs if not (o.get('type') == 'pip' and o.get('x', 0.5) < 0.5)]
        if txt('#lay-sticker'):
            pos = {'tr': (0.86, 0.18), 'tl': (0.14, 0.18), 'br': (0.86, 0.82), 'bl': (0.14, 0.82)}[q('#lay-sticker-pos').value]
            ovs.append({'type': 'image', 'path': txt('#lay-sticker'), 'x': pos[0], 'y': pos[1], 'width': 0.2})
        L['overlays'] = ovs
        for ov in L['overlays']:                      # 相对路径按版式文件目录解析成绝对路径，存盘后也能用
            for k in ('path', 'frame'):
                if ov.get(k) and not os.path.isabs(os.path.expanduser(ov[k])):
                    ov[k] = os.path.join(base, ov[k])
        for k in ('image',):
            if L['focus'].get(k) and not os.path.isabs(L['focus'][k]):
                L['focus'][k] = os.path.join(base, L['focus'][k])
        return L

    def save_layout(self, path=None):
        L = self.layout_spec()
        path = path or os.path.join(self.out_dir(), 'compose', 'my_layout.json')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        json.dump(L, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        return path

    def out_dir(self):
        v = self.query_one('#out', Input).value.strip()
        if v:
            return os.path.abspath(os.path.expanduser(v))
        from cli import default_out
        return default_out(self.video() or 'video')

    def video(self):
        return os.path.expanduser(self.query_one('#video', Input).value.strip().strip('"').strip("'"))

    def backend(self):
        try:
            return pl.resolve_backend(self.query_one('#backend', Select).value)[0]
        except Exception:
            return 'cpu'

    @work(thread=True, exclusive=True, group='plan')
    def show_plan(self):
        """填好视频后：每一步预计多久、总共多久（已完成的步骤标“已完成”）。"""
        v = self.video()
        if not v or not os.path.exists(v) or self.running:
            return
        try:
            est, total, note = pl.plan(v, self.out_dir(), self.modes() or ('stab',), self.query_one('#backend', Select).value,
                                       self.query_one('#song', Checkbox).value)
        except Exception as e:
            self.call_from_thread(self.query_one('#status', Static).update, f'{tr("预估失败：")}{e}')
            return

        def apply():
            t = self.query_one('#steps', DataTable)
            for k, e in est.items():
                try:
                    t.update_cell(k, 'info', tr('已完成，会跳过') if e is None else f'{tr("预计 约 ")}{pl.fmt_dur(e)}')
                except Exception:
                    pass
            self.query_one('#status', Static).update(note)
        self.call_from_thread(apply)

    @on(Input.Changed, '#video')
    @on(Input.Changed, '#out')
    def _video_changed(self):
        if not self.running:
            self.set_timer(0.6, self.show_plan)

    @on(Select.Changed, '#backend')
    def _backend_changed(self):
        self.fill_steps()
        self.show_plan()
        self.query_one('#status', Static).update(pl.resolve_backend(self.query_one('#backend', Select).value)[1])

    def fill_steps(self):
        t = self.query_one('#steps', DataTable)
        t.clear()
        try:
            lay = self.layout_spec() if 'compose' in self.modes() else None
        except Exception:
            lay = None
        for k, title in pl.step_list(self.modes() or ('stab',), lay, self.backend()):
            t.add_row(title, ICON['wait'], '', pl.DESC.get(k, ''), key=k)

    def set_step(self, key, state, info):
        if key == '__total__':                         # 总进度：已用、全部剩余
            self.query_one('#status', Static).update(info or '')
            return
        t = self.query_one('#steps', DataTable)
        try:
            if state == 'estimate':                    # 开始前：预计耗时
                t.update_cell(key, 'info', f'{tr("预计 ")}{info}')
                return
            if state != 'progress':
                t.update_cell(key, 'state', ICON.get(state, state))
            else:                                      # 每秒一次的进度：状态列转圈，看得出在动
                self._spin = (getattr(self, '_spin', 0) + 1) % len(SPIN)
                t.update_cell(key, 'state', f'{SPIN[self._spin]} {tr("进行中")}')
            t.update_cell(key, 'info', info or '')
        except Exception:
            pass
        if state == 'run':
            self.query_one('#status', Static).update(f'{tr("进行中：")}{dict(pl.step_list(backend=self.backend())).get(key, key)}')

    def log_line(self, s):
        self.query_one('#log', RichLog).write(s)

    def refresh_env(self):
        from cli import env_report
        e = self.query_one('#env-table', DataTable)
        e.clear()
        for k, ok, v in env_report():
            e.add_row(k, '✓' if ok else '✗', v)

    def video_changed(self, v):
        out = self.query_one('#out', Input)
        if v and not out.value.strip() and not __import__('fetch').is_url(v):
            from cli import default_out
            out.placeholder = f'{tr("默认：")}{default_out(os.path.expanduser(v))}'

    # ------------------------------------------------------------ 事件
    @on(OptionList.OptionSelected, '#menu')
    def menu(self, ev):
        self.query_one(ContentSwitcher).current = ev.option.id
        if ev.option.id == 'metric' and not self.query_one('#metric-dir', Input).value:
            self.query_one('#metric-dir', Input).value = self.out_dir()

    @on(Input.Changed, '#video')
    def _video(self, ev):
        self.video_changed(ev.value.strip())

    @on(Checkbox.Changed)
    def _mode(self, ev):
        if ev.checkbox.id and (ev.checkbox.id.startswith('m-') or ev.checkbox.id == 'song') and not self.running:
            self.fill_steps()
            self.show_plan()

    @on(Button.Pressed, '#browse')
    def browse(self):
        v = self.video()
        start = os.path.dirname(v) if v and os.path.isdir(os.path.dirname(v)) else os.path.expanduser('~')

        self.native_pick(start)

    @work(thread=True, exclusive=True, group='pick')
    def native_pick(self, start):
        """先调系统自己的选文件窗口；调不起来（没有图形界面等）再用界面里的列表。"""
        import pickers

        def done(path):
            if path:
                self.query_one('#video', Input).value = path
        try:
            p = pickers.pick_file('video', tr('选择视频文件（回车或双击选中，Esc 取消）').split('（')[0], start)
            if p:
                self.call_from_thread(done, p)
        except Exception:
            self.call_from_thread(self.push_screen, PickVideo(start), done)

    @on(Button.Pressed, '#start')
    def start(self):
        self.launch(only=None)

    @on(Button.Pressed, '#run-one')
    def run_one(self):
        self.query_one(ContentSwitcher).current = 'run'
        self.launch(only=[self.query_one('#step-select', Select).value])

    @on(Button.Pressed, '#stop')
    def stop(self):
        self.cancel.set()
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
        self.log_line(tr('[停止] 已请求停止；下次点开始会从没完成的步骤继续'))

    @on(Button.Pressed, '#open')
    def action_open_out(self):
        d = self.out_dir()
        if not open_path(d):
            self.notify(f'{tr("输出目录还不存在：")}{d}', severity='warning')

    @on(Button.Pressed, '#marker')
    def open_marker(self):
        v = self.video()
        if not v or not os.path.exists(v):
            self.notify(tr('先填视频路径'), severity='warning'); return
        import marker
        if getattr(self, '_marker_srv', None) is not None:
            self._marker_srv[0].shutdown()
        try:
            self._marker_srv = marker.serve(v, self.out_dir(), open_browser=True, log=self.log_line, block=False)
        except Exception as e:
            self.notify(f'{tr("定位器启动失败：")}{e}', severity='error'); return
        self.log_line(tr('[定位器] 浏览器里按住 I / O / D / R 再点鼠标左键标注；标完回来点“开始”，会用标注初始化'))

    @on(Button.Pressed, '#contrib')
    def make_contrib(self):
        d = self.out_dir()
        if not os.path.exists(os.path.join(d, 'work', 'lockJ.npz')):
            self.notify(tr('先跑完一次“开始”，再贡献数据'), severity='warning'); return
        import uploader
        if uploader.available() and time.time() - getattr(self, '_contrib_armed', 0) > 10:
            self._contrib_armed = time.time()     # 直传：包里有视频画面，再按一次才确认上传
            self.notify(tr('包里有视频画面，只发给项目维护者改进算法。10 秒内再按一次“贡献数据”确认上传'), timeout=10)
            return
        self._contrib_armed = 0
        self.contrib_worker(d)

    @work(thread=True, exclusive=True, group='contrib')
    def contrib_worker(self, d):
        import kp_data
        lg = lambda s: self.call_from_thread(self.log_line, f'{tr("[贡献] ")}{s}')
        try:
            pack = kp_data.contribution_pack(d, log=lg)
            import uploader
            if uploader.available():
                res = uploader.upload(pack, 'contrib', log=lg)
                self.call_from_thread(self.notify, tr('已上传，谢谢！编号 ') + str(res.get('id')), timeout=12)
            else:
                kp_data.open_submit_page(pack, log=lg)
                self.call_from_thread(self.notify, tr('贡献包已生成，浏览器里打开了提交页面：先看一眼包里的画面，再把 zip 拖进去提交'), timeout=20)
        except Exception as e:
            self.call_from_thread(self.notify, f'{tr("生成失败：")}{e}', severity='error')

    @on(Button.Pressed, '#pack')
    def make_pack(self):
        d = self.out_dir()
        if not os.path.isdir(d):
            self.notify(f'{tr("输出目录还不存在：")}{d}', severity='warning'); return
        import marker
        try:
            p = marker.pack(d, video=self.video() or None, log=self.log_line)
            self.notify(f'{tr("分析包：")}{p}')
        except Exception as e:
            self.notify(f'{tr("打包失败：")}{e}', severity='error')

    # ------------------------------------------------------------ 更新
    @work(thread=True, exclusive=True, group='update')
    def update_check(self, force=False):
        """启动时（按设置，默认 12 小时最多一次）在后台检查 GitHub 上有没有新版本 / 新模型。"""
        try:
            import updater
            mode = updater.config()['auto_update']
            if mode == 'off' and not force:
                return
            if not force and not updater.due():
                return
            info = updater.check(timeout=6)
            updater.mark_checked()
        except Exception as e:
            if force:
                self.call_from_thread(self.notify, f'{tr("检查更新失败：")}{e}', severity='warning')
            return
        if info.get('error'):
            if force:
                self.call_from_thread(self.notify, info['error'], severity='warning')
            return
        if not info['code'] and not info['models']:
            if force:
                self.call_from_thread(self.notify, tr('已是最新'))
            return
        self._update_info = info
        if info.get('code'):
            nv = info['code'].get('version')
            self.call_from_thread(setattr, self, 'sub_title',
                                  f'{self.sub_title}  ·  {tr("可更新")}' + (f' → v{nv}' if nv else '') + '（Ctrl+U）')
        msg = '；'.join(updater.describe(info))
        if mode == 'auto' and not force:
            self.call_from_thread(self.notify, msg + tr('。正在自动更新…'), timeout=8)
            self.do_update()
        else:
            self.call_from_thread(self.notify, msg + tr('。按 Ctrl+U 更新'), timeout=20)

    def action_next_lang(self):
        import i18n
        order = ['zh', 'ja', 'en']
        nxt = order[(order.index(i18n.get_lang()) + 1) % 3]
        i18n.set_lang(nxt)
        self.notify(tr('界面语言已改为：') + i18n.LANGS[nxt] + tr('（重新打开 maiig 后整个界面都会换过来）'), timeout=6)

    def action_update(self):
        if getattr(self, '_update_info', None):
            self.do_update()
        else:
            self.update_check(force=True)

    @work(thread=True, exclusive=True, group='update-run')
    def do_update(self):
        import updater
        info = self._update_info
        lg = lambda s: self.call_from_thread(self.log_line, f'{tr("[更新] ")}{s}')
        if info['models']:
            updater.update_models(info, lg)
        if info['code']:
            if updater.update_code(info, lg):
                self.call_from_thread(self.notify, tr('程序已更新：按 q 退出后重新打开 maiig 生效'), timeout=30)
                self._update_info = None
                return
        self._update_info = None
        self.call_from_thread(self.notify, tr('更新完成'))

    @on(Button.Pressed, '#env-refresh')
    def _env(self):
        self.refresh_env()

    @on(Button.Pressed, '#measure')
    def measure(self):
        d = os.path.expanduser(self.query_one('#metric-dir', Input).value.strip())
        log = self.query_one('#metric-log', RichLog)
        log.clear()
        log.write(f'{tr("测量 ")}{d}{tr(" …（每个成品几秒到几分钟）")}')
        self.measure_worker(d)

    def action_show_help(self):
        self.query_one(ContentSwitcher).current = 'help'

    # ------------------------------------------------------------ 后台任务
    def launch(self, only):
        if self.running:
            self.notify(tr('已经在运行了'), severity='warning')
            return
        v = self.video()
        import fetch
        if not v or not (os.path.isfile(v) or fetch.is_url(v)):
            self.notify(tr('请先选择视频文件'), severity='error')
            return
        modes = self.modes()
        if not modes:
            self.notify(tr('至少勾选一种成品'), severity='error')
            return
        self.fill_steps()
        self.query_one('#log', RichLog).clear()
        self.running = True
        self.cancel.clear()
        self.procs = []
        self.query_one('#start', Button).disabled = True
        self.query_one('#run-one', Button).disabled = True
        self.query_one('#stop', Button).disabled = False
        force = self.query_one('#force', Checkbox).value
        layout = None
        if 'compose' in modes:
            try:
                layout = self.save_layout()
            except Exception as e:
                self.notify(f'{tr("版式有问题：")}{e}', severity='error')
                self.running = False
                self.query_one('#start', Button).disabled = False
                self.query_one('#run-one', Button).disabled = False
                self.query_one('#stop', Button).disabled = True
                return
        self.pipeline_worker(v, self.out_dir(), modes, force, only, layout, self.query_one('#backend', Select).value,
                             self.query_one('#song', Checkbox).value)

    @work(thread=True, exclusive=True)
    def pipeline_worker(self, video, out, modes, force, only, layout=None, backend=None, song_screen=True):
        t0 = time.time()
        cs = self.call_from_thread
        import fetch
        if fetch.is_url(video):                      # 网络链接：先下载到本机
            try:
                video = fetch.download(video, log=lambda s: None if s.startswith('@progress') else cs(self.log_line, s))
            except Exception as e:
                cs(self.log_line, f'{tr("[出错] ")}{e}')
                cs(self.finished, False, {}, time.time() - t0)
                return
            if not self.query_one('#out', Input).value.strip():
                from cli import default_out
                out = default_out(video)
        cs(self.log_line, f'{tr("视频：")}{video}')
        cs(self.log_line, f'{tr("输出：")}{out}')
        try:
            ok, res = pl.run(video, out, modes, force=force, only=only, layout=layout, backend=backend, song_screen=song_screen,
                             cancel=self.cancel,
                             log=lambda s: cs(self.log_line, s),
                             on_step=lambda k, st, info: cs(self.set_step, k, st, info),
                             proc_holder=self.procs)
        except Exception as e:                       # 不让界面崩掉
            ok, res = False, {}
            cs(self.log_line, f'{tr("[出错] ")}{type(e).__name__}: {e}')
        cs(self.finished, ok and not self.cancel.is_set(), res, time.time() - t0)

    def finished(self, ok, res, dt):
        self.running = False
        self.query_one('#start', Button).disabled = False
        self.query_one('#run-one', Button).disabled = False
        self.query_one('#stop', Button).disabled = True
        m, s = divmod(int(dt), 60)
        if ok:
            self.query_one('#status', Static).update(f'{tr("完成，用时 ")}{m}{tr(" 分 ")}{s}{tr(" 秒")}')
            for k, r in res.items():
                self.log_line(f'{tr("成品 ")}{pl.OUTPUT_NAMES[k]}：{r["main"]}')
                self.log_line(f'{tr("      对比视频：")}{r["compare"]}')
            self.notify(tr('完成！点“打开输出目录”看成品'), timeout=8)
        else:
            self.query_one('#status', Static).update(f'{tr("没有完成（")}{m}{tr(" 分 ")}{s}{tr(" 秒），见日志")}')
            self.notify(tr('没有完成，见日志'), severity='error')

    # ------------------------------------------------------------ 版式页
    def clog(self, s):
        self.query_one('#compose-log', RichLog).write(s)

    @on(Select.Changed, '#lay-preset')
    def lay_preset_changed(self, ev):
        v = ev.value if isinstance(ev.value, str) else ''
        self.query_one('#lay-preset-desc', Static).update(cp.preset_desc(v) if v != '__file__' else '')

    @on(Button.Pressed, '#lay-preview')
    def lay_preview(self):
        try:
            L = self.layout_spec()
        except Exception as e:
            self.notify(str(e), severity='error'); return
        self.clog(tr('生成预览…'))
        self.preview_worker(self.out_dir(), L)

    @on(Button.Pressed, '#lay-compose')
    def lay_compose(self):
        try:
            path = self.save_layout()
        except Exception as e:
            self.notify(str(e), severity='error'); return
        self.clog(f'{tr("版式已存：")}{path}{tr("；开始合成整段（流式，按视频长度需要几分钟）…")}')
        self.compose_worker(self.out_dir(), path)

    @on(Button.Pressed, '#lay-save')
    def lay_save(self):
        try:
            p = self.save_layout()
        except Exception as e:
            self.notify(str(e), severity='error'); return
        self.clog(f'{tr("版式已存：")}{p}{tr("（命令行可用：maiig compose 输出目录 -l ")}{p}）')
        self.notify(tr('版式已保存'))

    @work(thread=True, exclusive=True, group='compose')
    def preview_worker(self, out, L):
        try:
            p = cp.preview(out, L)
            self.call_from_thread(self.clog, f'{tr("预览：")}{p}')
            if not open_path(p):
                self.call_from_thread(self.clog, tr('（没能自动打开图片，请手动打开上面的路径）'))
        except Exception as e:
            self.call_from_thread(self.clog, f'{tr("预览失败：")}{e}')

    @work(thread=True, exclusive=True, group='compose')
    def compose_worker(self, out, path):
        try:
            p = cp.compose(out, path, log=lambda s: self.call_from_thread(self.clog, s))
            self.call_from_thread(self.notify, tr('合成完成'), timeout=6)
        except Exception as e:
            self.call_from_thread(self.clog, f'{tr("合成失败：")}{e}')

    @work(thread=True, exclusive=True, group='metric')
    def measure_worker(self, d):
        import io, contextlib
        from cli import cmd_metric
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                cmd_metric(d)
            except Exception as e:
                print(f'{tr("出错：")}{e}')
        log = self.query_one('#metric-log', RichLog)
        for line in buf.getvalue().splitlines():
            self.call_from_thread(log.write, line)


def run_tui(video=''):
    MaiigApp(video).run()
    return 0


if __name__ == '__main__':
    run_tui(sys.argv[1] if len(sys.argv) > 1 else '')
