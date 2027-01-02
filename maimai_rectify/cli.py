"""maiig：舞萌DX录像防抖 / 正视角还原。

  maiig                         先选打开终端界面还是网页界面（输入 2! 之类可以记住选择）
  maiig run 视频 [选项]          一条命令跑完全流程（适合脚本和 Agent）
      -o, --out 目录             输出目录（默认 ./maiig_out/<视频名>）
      -m, --modes stab,cabinet,screen,compose   要出的成品（默认 stab,cabinet,screen）
      -l, --layout 预设名或JSON   版式合成用的版式（-m 含 compose 时；默认 landscape_blur）
      --chart 视频               左侧槽位：外部谱面示意视频，按音频自动对齐时间线（会自动出版式合成版）
      --right 图片或视频         右侧槽位素材；不给就按版式默认
      --force                    忽略已有结果，全部重做
      --only 步骤[,步骤]         只跑这些步骤（见 maiig steps）
  maiig compose 输出目录 [-l 版式] [--chart 视频] [--right 素材] [--preview [帧号]]   对已出好的成品重新做版式合成
  maiig layouts                 列出内置版式
  maiig mark 视频 [-o 输出目录]   画面框定位器：浏览器里手动标内框 / 外框 / 判定点 / 分区（之后 maiig run 会用它初始化）
  maiig web [--host 0.0.0.0]    打开网页界面（地址、端口打印在终端里；局域网 / frp / 域名访问要口令）
  maiig lang zh|ja|en           界面语言：中文 / 日本語 / English（默认跟系统）
  maiig uninstall               卸载（删 ~/.maiig 和 PATH 入口，不删成品）
  maiig update [--check]        更新程序和模型（从 GitHub）；--auto auto 以后启动时自动更新
  maiig contribute 输出目录      把结果打成训练数据贡献包（帮助改进模型；只在本机生成，不上传）
  maiig pack 输出目录 [-o 包.zip] 打包分析包（标注 + 标注帧对照图 + 缩略图 + 日志，不含整段视频），发给开发者改进算法
  maiig steps                   列出全部步骤
  maiig check                   环境检查（Python 依赖、ffmpeg）
  maiig metric 输出目录          对已出的成品跑独立稳定性指标
  maiig --version
"""
import argparse, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def default_out(video):
    stem = os.path.splitext(os.path.basename(video))[0]
    safe = ''.join(c if (c.isalnum() or c in ' ._-') else '_' for c in stem)
    from web import default_base
    return os.path.join(default_base(), safe)


def confirm_upload():
    """生成包之前先问（生成过程里 ffmpeg 等子进程会读走标准输入）。"""
    import uploader
    if not uploader.available():
        print('还没有设置接收服务的地址：maiig config contrib-url https://你的域名（维护者告诉你）')
        return False
    print('包里有视频画面（可能拍到手、手臂、周围的人），只发给项目维护者，用来改进算法。')
    try:
        ok = input('生成后直接上传吗？[y/N] ').strip().lower() in ('y', 'yes', '是', 'はい')
    except EOFError:
        ok = False
    if not ok:
        print('不上传')
    return ok


def upload_cli(path, kind):
    import uploader
    try:
        uploader.upload(path, kind)
    except Exception as e:
        print(e)
        return 1
    return 0


def env_report():
    """返回 [(项目, 是否正常, 说明)]。"""
    import shutil, platform
    rows = [('Python', sys.version_info >= (3, 10), platform.python_version())]
    for mod in ('numpy', 'scipy', 'cv2', 'textual'):
        try:
            m = __import__(mod)
            rows.append((mod if mod != 'cv2' else 'opencv', True, getattr(m, '__version__', '?')))
        except Exception as e:
            rows.append((mod if mod != 'cv2' else 'opencv', False, f'未安装（{type(e).__name__}）'))
    try:
        import cv2
        cv2.SIFT_create()
        rows.append(('SIFT', True, '可用'))
    except Exception:
        rows.append(('SIFT', False, '不可用：需要 opencv 4.4 以上'))
    for exe in ('ffmpeg', 'ffprobe'):
        p = shutil.which(exe)
        rows.append((exe, bool(p), p or '没找到：请安装 ffmpeg 并加入 PATH'))
    if shutil.which('ffmpeg'):
        import subprocess
        f = subprocess.run(['ffmpeg', '-hide_banner', '-filters'], capture_output=True, text=True).stdout
        rows.append(('ffmpeg zscale', 'zscale' in f, '可用（HDR 转换要用）' if 'zscale' in f else '缺少：HDR 素材无法色调映射（需要带 libzimg 的 ffmpeg）'))
    try:
        import kpnet as kn
        for name, ok, info in kn.gpu_report():
            rows.append((name, ok, info))
    except Exception as e:
        rows.append(('GPU 路线', False, f'检查失败：{e}'))
    return rows


