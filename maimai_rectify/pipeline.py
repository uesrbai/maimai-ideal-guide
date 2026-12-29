"""一条命令的流水线：视频 -> 防抖版 / 回正机台版 / 纯屏幕版（各带对比视频）。

每一步都是本目录里的一个脚本，作为子进程运行（输出逐行回传，界面和命令行共用）。
中间结果放在 <输出目录>/work/，已完成且比输入新的步骤自动跳过（断点续跑）；--force 全部重做。

步骤：
  sdr        转恒定帧率；HDR（HLG/PQ）同时色调映射成 SDR          -> work/sdr.mp4
  track      自动找机台、挑参考帧、跟踪（track.py auto）           -> work/track.npz
  calibrate  中位图上精确校准 8 个判定点（失败则沿用粗定位）       -> work/track_cal.npz
  rescue     找回丢失帧                                             -> work/track2.npz
  lock1      第一轮 8 点锁定                                        -> work/lockA.npz
  reloc      用机台外圈找回选歌/结算等段落                          -> work/reloc.npz
  lockS      屏幕层锁定                                             -> work/lockS.npz
  lockB      按键层锁定                                             -> work/lockB.npz
  ringfix    修正按键层的键环偏心（斜拍视差被烤进按键模板，不修会变形） -> work/lockBr.npz
  fuse       估视差、两层一致                                       -> work/lockSf.npz, lockBf.npz
  joint      内外圈联合锁定                                         -> work/lockJ.npz, lockJB.npz
  stab       防抖版                                                 -> stab/stabilized.mp4, stab/compare.mp4
  cabinet    回正机台版（按高度取样）                               -> cabinet/rectified.mp4, cabinet/compare.mp4
  screen     纯屏幕版                                               -> screen/rectified.mp4, screen/compare.mp4
  compose    版式合成（画布、焦点蒙版、区域外处理、叠加层，见 compose.py）-> compose/composed.mp4, compose/compare.mp4
"""
import json, os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

OUTPUTS = {                       # 成品 -> 步骤名
    'stab': 'stab', 'cabinet': 'cabinet', 'screen': 'screen', 'compose': 'compose',
}
OUTPUT_NAMES = {'stab': '防抖版', 'cabinet': '回正机台版', 'screen': '纯屏幕版', 'compose': '版式合成版'}


def expand_modes(modes, layout=None):
    """版式合成要用到的底层成品自动加上（比如横屏模糊版式要先有回正机台版）。"""
    modes = list(dict.fromkeys(modes))
    if 'compose' in modes:
        import compose as cp
        for need in cp.layers_for(layout):
            if need not in modes:
                modes.insert(modes.index('compose'), need)
    return modes


class Step:
    def __init__(self, key, title, outputs, inputs, cmd, optional_fail=False, group=None):
        self.key, self.title = key, title
        self.group = group                # 同一 group 的相邻步骤互不依赖，同时跑
        self.outputs, self.inputs = outputs, inputs
        self.cmd = cmd                    # callable(ctx) -> list[str] 或 python 函数（返回 None）
        self.optional_fail = optional_fail


def _s(name):
    return os.path.join(HERE, name)


def ffprobe_info(video):
    try:
        out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                              'stream=color_transfer,width,height,r_frame_rate,nb_frames:format=duration',
                              '-of', 'json', video], capture_output=True, text=True, timeout=60).stdout
        d = json.loads(out)
        st = (d.get('streams') or [{}])[0]
        return dict(transfer=st.get('color_transfer', ''), width=st.get('width'), height=st.get('height'),
                    fps=st.get('r_frame_rate'), frames=st.get('nb_frames'),
                    duration=float(d.get('format', {}).get('duration', 0) or 0))
    except Exception:
        return {}


def sdr_cmd(video, out):
    info = ffprobe_info(video)
    hdr = info.get('transfer') in ('arib-std-b67', 'smpte2084')
    if hdr:
        vf = ('fps=30000/1001,zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,'
              'tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p')
    else:
        vf = 'fps=30000/1001,format=yuv420p'
    return ['ffmpeg', '-y', '-v', 'error', '-stats', '-i', video, '-vf', vf, '-c:v', 'libx264',
            '-preset', 'ultrafast', '-crf', '14', '-c:a', 'copy', out]


