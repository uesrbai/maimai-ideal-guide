"""maiig：舞萌DX录像防抖 / 正视角还原。

  maiig                         打开终端交互界面
  maiig run 视频 [选项]          一条命令跑完全流程（适合脚本和 Agent）
      -o, --out 目录             输出目录（默认 ./maiig_out/<视频名>）
      -m, --modes stab,cabinet,screen   要出的成品（默认三个都出）
      --force                    忽略已有结果，全部重做
      --only 步骤[,步骤]         只跑这些步骤（见 maiig steps）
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
    return os.path.join(os.getcwd(), 'maiig_out', safe)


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
    return rows


def cmd_check():
    ok_all = True
    for name, ok, info in env_report():
        ok_all &= ok or name == 'textual'
        print(f'  {"✓" if ok else "✗"} {name:14} {info}')
    print('环境正常' if ok_all else '有缺项，见上')
    return 0 if ok_all else 1


def cmd_steps():
    import pipeline as pl
    for k, t in pl.step_list():
        print(f'  {k:10} {t}')
    return 0


def cmd_run(a):
    import pipeline as pl
    modes = [m.strip() for m in a.modes.split(',') if m.strip()]
    bad = [m for m in modes if m not in pl.OUTPUTS]
    if bad:
        print(f'不认识的成品：{bad}（可选 stab, cabinet, screen）')
        return 2
    out = a.out or default_out(a.video)
    only = [s.strip() for s in a.only.split(',')] if a.only else None
    print(f'视频：{os.path.abspath(a.video)}\n输出：{out}\n成品：{", ".join(pl.OUTPUT_NAMES[m] for m in modes)}')
    ok, res = pl.run(a.video, out, modes, force=a.force, only=only, log=print)
    if ok and res:
        print('\n成品：')
        for m, r in res.items():
            print(f'  {pl.OUTPUT_NAMES[m]}：{r["main"]}\n  {"":{len(pl.OUTPUT_NAMES[m])*2}}对比：{r["compare"]}')
    return 0 if ok else 1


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


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        try:
            from tui import run_tui
        except ImportError as e:
            print(f'交互界面需要 textual：pip install textual（{e}）\n命令行用法：maiig run 视频')
            return 1
        return run_tui()
    from maimai_rectify import __version__
    ap = argparse.ArgumentParser(prog='maiig', description='舞萌DX录像防抖 / 正视角还原。不带参数运行打开交互界面。')
    ap.add_argument('--version', action='version', version=f'maiig {__version__}')
    sub = ap.add_subparsers(dest='cmd')
    r = sub.add_parser('run', help='一条命令跑完全流程')
    r.add_argument('video')
    r.add_argument('-o', '--out')
    r.add_argument('-m', '--modes', default='stab,cabinet,screen')
    r.add_argument('--force', action='store_true')
    r.add_argument('--only')
    sub.add_parser('steps', help='列出全部步骤')
    sub.add_parser('check', help='环境检查')
    mt = sub.add_parser('metric', help='对成品跑独立稳定性指标')
    mt.add_argument('out_dir')
    sub.add_parser('ui', help='打开交互界面')
    a = ap.parse_args(argv)
    if a.cmd == 'run':
        return cmd_run(a)
    if a.cmd == 'steps':
        return cmd_steps()
    if a.cmd == 'check':
        return cmd_check()
    if a.cmd == 'metric':
        return cmd_metric(a.out_dir)
    if a.cmd == 'ui':
        return main([])
    ap.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main())