OPTIONAL = ('textual', 'PyTorch（训练）', 'ONNX Runtime（推理）', '关键点模型', 'YOLO 路线（可选）')


def cmd_check():
    ok_all = True
    for name, ok, info in env_report():
        ok_all &= ok or name in OPTIONAL
        print(f'  {"✓" if ok else "✗"} {name:14} {info}')
    print(('环境正常' if ok_all else '有缺项，见上') + '（PyTorch / ONNX Runtime / 关键点模型只有 GPU 路线需要）')
    return 0 if ok_all else 1


def cmd_model(a):
    import subprocess, shutil
    here = os.path.dirname(os.path.abspath(__file__))
    if a.mcmd == 'data':
        cmd = [sys.executable, os.path.join(here, 'kp_data.py'), a.out] + (['--yolo', a.yolo] if a.yolo else [])
        for v in a.video:
            cmd += ['--video', v]
        return subprocess.call(cmd)
    if a.mcmd == 'train':
        cmd = [sys.executable, os.path.join(here, 'kp_train.py'), a.data, a.out, '--epochs', str(a.epochs),
               '--batch', str(a.batch), '--val', a.val] + (['--device', a.device] if a.device else [])
        rc = subprocess.call(cmd)
        if rc == 0:
            print(f'装到默认位置：maiig model install {os.path.join(a.out, "kpnet.onnx")}')
        return rc
    if a.mcmd == 'yolo-data':
        return subprocess.call([sys.executable, os.path.join(here, 'kp_yolo.py'), 'data', a.data, a.out, '--val', a.val])
    if a.mcmd == 'yolo-train':
        rc = subprocess.call([sys.executable, os.path.join(here, 'kp_yolo.py'), 'train', a.yolo_dir, a.out,
                              '--epochs', str(a.epochs), '--model', a.model])
        if rc == 0:
            print(f'装到默认位置：maiig model install {os.path.join(a.out, "yolo", "weights", "best.pt")}')
        return rc
    if a.mcmd == 'mv-data':
        return subprocess.call([sys.executable, '-m', 'maimai_rectify.mvnet.data', a.out] + a.runs + ['--step', str(a.step)],
                               cwd=os.path.dirname(here))
    if a.mcmd == 'mv-train':
        cmd = [sys.executable, '-m', 'maimai_rectify.mvnet.train', a.data, a.out, '--epochs', str(a.epochs), '--bs', str(a.batch),
               '--val', a.val, '--device', a.device or 'auto', '--workers', str(a.workers)] + (['--max-minutes', str(a.max_minutes)] if a.max_minutes else [])
        rc = subprocess.call(cmd, cwd=os.path.dirname(here))
        if rc == 0:
            print(f'装到默认位置：maiig model mv-install {os.path.join(a.out, "mvnet.onnx")}')
        return rc
    if a.mcmd == 'mv-install':
        d = os.path.expanduser('~/.maiig/models')
        os.makedirs(d, exist_ok=True)
        shutil.copy(a.model, os.path.join(d, 'mvnet.onnx' if a.model.endswith('.onnx') else 'mvnet.pt'))
        print(f'已安装：{d}（maiig live 和后续的快速模式会自动用它）')
        return 0
    if a.mcmd == 'fetch-data':
        import kp_fetch
        kp_fetch.fetch(a.out)
        return 0
    if a.mcmd == 'install':
        d = os.path.expanduser('~/.maiig/models')
        os.makedirs(d, exist_ok=True)
        name = 'yolo_pose.pt' if a.onnx.endswith('.pt') else 'kpnet.onnx'
        shutil.copy(a.onnx, os.path.join(d, name))
        print(f'已安装：{os.path.join(d, name)}')
        return 0
    import kpnet as kn
    for name, ok, info in kn.gpu_report():
        print(f'  {"✓" if ok else "·"} {name:18} {info}')
    import pipeline as pl
    print('  默认路线：' + pl.resolve_backend('auto')[1])
    return 0


