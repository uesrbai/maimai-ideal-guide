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
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (Button, Checkbox, ContentSwitcher, DataTable, DirectoryTree, Footer, Header, Input,
                             Label, Markdown, OptionList, RichLog, Select, Static)
from textual.widgets.option_list import Option

import pipeline as pl

VIDEO_EXT = ('.mov', '.mp4', '.m4v', '.mkv', '.avi', '.mts')
ICON = {'wait': '·', 'skip': '↷ 跳过', 'run': '▶ 进行中', 'done': '✓ 完成', 'fail': '✗ 失败', 'fallback': '! 用了退路'}

HELP = """\
# maiig 使用说明

**舞萌DX打歌录像的防抖与正视角还原。** 纯传统算法，CPU 就能跑，不需要显卡。

## 三种成品
- **防抖版**（推荐）：保留拍摄视角，只去掉手抖。
- **回正机台版**：转成正对机台的画面（屏幕 + 8 个按键 + 机台）。
- **纯屏幕版**：只有圆形屏幕，8 个判定点对齐（做谱面、判定识别用）。

每种都会同时出一个**对比视频**（左原片、右成品）。

## 怎么用
1. 左边选 **一键出片**。
2. 填视频路径，或点 **浏览** 选文件（iPhone 的 .mov 可以直接用，HDR 会自动转换）。
3. 勾选要出的成品，点 **开始**。
4. 等步骤表格全部变成 ✓，点 **打开输出目录** 看成品。

处理时间大约是视频时长的 20 倍（4 核 CPU 实测：11 秒视频 4 分钟，三种成品全出），只出一种会快一些。
中途可以点 **停止**；下次再点开始，已经完成的步骤会自动跳过（断点续跑）。

## 其他
- **单步执行**：只重跑某一步（比如改了参数后只重新出片）。
- **检查与指标**：对已出的成品测独立稳定性指标（抖动多少像素）。
- **环境检查**：看 Python 依赖和 ffmpeg 是否装好。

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
    BINDINGS = [Binding('escape', 'dismiss_none', '取消')]

    def __init__(self, start):
        super().__init__()
        self.start = start

    def compose(self) -> ComposeResult:
        with Vertical(id='picker'):
            yield Label('选择视频文件（回车或双击选中，Esc 取消）')
            yield Input(value=self.start, placeholder='目录', id='picker-dir')
            yield VideoTree(self.start, id='picker-tree')
            with Horizontal(classes='row'):
                yield Button('上一级', id='picker-up')
                yield Button('取消', id='picker-cancel')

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
    SUB_TITLE = '舞萌DX录像防抖 / 正视角还原'
    CSS = """
    #menu { width: 22; border: round $primary; }
    #main { padding: 0 1; }
    .row { height: auto; margin: 0 0 1 0; }
    .row Input { width: 1fr; }
    .row Label { width: 10; padding: 1 0 0 0; }
    .row Checkbox { width: auto; margin-right: 2; }
    .row Button { margin-right: 1; }
    #steps { height: 17; border: round $secondary; }
    #log, #metric-log { height: 1fr; min-height: 8; border: round $secondary; }
    #env-table { height: auto; border: round $secondary; }
    #status { height: 1; color: $text-muted; }
    #picker { width: 90%; height: 85%; border: thick $primary; background: $surface; padding: 1; }
    #picker-tree { height: 1fr; }
    PickVideo { align: center middle; }
    .hint { color: $text-muted; margin: 0 0 1 0; }
    """
    BINDINGS = [Binding('q', 'quit', '退出'), Binding('f2', 'show_help', '使用说明'),
                Binding('ctrl+o', 'open_out', '打开输出目录')]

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
            yield OptionList(Option('一键出片', id='run'), Option('单步执行', id='single'),
                             Option('检查与指标', id='metric'), Option('环境检查', id='env'),
                             Option('使用说明', id='help'), id='menu')
            with ContentSwitcher(initial='run', id='main'):
                with Vertical(id='run'):
                    with Horizontal(classes='row'):
                        yield Label('视频')
                        yield Input(value=self.init_video, placeholder='视频文件路径（.mov / .mp4）', id='video')
                        yield Button('浏览', id='browse')
                    with Horizontal(classes='row'):
                        yield Label('输出目录')
                        yield Input(placeholder='默认：./maiig_out/<视频名>', id='out')
                    with Horizontal(classes='row'):
                        yield Label('成品')
                        yield Checkbox('防抖版', True, id='m-stab')
                        yield Checkbox('回正机台版', True, id='m-cabinet')
                        yield Checkbox('纯屏幕版', False, id='m-screen')
                        yield Checkbox('全部重做', False, id='force')
                    with Horizontal(classes='row'):
                        yield Button('开始', variant='success', id='start')
                        yield Button('停止', variant='error', id='stop', disabled=True)
                        yield Button('打开输出目录', id='open')
                    yield Static('', id='status')
                    yield DataTable(id='steps', cursor_type='none', zebra_stripes=True)
                    yield RichLog(id='log', wrap=True, markup=False, max_lines=5000)
                with Vertical(id='single'):
                    yield Static('用“一键出片”页填好的视频和输出目录，只跑选中的一步（前面的步骤要已经跑过）。', classes='hint')
                    with Horizontal(classes='row'):
                        yield Label('步骤')
                        yield Select([(f'{k}  {t}', k) for k, t in pl.step_list()], allow_blank=False, id='step-select')
                        yield Button('运行这一步', variant='primary', id='run-one')
                    yield Static('运行后切回“一键出片”页看进度和日志。', classes='hint')
                with Vertical(id='metric'):
                    yield Static('独立稳定性指标：只看成品画面（不读锁定文件），量高频抖动（px，按 1080 宽换算）。', classes='hint')
                    with Horizontal(classes='row'):
                        yield Label('输出目录')
                        yield Input(placeholder='一键出片的输出目录', id='metric-dir')
                        yield Button('测量', variant='primary', id='measure')
                    yield RichLog(id='metric-log', wrap=True, markup=False)
                with Vertical(id='env'):
                    with Horizontal(classes='row'):
                        yield Button('重新检查', id='env-refresh')
                    yield DataTable(id='env-table', cursor_type='none')
                    yield Static('缺 ffmpeg：Mac 用 brew install ffmpeg，Windows 去 ffmpeg.org 下载并加入 PATH，'
                                 'Linux 用 apt install ffmpeg。缺 Python 包：pip install maimai-ideal-guide 会自动装。',
                                 classes='hint')
                with VerticalScroll(id='help'):
                    yield Markdown(HELP)
        yield Footer()

    def on_mount(self):
        t = self.query_one('#steps', DataTable)
        t.add_column('步骤', key='title', width=34)
        t.add_column('状态', key='state', width=14)
        t.add_column('信息', key='info')
        self.fill_steps()
        e = self.query_one('#env-table', DataTable)
        e.add_column('项目', key='k', width=16)
        e.add_column('', key='ok', width=3)
        e.add_column('说明', key='v')
        self.refresh_env()
        if self.init_video:
            self.video_changed(self.init_video)
        self.query_one('#video', Input).focus()

    # ------------------------------------------------------------ 工具
    def modes(self):
        return [m for m in ('stab', 'cabinet', 'screen') if self.query_one(f'#m-{m}', Checkbox).value]

    def out_dir(self):
        v = self.query_one('#out', Input).value.strip()
        if v:
            return os.path.abspath(os.path.expanduser(v))
        from cli import default_out
        return default_out(self.video() or 'video')

    def video(self):
        return os.path.expanduser(self.query_one('#video', Input).value.strip().strip('"').strip("'"))

    def fill_steps(self):
        t = self.query_one('#steps', DataTable)
        t.clear()
        for k, title in pl.step_list(self.modes() or ('stab',)):
            t.add_row(title, ICON['wait'], '', key=k)

    def set_step(self, key, state, info):
        t = self.query_one('#steps', DataTable)
        try:
            t.update_cell(key, 'state', ICON.get(state, state))
            t.update_cell(key, 'info', info or '')
        except Exception:
            pass
        if state == 'run':
            self.query_one('#status', Static).update(f'进行中：{dict(pl.step_list()).get(key, key)}')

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
        if v and not out.value.strip():
            from cli import default_out
            out.placeholder = f'默认：{default_out(os.path.expanduser(v))}'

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
        if ev.checkbox.id and ev.checkbox.id.startswith('m-') and not self.running:
            self.fill_steps()

    @on(Button.Pressed, '#browse')
    def browse(self):
        v = self.video()
        start = os.path.dirname(v) if v and os.path.isdir(os.path.dirname(v)) else os.path.expanduser('~')

        def done(path):
            if path:
                self.query_one('#video', Input).value = path
        self.push_screen(PickVideo(start), done)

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
        self.log_line('[停止] 已请求停止；下次点开始会从没完成的步骤继续')

    @on(Button.Pressed, '#open')
    def action_open_out(self):
        d = self.out_dir()
        if not open_path(d):
            self.notify(f'输出目录还不存在：{d}', severity='warning')

    @on(Button.Pressed, '#env-refresh')
    def _env(self):
        self.refresh_env()

    @on(Button.Pressed, '#measure')
    def measure(self):
        d = os.path.expanduser(self.query_one('#metric-dir', Input).value.strip())
        log = self.query_one('#metric-log', RichLog)
        log.clear()
        log.write(f'测量 {d} …（每个成品几秒到几分钟）')
        self.measure_worker(d)

    def action_show_help(self):
        self.query_one(ContentSwitcher).current = 'help'

    # ------------------------------------------------------------ 后台任务
    def launch(self, only):
        if self.running:
            self.notify('已经在运行了', severity='warning')
            return
        v = self.video()
        if not v or not os.path.isfile(v):
            self.notify('请先选择视频文件', severity='error')
            return
        modes = self.modes()
        if not modes:
            self.notify('至少勾选一种成品', severity='error')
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
        self.pipeline_worker(v, self.out_dir(), modes, force, only)

    @work(thread=True, exclusive=True)
    def pipeline_worker(self, video, out, modes, force, only):
        t0 = time.time()
        cs = self.call_from_thread
        cs(self.log_line, f'视频：{video}')
        cs(self.log_line, f'输出：{out}')
        try:
            ok, res = pl.run(video, out, modes, force=force, only=only,
                             log=lambda s: cs(self.log_line, s),
                             on_step=lambda k, st, info: cs(self.set_step, k, st, info),
                             proc_holder=self.procs)
        except Exception as e:                       # 不让界面崩掉
            ok, res = False, {}
            cs(self.log_line, f'[出错] {type(e).__name__}: {e}')
        cs(self.finished, ok and not self.cancel.is_set(), res, time.time() - t0)

    def finished(self, ok, res, dt):
        self.running = False
        self.query_one('#start', Button).disabled = False
        self.query_one('#run-one', Button).disabled = False
        self.query_one('#stop', Button).disabled = True
        m, s = divmod(int(dt), 60)
        if ok:
            self.query_one('#status', Static).update(f'完成，用时 {m} 分 {s} 秒')
            for k, r in res.items():
                self.log_line(f'成品 {pl.OUTPUT_NAMES[k]}：{r["main"]}')
                self.log_line(f'      对比视频：{r["compare"]}')
            self.notify('完成！点“打开输出目录”看成品', timeout=8)
        else:
            self.query_one('#status', Static).update(f'没有完成（{m} 分 {s} 秒），见日志')
            self.notify('没有完成，见日志', severity='error')

    @work(thread=True, exclusive=True, group='metric')
    def measure_worker(self, d):
        import io, contextlib
        from cli import cmd_metric
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                cmd_metric(d)
            except Exception as e:
                print(f'出错：{e}')
        log = self.query_one('#metric-log', RichLog)
        for line in buf.getvalue().splitlines():
            self.call_from_thread(log.write, line)


def run_tui(video=''):
    MaiigApp(video).run()
    return 0


if __name__ == '__main__':
    run_tui(sys.argv[1] if len(sys.argv) > 1 else '')