def build_steps(video, out_dir, modes=('stab', 'cabinet', 'screen'), view_w=720, layout=None, media=None):
    W = os.path.join(out_dir, 'work')
    w = lambda n: os.path.join(W, n)
    sdr = w('sdr.mp4')
    steps = [
        Step('sdr', '转换视频（HDR→SDR、恒定帧率）', [sdr], [video], lambda: sdr_cmd(video, sdr)),
        Step('track', '自动找机台并跟踪', [w('track.npz')], [sdr] + ([os.path.join(out_dir, 'marks', 'marks.json')]
             if os.path.exists(os.path.join(out_dir, 'marks', 'marks.json')) else []),
             lambda: [PY, _s('track.py'), sdr, 'auto', w('track.npz')]),
        Step('calibrate', '精确校准 8 个判定点', [w('track_cal.npz'), w('track_cal_template.png')], [w('track.npz')],
             lambda: [PY, _s('calibrate.py'), sdr, w('track.npz'), w('track_cal.npz'), '--debug', w('calibrate.jpg')],
             optional_fail=True),
        Step('rescue', '找回丢失帧', [w('track2.npz')], [w('track_cal.npz')],
             lambda: [PY, _s('rescue.py'), sdr, w('track_cal.npz'), w('track_cal_template.png'), w('track2.npz')]),
        Step('lock1', '第一轮 8 点锁定', [w('lockA.npz')], [w('track2.npz')],
             lambda: [PY, _s('dotlock.py'), sdr, w('track2.npz'), w('lockA.npz'), '--eval']),
        Step('reloc', '找回选歌/结算等段落', [w('reloc.npz')], [w('lockA.npz')],
             lambda: [PY, _s('relocalize.py'), sdr, w('lockA.npz'), w('reloc.npz')], optional_fail=True),
        Step('lockS', '屏幕层锁定', [w('lockS.npz')], [w('reloc.npz')],
             lambda: [PY, _s('dotlock.py'), sdr, w('track2.npz'), w('lockS.npz'), '--eval', '--init', w('reloc.npz')]),
        Step('lockB', '按键层锁定', [w('lockB.npz')], [w('lockS.npz')],
             lambda: [PY, _s('dotlock.py'), sdr, w('track2.npz'), w('lockB.npz'), '--eval', '--init', w('lockS.npz'),
                      '--buttons-only']),
        Step('ringfix', '修正键环偏心（外圈按键不变形）', [w('lockBr.npz')], [w('lockB.npz')],
             lambda: [PY, _s('ringshift.py'), 'auto', sdr, w('lockB.npz'), w('lockBr.npz'), '--rounds', '3'],
             optional_fail=True),
        Step('fuse', '估计视差、两层一致', [w('lockSf.npz'), w('lockBf.npz')], [w('lockS.npz'), w('lockBr.npz')],
             lambda: [PY, _s('jointlock.py'), 'fuse', w('lockS.npz'), w('lockBr.npz'), w('lockSf.npz'), w('lockBf.npz')]),
        Step('joint', '内外圈联合锁定', [w('lockJ.npz'), w('lockJB.npz')], [w('lockSf.npz'), w('lockBf.npz')],
             lambda: [PY, _s('dotlock.py'), sdr, w('track2.npz'), w('lockJ.npz'), '--eval', '--init', w('lockSf.npz'),
                      '--joint', w('lockBf.npz'), '--joint-buttons', w('lockJB.npz')]),
    ]
    o = lambda *p: os.path.join(out_dir, *p)
    if 'stab' in modes:
        steps.append(Step('stab', '出片：防抖版', [o('stab', 'stabilized.mp4'), o('stab', 'compare.mp4')], [w('lockJ.npz')],
                          lambda: [PY, _s('stabilize.py'), sdr, w('lockJ.npz'), o('stab')], group='render'))
    if 'cabinet' in modes:
        steps.append(Step('cabinet', '出片：回正机台版', [o('cabinet', 'rectified.mp4'), o('cabinet', 'compare.mp4')],
                          [w('lockJ.npz'), w('lockJB.npz')],
                          lambda: [PY, _s('render3.py'), sdr, w('track2.npz'), o('cabinet'), 'cabinet', str(view_w),
                                   w('lockJ.npz'), w('lockJB.npz')], group='render'))
    if 'screen' in modes:
        steps.append(Step('screen', '出片：纯屏幕版', [o('screen', 'rectified.mp4'), o('screen', 'compare.mp4')],
                          [w('lockJ.npz'), w('lockJB.npz')],
                          lambda: [PY, _s('render3.py'), sdr, w('track2.npz'), o('screen'), 'screen_only', str(view_w),
                                   w('lockJ.npz'), w('lockJB.npz')], group='render'))
    if 'compose' in modes:
        import compose as cp
        lay = layout or 'landscape_blur'
        ins = [cp.layer_path(out_dir, n) for n in cp.layers_for(lay)]
        if os.path.isfile(str(lay)):
            ins.append(os.path.abspath(lay))
        extra = []
        for flag, key in (('--chart', 'left'), ('--right', 'right')):
            if media and media.get(key):
                extra += [flag, os.path.abspath(media[key])]
                ins.append(os.path.abspath(media[key]))
        steps.append(Step('compose', '出片：版式合成版', [o('compose', 'composed.mp4'), o('compose', 'compare.mp4')], ins,
                          lambda: [PY, _s('compose.py'), out_dir, '--layout',
                                   os.path.abspath(lay) if os.path.isfile(str(lay)) else lay] + extra))
    return steps