def cmd_steps():
    import pipeline as pl
    for k, t in pl.step_list():
        print(f'  {k:10} {t}')
    return 0


def cmd_run(a):
    if getattr(a, 'jobs', 0):
        os.environ['MAIIG_JOBS'] = str(a.jobs)
    import pipeline as pl
    modes = [m.strip() for m in a.modes.split(',') if m.strip()]
    bad = [m for m in modes if m not in pl.OUTPUTS]
    if bad:
        print(f'不认识的成品：{bad}（可选 stab, cabinet, screen, compose）')
        return 2
    import fetch
    if fetch.is_url(a.video):                       # 网络视频链接：先下载
        a.video = fetch.download(a.video)
    out = a.out or default_out(a.video)
    only = [s.strip() for s in a.only.split(',')] if a.only else None
    media = {'left': a.chart, 'right': a.right}
    if (a.chart or a.right) and 'compose' not in modes:
        modes.append('compose')
        if not a.layout:
            a.layout = 'chart_landscape'
    modes = pl.expand_modes(modes, a.layout)
    print(f'视频：{os.path.abspath(a.video)}\n输出：{out}\n成品：{", ".join(pl.OUTPUT_NAMES[m] for m in modes)}'
          + (f'\n版式：{a.layout or "landscape_blur"}' if 'compose' in modes else ''))
    ok, res = pl.run(a.video, out, modes, force=a.force, only=only, log=print, layout=a.layout, media=media,
                     backend=a.backend, song_screen=not a.no_song_screen)
    if ok and res:
        print('\n成品：')
        for m, r in res.items():
            print(f'  {pl.OUTPUT_NAMES[m]}：{r["main"]}\n  {"":{len(pl.OUTPUT_NAMES[m])*2}}对比：{r["compare"]}')
    return 0 if ok else 1


def cmd_compose(a):
    import compose as cp
    try:
        media = {'left': a.chart, 'right': a.right}
        if a.preview is not None:
            p = cp.preview(a.out_dir, a.layout, None if a.preview < 0 else a.preview, media=media)
            print(f'预览：{p}')
        else:
            cp.compose(a.out_dir, a.layout, media=media)
    except FileNotFoundError as e:
        print(e)
        return 1
    return 0


def cmd_layouts():
    import json, compose as cp
    for n in cp.presets():
        d = json.load(open(os.path.join(cp.LAYOUT_DIR, n + '.json'), encoding='utf-8'))
        print(f'  {n:16} {d.get("_说明", "")}')
    print(f'自定义：复制 {cp.LAYOUT_DIR} 里的任一 JSON 改，用 -l 你的文件.json；字段说明见 compose.py 开头')
    return 0


def cmd_metric(out_dir):
    import shake_metric as sm
    found = False
    for m, half_pairs, extra in (('stab', ('left', 'right'), {}),
                                 ('cabinet', (None,), dict(stationary=True, exclude=[(0.5, 0.5, 0.25)]))):
        p = os.path.join(out_dir, m, 'compare.mp4' if m == 'stab' else 'rectified.mp4')
        if not os.path.exists(p):
            continue
        found = True
        for h in half_pairs:
            s, _ = sm.measure(p, half=h, **extra)
            label = {'left': '原片', 'right': '防抖成品', None: '回正机台版'}[h]
            print(f'  {label}：{sm.fmt(s)}')
    if not found:
        print('这个目录里还没有成品（stab/compare.mp4 或 cabinet/rectified.mp4）')
        return 1
    return 0


def open_tui():
    try:
        from tui import run_tui
    except ImportError as e:
        print(f'终端界面需要 textual：pip install textual（{e}）\n命令行用法：maiig run 视频')
        return 1
    return run_tui()


def choose_ui():
    """不带参数运行 maiig：先问打开终端界面还是网页界面（可以记住选择）。"""
    try:
        import updater
        pref = updater.config().get('ui', 'ask')
    except Exception:
        updater, pref = None, 'ask'
    if pref == 'tui':
        return open_tui()
    if pref == 'web':
        import web
        web.serve()
        return 0
    if not sys.stdin.isatty():                  # 没有可交互的终端（被别的程序调用）：直接开终端界面
        return open_tui()
    from i18n import t
    print(t('choose_title'))
    print(t('choose_1'))
    print(t('choose_2'))
    try:
        a = input(t('choose_ask')).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return 0
    remember = a.endswith('!')
    a = a.rstrip('!').strip() or '1'
    choice = 'web' if a in ('2', 'web', 'w', '网页') else 'tui'
    if remember and updater:
        updater.set_config(ui=choice)
        print(t('choose_saved', x=t('ui_web') if choice == 'web' else t('ui_tui')))
    if choice == 'web':
        import web
        web.serve()
        return 0
    return open_tui()