def up_to_date(step):
    if not all(os.path.exists(p) for p in step.outputs):
        return False
    t_out = min(os.path.getmtime(p) for p in step.outputs)
    t_in = max((os.path.getmtime(p) for p in step.inputs if os.path.exists(p)), default=0)
    return t_out >= t_in


def fallback(step, out_dir):
    """可选步骤失败时的退路：沿用上一步的结果，流水线照常往下走。"""
    W = os.path.join(out_dir, 'work')
    if step.key == 'calibrate':
        shutil.copy(os.path.join(W, 'track.npz'), os.path.join(W, 'track_cal.npz'))
        shutil.copy(os.path.join(W, 'track_template.png'), os.path.join(W, 'track_cal_template.png'))
        return '校准没成功，沿用自动粗定位的结果（规范坐标可能略斜，回正版会差一点，防抖版基本不受影响）'
    if step.key == 'ringfix':
        shutil.copy(os.path.join(W, 'lockB.npz'), os.path.join(W, 'lockBr.npz'))
        return '键环偏心没量出来（按键大多被挡？），沿用按键层锁定，外圈按键可能略有变形'
    if step.key == 'reloc':
        shutil.copy(os.path.join(W, 'lockA.npz'), os.path.join(W, 'reloc.npz'))
        return '没有需要找回的段落（或找回失败），沿用第一轮锁定'
    return None


def run_cmd(cmd, log, env=None, proc_holder=None):
    """运行子进程，逐行回传输出（\\r 进度行也算一行）。返回退出码。"""
    env = dict(os.environ if env is None else env)
    env.setdefault('PYTHONUNBUFFERED', '1')
    env.setdefault('PYTHONWARNINGS', 'ignore')
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, bufsize=0)
    if proc_holder is not None:
        proc_holder.append(p)
    buf = b''
    while True:
        ch = p.stdout.read(1)
        if not ch:
            break
        if ch in (b'\n', b'\r'):
            if buf.strip():
                log(buf.decode('utf-8', 'replace'))
            buf = b''
        else:
            buf += ch
    if buf.strip():
        log(buf.decode('utf-8', 'replace'))
    return p.wait()


def run(video, out_dir, modes=('stab', 'cabinet', 'screen'), force=False, only=None, log=print,
        on_step=None, proc_holder=None, view_w=720, layout=None, media=None):
    """跑流水线。on_step(key, state, info)：state ∈ {'skip','run','done','fail','fallback'}。
    only: 只跑这些步骤（单步执行）。返回 (成功?, 成品路径 dict)。"""
    video, out_dir = os.path.abspath(video), os.path.abspath(out_dir)
    if not os.path.exists(video):
        log(f'找不到视频：{video}')
        return False, {}
    os.makedirs(os.path.join(out_dir, 'work'), exist_ok=True)
    logf = open(os.path.join(out_dir, 'work', 'run.log'), 'a', encoding='utf-8')
    logf.write(f'\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} maiig run {video} modes={list(modes)} =====\n')
    user_log = log
    import threading
    _lk = threading.Lock()

    def log(s):
        with _lk:                       # 几步同时跑时日志不要串行
            logf.write(s + '\n'); logf.flush()
            user_log(s)
    modes = expand_modes(modes, layout)
    steps = build_steps(video, out_dir, modes, view_w, layout, media)
    on_step = on_step or (lambda *a: None)
    t_all = time.time()
    state = dict(video=video, modes=list(modes), started=time.strftime('%Y-%m-%d %H:%M:%S'), steps={})
    import parallel
    J = parallel.jobs()
    log(f'[并行] 用 {J} 个核（maiig run -j N 可改）')

    def do(st, nshare=1, tag=''):
        """跑一步，返回 'done' / 'skip' / 'fallback' / 'fail'。nshare：同时在跑的步骤数（平分核数）。"""
        lg = (lambda s: log(f'{tag}{s}')) if tag else log
        if not force and not only and up_to_date(st):
            on_step(st.key, 'skip', '已完成，跳过')
            log(f'[跳过] {st.title}（已有结果）')
            return 'skip'
        missing = [p for p in st.inputs if not os.path.exists(p)]
        if missing:
            on_step(st.key, 'fail', '缺少上一步的结果')
            log(f'[失败] {st.title}：缺少 {", ".join(os.path.basename(m) for m in missing)}，请先跑前面的步骤')
            return 'fail'
        on_step(st.key, 'run', '')
        log(f'[开始] {st.title}')
        t0 = time.time()
        env = dict(os.environ, MAIIG_JOBS=str(max(1, J // nshare)))
        rc = run_cmd(st.cmd(), lg, env=env, proc_holder=proc_holder)
        dt = time.time() - t0
        ok = rc == 0 and all(os.path.exists(p) for p in st.outputs)
        if not ok and st.optional_fail:
            msg = fallback(st, out_dir)
            if msg:
                log(f'[退路] {msg}')
                on_step(st.key, 'fallback', msg)
                return 'fallback'
        if not ok:
            on_step(st.key, 'fail', f'退出码 {rc}')
            log(f'[失败] {st.title}（退出码 {rc}，{dt:.0f}s）')
            return 'fail'
        on_step(st.key, 'done', f'{dt:.0f}s')
        log(f'[完成] {st.title}（{dt:.0f}s）')
        return 'done'

    todo = [st for st in steps if not only or st.key in only]
    i = 0
    while i < len(todo):
        st = todo[i]
        batch = [st]
        while st.group and i + len(batch) < len(todo) and todo[i + len(batch)].group == st.group:
            batch.append(todo[i + len(batch)])
        if len(batch) == 1:
            res = {st.key: do(st)}
        else:                                   # 互不依赖的出片步骤：同时跑，平分核数
            from concurrent.futures import ThreadPoolExecutor
            run_n = sum(1 for b in batch if force or only or not up_to_date(b))
            with ThreadPoolExecutor(len(batch)) as ex:
                futs = {b.key: ex.submit(do, b, max(1, run_n), f'[{b.key}] ') for b in batch}
                res = {k: f.result() for k, f in futs.items()}
        state['steps'].update(res)
        if 'fail' in res.values():
            json.dump(state, open(os.path.join(out_dir, 'work', 'state.json'), 'w'), ensure_ascii=False, indent=1)
            return False, {}
        i += len(batch)
    state['seconds'] = round(time.time() - t_all)
    json.dump(state, open(os.path.join(out_dir, 'work', 'state.json'), 'w'), ensure_ascii=False, indent=1)
    results = {}
    for m in modes:
        d = os.path.join(out_dir, m)
        main = os.path.join(d, {'stab': 'stabilized.mp4', 'compose': 'composed.mp4'}.get(m, 'rectified.mp4'))
        if os.path.exists(main):
            results[m] = dict(main=main, compare=os.path.join(d, 'compare.mp4'))
    return True, results


def step_list(modes=('stab', 'cabinet', 'screen', 'compose'), layout=None):
    return [(s.key, s.title) for s in build_steps('in.mp4', 'out', expand_modes(modes, layout), layout=layout)]