def _telemetry(cmd, interactive):
    """匿名使用统计：交互启动时问一次（默认不同意），同意过的记一下用了哪个功能。出错不影响任何功能。"""
    try:
        import telemetry as tel
        if interactive:
            tel.ask_terminal()
        tel.daily_start()
        if cmd in tel.FEATURES and cmd not in ('run', 'live'):      # run / live 结束时自己记（带结果）
            tel.event(cmd)
    except Exception:
        pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        _telemetry('ui', True)
        return choose_ui()
    if not ({'-h', '--help', '--version'} & set(argv)):
        _telemetry(argv[0], argv[0] in ('ui', 'web', 'live'))
    if argv[0] == 'live':                          # 实时模式：参数原样交给 live.py
        import live
        return live.main(argv[1:])
    if argv[0] == 'contrib-server':                # 参数原样交给接收服务
        import contrib_server
        return contrib_server.main(argv[1:])
    from maimai_rectify import __version__
    ap = argparse.ArgumentParser(prog='maiig', description='舞萌DX录像防抖 / 正视角还原。不带参数运行：先选终端界面还是网页界面。')
    try:
        from maimai_rectify import updater as _up
        _vs = _up.version_string()
    except Exception:
        _vs = f'v{__version__}'
    ap.add_argument('--version', action='version', version=f'maiig {_vs}')
    sub = ap.add_subparsers(dest='cmd')
    r = sub.add_parser('run', help='一条命令跑完全流程')
    r.add_argument('video')
    r.add_argument('-o', '--out')
    r.add_argument('-m', '--modes', default='stab,cabinet,screen')
    r.add_argument('--force', action='store_true')
    r.add_argument('-j', '--jobs', type=int, default=0, help='用几个核（默认全部；1 = 不并行）')
    r.add_argument('--no-song-screen', action='store_true', help='回正机台版不带上方歌曲屏（默认带）')
    r.add_argument('-b', '--backend', default=None, choices=['auto', 'cpu', 'gpu', 'yolo'],
                   help='cpu = 传统算法；gpu = 关键点模型；yolo = YOLO-pose 模型（可选）；auto（默认）= 有模型且有 GPU 用模型')
    r.add_argument('--only')
    r.add_argument('-l', '--layout')
    r.add_argument('--chart')
    r.add_argument('--right')
    c = sub.add_parser('compose', help='对已出好的成品重新做版式合成')
    c.add_argument('out_dir')
    c.add_argument('-l', '--layout', default='landscape_blur')
    c.add_argument('--preview', type=int, nargs='?', const=-1, help='只出一帧预览 PNG（可给帧号）')
    c.add_argument('--chart', help='左侧槽位：外部谱面示意视频（自动按音频对时）')
    c.add_argument('--right', help='右侧槽位素材（图片或视频）')
    sub.add_parser('layouts', help='列出内置版式')
    mk = sub.add_parser('mark', help='画面框定位器（浏览器里手动标注）')
    mk.add_argument('video')
    mk.add_argument('-o', '--out')
    mk.add_argument('--port', type=int, default=8765)
    mk.add_argument('--no-browser', action='store_true')
    cs = sub.add_parser('contrib-server', help='（维护者用）数据包接收服务：用户直接上传贡献包 / 分析包')
    cs.add_argument('rest', nargs=argparse.REMAINDER)
    cf = sub.add_parser('config', help='设置：contrib-url / contrib-key（数据包直传的地址和口令）、telemetry on|off（匿名使用统计）')
    cf.add_argument('name', choices=['contrib-url', 'contrib-key', 'telemetry', 'show'])
    cf.add_argument('value', nargs='?')
    pk = sub.add_parser('pack', help='打包分析包')
    pk.add_argument('--upload', action='store_true', help='生成后直接上传到维护者的接收服务（会先问你）')
    pk.add_argument('out_dir')
    pk.add_argument('-o', '--output')
    md = sub.add_parser('model', help='GPU 路线的关键点模型：生成数据 / 训练 / 安装 / 检查')
    msub = md.add_subparsers(dest='mcmd')
    m1 = msub.add_parser('data', help='由已锁定的结果生成训练数据')
    m1.add_argument('out'); m1.add_argument('--yolo'); m1.add_argument('--video', action='append', default=[])
    m2 = msub.add_parser('train', help='训练（自动用 NVIDIA / AMD / Mac GPU）')
    m2.add_argument('data'); m2.add_argument('out', nargs='?', default='maiig_model')
    m2.add_argument('--epochs', type=int, default=60); m2.add_argument('--batch', type=int, default=16)
    m2.add_argument('--val', default='IMG_4861'); m2.add_argument('--device', default=None)
    m4 = msub.add_parser('yolo-data', help='把训练数据转成 YOLO-pose 数据集')
    m4.add_argument('data'); m4.add_argument('out'); m4.add_argument('--val', default='IMG_4861')
    m5 = msub.add_parser('yolo-train', help='训练 YOLO-pose（需要 pip install ultralytics）')
    m5.add_argument('yolo_dir'); m5.add_argument('out', nargs='?', default='maiig_yolo')
    m5.add_argument('--epochs', type=int, default=100); m5.add_argument('--model', default='yolo11n-pose.pt')
    m3 = msub.add_parser('install', help='把训练好的 kpnet.onnx 或 YOLO 的 best.pt 装到 ~/.maiig/models/')
    m3.add_argument('onnx')
    msub.add_parser('check', help='检查 GPU 和模型')
    v1 = msub.add_parser('mv-data', help='新视觉模型 mvnet：由跑完完整流程的输出目录生成训练片段')
    v1.add_argument('out'); v1.add_argument('runs', nargs='+'); v1.add_argument('--step', type=int, default=3)
    v2 = msub.add_parser('mv-train', help='训练 mvnet（自动用 NVIDIA / AMD / Mac M 系列 / CPU）')
    v2.add_argument('data'); v2.add_argument('out', nargs='?', default='maiig_mvnet')
    v2.add_argument('--val', default='', help='不参加训练、只用来评估的视频（输出目录名，逗号分隔）')
    v2.add_argument('--epochs', type=int, default=40); v2.add_argument('--batch', type=int, default=32)
    v2.add_argument('--device', default=None); v2.add_argument('--workers', type=int, default=4)
    v2.add_argument('--max-minutes', type=float, default=0)
    v3 = msub.add_parser('mv-install', help='把训练好的 mvnet.onnx 装到 ~/.maiig/models/')
    v3.add_argument('model')
    m6 = msub.add_parser('fetch-data', help='下载社区贡献的训练数据（Release dataset）合并成一个目录')
    m6.add_argument('out')
    ct = sub.add_parser('contribute', help='把一次运行的结果打成训练数据贡献包（默认只在本机生成；--upload 直接传给维护者）')
    ct.add_argument('--upload', action='store_true', help='生成后直接上传到维护者的接收服务（会先问你）')
    ct.add_argument('out_dir'); ct.add_argument('-o', '--output'); ct.add_argument('--step', type=int, default=10)
    ct.add_argument('--submit', action='store_true', help='打包后打开预先填好的 GitHub Issue 页面（把 zip 拖进去提交）')
    wb = sub.add_parser('web', help='打开网页界面（本机服务，打印地址和端口，一直运行到主动停止）')
    wb.add_argument('--host', default='127.0.0.1', help='127.0.0.1 只给本机；0.0.0.0 给局域网 / frp / 域名（需要口令）')
    wb.add_argument('--port', type=int, default=8765)
    wb.add_argument('--out-base', default=None, help='成品保存在哪（默认：用户的“视频”文件夹 / maiig_out）')
    wb.add_argument('--token', default=None, help='访问口令（--host 0.0.0.0 时不给就随机生成）')
    wb.add_argument('--no-browser', action='store_true')
    lg = sub.add_parser('lang', help='界面语言 / 表示言語 / interface language')
    lg.add_argument('lang', nargs='?', choices=['zh', 'ja', 'en'])
    un = sub.add_parser('uninstall', help='卸载 maiig（不删成品）')
    un.add_argument('--yes', action='store_true')
    up = sub.add_parser('update', help='更新程序和模型（从 GitHub）')
    up.add_argument('--check', action='store_true', help='只检查'); up.add_argument('--yes', action='store_true', help='不问直接更新')
    up.add_argument('--auto', choices=['ask', 'auto', 'off'], help='启动时：先问 / 自动更新 / 不检查')
    sub.add_parser('steps', help='列出全部步骤')
    sub.add_parser('check', help='环境检查')
    mt = sub.add_parser('metric', help='对成品跑独立稳定性指标')
    mt.add_argument('out_dir')
    sub.add_parser('live', help='实时模式（测试版）：摄像头 / 采集卡 / 文件 -> 防抖或回正 -> OBS，声音画面一起延迟（maiig live --help）')
    ui = sub.add_parser('ui', help='打开终端界面')
    ui.add_argument('--default', choices=['ask', 'tui', 'web'], help='不带参数运行 maiig 时：每次都问 / 直接终端界面 / 直接网页界面')
    a = ap.parse_args(argv)
    if a.cmd == 'run':
        return cmd_run(a)
    if a.cmd == 'compose':
        return cmd_compose(a)
    if a.cmd == 'layouts':
        return cmd_layouts()
    if a.cmd == 'mark':
        import marker
        marker.serve(a.video, a.out or default_out(a.video), a.port, not a.no_browser)
        return 0
    if a.cmd == 'pack':
        import marker
        if a.upload and not confirm_upload():
            return 1
        p = marker.pack(a.out_dir, a.output)
        if a.upload:
            return upload_cli(p, 'analysis')
        return 0
    if a.cmd == 'config' and a.name == 'telemetry':
        import telemetry as tel
        from i18n import t
        if a.value in ('on', 'off'):
            tel.set_enabled(a.value == 'on')
        st = tel.state()
        print(t('tel_status', x=t('tel_st_on') if st else (t('tel_st_off') if st is False else t('tel_st_unset')),
                url=tel.endpoint() or t('tel_no_url')))
        print(t('tel_what'))
        print(tel.preview())
        if os.path.exists(tel.SENT):
            print(t('tel_sent_log', p=tel.SENT))
        return 0
    if a.cmd == 'config':
        import updater
        key = {'contrib-url': 'contrib_url', 'contrib-key': 'contrib_key'}.get(a.name)
        if key and a.value is not None:
            updater.set_config(**{key: a.value})
        import uploader
        u, k = uploader.endpoint()
        print(f'contrib-url: {u or "（未设置）"}\ncontrib-key: {"已设置" if k else "（未设置）"}')
        return 0
    if a.cmd == 'web':
        import web
        web.serve(a.host, a.port, a.out_base or os.environ.get('MAIIG_OUT') or web.default_base(), a.token or os.environ.get('MAIIG_TOKEN') or None, not a.no_browser)
        return 0
    if a.cmd == 'lang':
        import i18n
        if a.lang:
            i18n.set_lang(a.lang)
            print(i18n.t('lang_set', x=i18n.LANGS[a.lang]))
        else:
            print(f'{i18n.get_lang()}  ({"  ".join(f"{k}={v}" for k, v in i18n.LANGS.items())})')
        return 0
    if a.cmd == 'uninstall':
        import uninstall
        return uninstall.main(a.yes)
    if a.cmd == 'update':
        import updater
        return updater.main((['--check'] if a.check else []) + (['--yes'] if a.yes else []) + (['--auto', a.auto] if a.auto else []))
    if a.cmd == 'contribute':
        import kp_data
        if a.upload and not confirm_upload():
            return 1
        pack = kp_data.contribution_pack(a.out_dir, a.output, a.step)
        if a.upload:
            return upload_cli(pack, 'contrib')
        if a.submit:
            kp_data.open_submit_page(pack)
        return 0
    if a.cmd == 'model':
        return cmd_model(a)
    if a.cmd == 'steps':
        return cmd_steps()
    if a.cmd == 'check':
        return cmd_check()
    if a.cmd == 'metric':
        return cmd_metric(a.out_dir)
    if a.cmd == 'ui':
        if a.default:
            import updater
            updater.set_config(ui=a.default)
            print({'ask': '以后运行 maiig 每次都问打开哪个界面', 'tui': '以后运行 maiig 直接打开终端界面',
                   'web': '以后运行 maiig 直接打开网页界面'}[a.default])
            return 0
        return open_tui()
    ap.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main())
