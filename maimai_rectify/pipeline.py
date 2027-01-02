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
import json, re, os, shutil, subprocess, sys, time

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
    def __init__(self, key, title, outputs, inputs, cmd, optional_fail=False, group=None, sig=None):
        import i18n
        self.key, self.title = key, i18n.step_title(key, title)
        self.sig = sig                    # 影响结果的选项；变了就要重做（存在 <第一个输出>.sig）
        self.desc = i18n.step_desc(key) or DESC.get(key, '')
        self.group = group                # 同一 group 的相邻步骤互不依赖，同时跑
        self.outputs, self.inputs = outputs, inputs
        self.cmd = cmd                    # callable(ctx) -> list[str] 或 python 函数（返回 None）
        self.optional_fail = optional_fail


# 每一步在做什么（界面“说明”一栏、命令行 [开始] 行）
DESC = {
    'sdr': '把视频转成统一格式（HDR 转普通色彩、固定 29.97 帧/秒），后面每一步都读它',
    'track': '在画面里找到机台的判定环，再一帧一帧跟住它（只能用一个核）',
    'calibrate': '把几十帧叠在一起，精确找出 8 个判定点，修正跟踪的整体偏差',
    'rescue': '把跟踪丢掉的帧（手挡住、画面糊）找回来',
    'lock1': '每帧对准 8 个判定点，把位置锁到亚像素精度（多核）',
    'reloc': '找回选歌、结算这些看不到判定环的段落',
    'lockS': '屏幕层再锁一遍（多核）',
    'lockB': '按键层单独锁定：按键比屏幕凸出来，位置有视差（多核）',
    'ringfix': '修正按键圈的偏心，避免外圈按键变形',
    'fuse': '估计按键层和屏幕层之间的视差，让两层一致',
    'joint': '判定点和按键一起解每帧的位姿，手挡住一部分也稳（多核）',
    'stab': '出片：防抖版（保留原视角，只去掉手抖）',
    'cabinet': '出片：回正机台版（转成正面视角）',
    'screen': '出片：纯屏幕版（只保留圆形屏幕）',
    'compose': '出片：版式合成版（画布、蒙版、画中画、谱面视频）',
    'detect': '模型逐帧找 8 个判定点和 8 个按键（有显卡会快很多）',
    'refine': '以模型结果为起点，每帧用特征点精确对准（多核）',
    'calibrate2': '细化后再校准一次，去掉剩下的整体偏差',
}

class _LocalDesc(dict):
    """pl.DESC.get(key)：按当前界面语言给每一步的说明。"""
    def get(self, k, d=''):
        import i18n
        return i18n.step_desc(k) or dict.get(self, k, d)

    def __getitem__(self, k):
        return self.get(k)


DESC = _LocalDesc(DESC)

# 耗时模型：(每帧秒数, 固定秒数, 是否随核数变快)，基准 = 4 核、720×1280；实测自 IMG_5142（4321 帧）
COST = {
    'sdr': (0.0035, 2, False), 'track': (0.072, 30, False), 'calibrate': (0.0, 40, False), 'rescue': (0.006, 8, False),
    'lock1': (0.017, 30, True), 'reloc': (0.055, 5, False), 'lockS': (0.018, 30, True), 'lockB': (0.017, 30, True),
    'ringfix': (0.002, 5, False), 'fuse': (0.002, 3, False), 'joint': (0.019, 30, True),
    'stab': (0.040, 5, True), 'cabinet': (0.055, 10, True), 'screen': (0.058, 10, True), 'compose': (0.10, 5, False),
    'detect': (0.036, 5, True), 'refine': (0.054, 3, True), 'calibrate2': (0.0, 40, False),
}


def video_frames(video):
    """(帧数, 宽, 高, 时长秒)；帧数按 29.97 帧/秒（sdr 之后的帧率）算。"""
    i = ffprobe_info(video)
    d = i.get('duration') or 0
    return int(round(d * 30000 / 1001)), i.get('width') or 720, i.get('height') or 1280, d


def estimate(key, n, cores, w=720, h=1280, gpu=False):
    pf, fixed, par = COST.get(key, (0.01, 5, False))
    if key == 'detect' and gpu:
        pf = 0.006
    pix = ((w * h) / (720 * 1280)) ** 0.5            # 分辨率：大部分步骤在固定大小的视图里算，不是线性
    t = n * pf * pix * ((4.0 / max(cores, 1)) if par else 1.0) + fixed
    return max(1.0, t)


def fmt_dur(s):
    import i18n
    s = int(round(s))
    if s < 60:
        return i18n.t('sec', n=s)
    if s < 3600:
        return i18n.t('min_sec', m=s // 60, s=s % 60) if s < 600 else i18n.t('min', m=round(s / 60))
    return i18n.t('hour_min', h=s // 3600, m=round((s % 3600) / 60))


LOWRES = 700            # 短边低于这个像素：多半是聊天软件压缩过的副本，判定点太小，定位会明显变差


class Progress:
    """汇总子进程打印的 `@progress 进程号 已完成 总数 lo hi`，给出 0~1 的进度。"""
    def __init__(self):
        self.parts = {}

    PAT = re.compile(r'@progress (\S+?) (\d+) (\d+)(?: (\d+(?:\.\d+)?) (\d+(?:\.\d+)?))?(?=\s|@|$)')

    def feed(self, line):
        """一行里可能有几条（几个子进程同时打印，在 Windows 上会粘成一行），全部认出来；认不出的忽略，绝不抛错。
        返回去掉进度标记后剩下的文字（可能是空串）。"""
        rest = line
        for m in self.PAT.finditer(line):
            try:
                lo, hi = (float(m.group(4)), float(m.group(5))) if m.group(4) else (0.0, 1.0)
                self.parts[m.group(1)] = (int(m.group(2)), max(1, int(m.group(3))), lo, hi)
            except (TypeError, ValueError):
                pass
            rest = rest.replace(m.group(0), '', 1)
        rest = re.sub(r'@progress\S*', '', rest).strip()
        return '' if re.fullmatch(r'[\d.\s]*', rest) else rest

    def frac(self):
        if not self.parts:
            return None
        groups = {}
        for d, t, lo, hi in self.parts.values():
            g = groups.setdefault((lo, hi), [0, 0]); g[0] += d; g[1] += t
        return max(lo + (hi - lo) * min(1.0, d / t) for (lo, hi), (d, t) in groups.items())


def _t(key, **kw):
    import i18n
    return i18n.t(key, **kw)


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


def _tel_run(video, be, modes, layout, ok, failed_step, seconds, retried):
    """匿名使用统计：这次出片的概况（用户同意过才发，只发档位）。"""
    try:
        import telemetry as tel
        if tel.state() is not True:
            return
        info = ffprobe_info(video)
        short = min(info.get('width') or 0, info.get('height') or 0)
        tel.event('run', backend=be, outputs=list(modes), layout=layout, ok=ok, failed_step=failed_step or '',
                  elapsed=tel.bucket_minutes(seconds), video_len=tel.bucket_minutes(info.get('duration')),
                  short_side=tel.bucket_side(short), retries=retried)
    except Exception:
        pass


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


def resolve_backend(backend):
    """cpu = 传统算法；gpu = 关键点模型（kpnet）；yolo = YOLO-pose 模型（可选备选）；
    auto = 有 kpnet 模型且有 GPU 用模型，否则算法。返回 ('cpu'|'gpu'|'yolo', 说明)。"""
    backend = (backend or os.environ.get('MAIIG_BACKEND') or 'auto').lower()
    if backend == 'cpu':
        return 'cpu', _t('be_cpu')
    if backend == 'yolo':
        try:
            import kp_yolo
            yp = kp_yolo.default_yolo_path()
            import ultralytics  # noqa
        except Exception:
            return 'cpu', _t('be_yolo_noul')
        if not yp:
            return 'cpu', _t('be_yolo_nomodel')
        return 'yolo', _t('be_yolo', x=yp)
    try:
        import kpnet as kn
        mp = kn.default_model_path()
    except Exception:
        mp = None
    if backend == 'gpu':
        if not mp:
            return 'cpu', _t('be_gpu_nomodel')
        return 'gpu', _t('be_gpu', x=mp)
    if not mp:
        return 'cpu', _t('be_cpu_nomodel')
    try:
        import onnxruntime as ort
        prov = [p for p in kn.ORT_ORDER if p in ort.get_available_providers()][0]
    except Exception:
        prov = 'CPUExecutionProvider'
    if prov == 'CPUExecutionProvider':
        return 'cpu', _t('be_cpu_nogpu')
    return 'gpu', _t('be_gpu_prov', x=prov)


def build_steps(video, out_dir, modes=('stab', 'cabinet', 'screen'), view_w=720, layout=None, media=None, backend='cpu',
                song_screen=True):
    W = os.path.join(out_dir, 'work')
    w = lambda n: os.path.join(W, n)
    sdr = w('sdr.mp4')
    if backend in ('gpu', 'yolo'):
        det = ['--detector', 'yolo'] if backend == 'yolo' else []
        front = [
            Step('detect', f'模型逐帧找判定点和按键（{"YOLO" if backend == "yolo" else "GPU"} 路线）',
                 [w('track.npz'), w('track_template.png')], [sdr],
                 lambda: [PY, _s('kp_detect.py'), sdr, w('track.npz')] + det, sig=f'detector={backend}'),
            Step('calibrate', '精确校准 8 个判定点（去掉模型的系统偏差）', [w('track_cal.npz'), w('track_cal_template.png')],
                 [w('track.npz')],
                 lambda: [PY, _s('calibrate.py'), sdr, w('track.npz'), w('track_cal.npz'), '--debug', w('calibrate.jpg')],
                 optional_fail=True),
            Step('refine', '逐帧 SIFT 细化（以模型位姿为起点，多核）', [w('track_ref.npz')], [w('track_cal.npz')],
                 lambda: [PY, _s('kp_refine.py'), sdr, w('track_cal.npz'), w('track_cal_template.png'), w('track_ref.npz')]),
            # 细化后位姿稳定，中位图清楚，再校准一次（4861 伪视频：9.9 -> 4.2 px）
            Step('calibrate2', '再校准一次（细化后更准）', [w('track2.npz')], [w('track_ref.npz')],
                 lambda: [PY, _s('calibrate.py'), sdr, w('track_ref.npz'), w('track2.npz'), '--debug', w('calibrate2.jpg')],
                 optional_fail=True),
        ]
    else:
        front = None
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
             lambda: [PY, _s('screenonly.py'), W, 'lockB', '--', PY, _s('dotlock.py'), sdr, w('track2.npz'), w('lockB.npz'),
                      '--eval', '--init', w('lockS.npz'), '--buttons-only']),
        Step('ringfix', '修正键环偏心（外圈按键不变形）', [w('lockBr.npz')], [w('lockB.npz')],
             lambda: [PY, _s('screenonly.py'), W, 'ringfix', '--', PY, _s('ringshift.py'), 'auto', sdr, w('lockB.npz'),
                      w('lockBr.npz'), '--rounds', '3'],
             optional_fail=True),
        Step('fuse', '估计视差、两层一致', [w('lockSf.npz'), w('lockBf.npz')], [w('lockS.npz'), w('lockBr.npz')],
             lambda: [PY, _s('screenonly.py'), W, 'fuse', '--', PY, _s('jointlock.py'), 'fuse', w('lockS.npz'), w('lockBr.npz'),
                      w('lockSf.npz'), w('lockBf.npz')]),
        Step('joint', '内外圈联合锁定', [w('lockJ.npz'), w('lockJB.npz')], [w('lockSf.npz'), w('lockBf.npz')],
             lambda: [PY, _s('screenonly.py'), W, 'joint', '--', PY, _s('dotlock.py'), sdr, w('track2.npz'), w('lockJ.npz'),
                      '--eval', '--init', w('lockSf.npz'), '--joint', w('lockBf.npz'), '--joint-buttons', w('lockJB.npz')]),
    ]
    if front:
        steps = [steps[0]] + front + [st for st in steps if st.key not in ('sdr', 'track', 'calibrate', 'rescue')]
    o = lambda *p: os.path.join(out_dir, *p)
    if 'stab' in modes:
        steps.append(Step('stab', '出片：防抖版', [o('stab', 'stabilized.mp4'), o('stab', 'compare.mp4')], [w('lockJ.npz')],
                          lambda: [PY, _s('stabilize.py'), sdr, w('lockJ.npz'), o('stab')], group='render'))
    if 'cabinet' in modes:
        steps.append(Step('cabinet', '出片：回正机台版', [o('cabinet', 'rectified.mp4'), o('cabinet', 'compare.mp4')],
                          [w('lockJ.npz'), w('lockJB.npz')],
                          lambda: [PY, _s('render3.py'), sdr, w('track2.npz'), o('cabinet'),
                                   'cabinet_song' if song_screen else 'cabinet', str(view_w),
                                   w('lockJ.npz'), w('lockJB.npz')], group='render',
                          sig=f'view={"cabinet_song" if song_screen else "cabinet"} w={view_w}'))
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


def _sig_path(step):
    return step.outputs[0] + '.sig'


def up_to_date(step):
    if not all(os.path.exists(p) for p in step.outputs):
        return False
    if step.sig is not None:
        try:
            if open(_sig_path(step)).read() != step.sig:
                return False
        except OSError:
            return False
    t_out = min(os.path.getmtime(p) for p in step.outputs)
    t_in = max((os.path.getmtime(p) for p in step.inputs if os.path.exists(p)), default=0)
    return t_out >= t_in


def rebuild_template(sdr, track_npz, out_png):
    """跟踪模板图缺了（比如旧版本在 Windows 中文路径下没存成）：用跟踪结果里的参考帧和位姿重建，不用重跑跟踪。"""
    import cv2, numpy as np
    try:
        import cvio  # noqa: F401
    except ImportError:
        from maimai_rectify import cvio  # noqa: F401
    d = np.load(track_npz)
    T, scale, ref = int(d['T']), float(d['scale']), int(d['ref_idx'])
    cap = cv2.VideoCapture(sdr)
    cap.set(cv2.CAP_PROP_POS_FRAMES, ref)
    ok, fr = cap.read()
    if not ok:
        raise IOError(f'读不到参考帧 {ref}：{sdr}')
    g = cv2.resize(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    cv2.imwrite(out_png, cv2.warpPerspective(g, d['H0'], (T, T)))
    return out_png


FALLBACK_KEYS = ('calibrate', 'calibrate2', 'ringfix', 'reloc')   # 有退路的可选步骤；它们退出码 2 = “算法没成功”，不是崩溃


def fallback(step, out_dir):
    """可选步骤失败时的退路：沿用上一步的结果，流水线照常往下走。"""
    W = os.path.join(out_dir, 'work')
    if step.key == 'calibrate':
        shutil.copy(os.path.join(W, 'track.npz'), os.path.join(W, 'track_cal.npz'))
        tpl = os.path.join(W, 'track_template.png')
        if not os.path.exists(tpl):
            rebuild_template(os.path.join(W, 'sdr.mp4'), os.path.join(W, 'track.npz'), tpl)
        shutil.copy(tpl, os.path.join(W, 'track_cal_template.png'))
        return '校准没成功，沿用自动粗定位的结果（规范坐标可能略斜，回正版会差一点，防抖版基本不受影响）'
    if step.key == 'calibrate2':
        shutil.copy(os.path.join(W, 'track_ref.npz'), os.path.join(W, 'track2.npz'))
        return '细化后的再校准没成功，沿用细化结果'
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
    env['PYTHONIOENCODING'] = 'utf-8'           # Windows 中文系统默认 GBK：子进程统一按 UTF-8 输出，日志不乱码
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
        on_step=None, proc_holder=None, view_w=720, layout=None, media=None, backend=None, song_screen=True,
        cancel=None, retries=2):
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
    be, why = resolve_backend(backend)
    log(f'[路线] {why}')
    prev_state = {}
    try:
        prev_state = json.load(open(os.path.join(out_dir, 'work', 'state.json')))
    except Exception:
        pass
    redo_after_sdr = prev_state.get('backend', 'cpu') != be and os.path.exists(os.path.join(out_dir, 'work', 'track2.npz'))
    if redo_after_sdr:
        log(f'[路线] 上次用的是 {prev_state.get("backend", "cpu")} 路线，这次 {be}：除视频转换外全部重做')
    steps = build_steps(video, out_dir, modes, view_w, layout, media, be, song_screen)
    on_step = on_step or (lambda *a: None)
    t_all = time.time()
    retried = [0]
    state = dict(video=video, backend=be, modes=list(modes), started=time.strftime('%Y-%m-%d %H:%M:%S'), steps={})
    if redo_after_sdr or not prev_state:          # 先记下路线，中途中断再跑时不会误判
        json.dump(dict(prev_state, backend=be), open(os.path.join(out_dir, 'work', 'state.json'), 'w'), ensure_ascii=False, indent=1)
    import parallel
    J = parallel.jobs()
    log(f'[并行] 用 {J} 个核（maiig run -j N 可改）')

    todo = [st for st in steps if not only or st.key in only]
    will_run = lambda st: force or bool(only) or not up_to_date(st) or (redo_after_sdr and st.key != 'sdr')

    # ---- 耗时预估：按视频帧数、分辨率、核数和路线
    nf, vw, vh, dur = video_frames(video)
    gpu = be != 'cpu' and any(k in why for k in ('CUDA', 'ROCM', 'MIGraphX', 'Dml', 'CoreML'))
    group_n = {}
    for st in todo:
        if st.group and will_run(st):
            group_n[st.group] = group_n.get(st.group, 0) + 1
    est = {}
    for st in todo:
        if will_run(st):
            k = group_n.get(st.group, 1) if st.group else 1
            e = estimate(st.key, nf, max(1, J // k), vw, vh, gpu)
            if st.key == 'cabinet' and song_screen:
                e *= 1.2
            est[st.key] = e
            on_step(st.key, 'estimate', _t('about', x=fmt_dur(e)))

    def total_left(running):
        """剩余时间：没开始的按预估（乘上已完成步骤的“实际 / 预估”比例），在跑的按进度；同组出片取最长的。"""
        scale = min(2.5, max(0.5, track['act'] / track['est'])) if track['est'] > 0 else 1.0
        serial, groups = 0.0, {}
        for st in todo:
            if st.key in track['finished'] or st.key not in est:
                continue
            left = running[st.key] if st.key in running else est[st.key] * scale
            if st.group:
                groups[st.group] = max(groups.get(st.group, 0.0), left)
            else:
                serial += left
        return serial + sum(groups.values())

    track = dict(act=0.0, est=0.0, finished=set(), running={}, t_all=time.time())
    if est:
        tot = total_left({})
        if 0 < min(vw, vh) < LOWRES:
            log('[注意] ' + _t('lowres', w=vw, h=vh))
        log(f'[预计] 视频 {fmt_dur(dur)}（约 {nf} 帧，{vw}×{vh}），{J} 核，{"GPU" if gpu else "CPU"}；'
            f'要跑 {len(est)} 步，预计共约 {fmt_dur(tot)}（只是估计，跑起来会按实际速度修正）')
        on_step('__total__', 'progress', _t('plan_total', x=fmt_dur(tot)))

    import threading
    lock = threading.Lock()

    def report():
        with lock:
            now = time.time()
            running = {}
            for key, (t0, e, prog, title) in track['running'].items():
                el = now - t0
                f = prog.frac()
                if f is not None and f > 0.03:
                    left = el * (1 - f) / f
                    pct = int(f * 100)
                else:
                    left = max(e - el, e * 0.05)
                    pct = int(min(95, 100 * el / e))
                running[key] = left
                on_step(key, 'progress', _t('prog', pct=pct, el=fmt_dur(el), left=fmt_dur(left)))
            if track['running']:
                names = '、'.join(v[3] for v in track['running'].values())
                on_step('__total__', 'progress', _t('running', names=names, el=fmt_dur(now - track['t_all']),
                                                     left=fmt_dur(total_left(running))))

    stop_tick = threading.Event()

    def ticker():
        while not stop_tick.wait(1.0):
            try:
                report()
            except Exception:
                pass
    threading.Thread(target=ticker, daemon=True).start()

    def do(st, nshare=1, tag=''):
        """跑一步，返回 'done' / 'skip' / 'fallback' / 'fail'。nshare：同时在跑的步骤数（平分核数）。"""
        prog = Progress()
        last_dec = [-1]

        def lg(s):
            try:
                if '@progress' in s:
                    s = prog.feed(s)
                    f = prog.frac() or 0
                    if int(f * 10) > last_dec[0]:            # 日志里每 10% 记一行
                        last_dec[0] = int(f * 10)
                        if 0 < last_dec[0] < 10:
                            log(f'{tag}  进度 {last_dec[0] * 10}%')
                    if not s:
                        return
                log(f'{tag}{s}' if tag else s)
            except Exception:                            # 记日志出问题也不能让流程中断
                pass
        if not force and not only and up_to_date(st) and not (redo_after_sdr and st.key != 'sdr'):
            on_step(st.key, 'skip', _t('skip'))
            log(f'[跳过] {st.title}（已有结果）')
            return 'skip'
        missing = [p for p in st.inputs if not os.path.exists(p)]
        if missing:
            on_step(st.key, 'fail', '缺少上一步的结果')
            log(f'[失败] {st.title}：缺少 {", ".join(os.path.basename(m) for m in missing)}，请先跑前面的步骤')
            return 'fail'
        on_step(st.key, 'run', '')
        e = est.get(st.key, 60.0)
        log(f'[开始] {st.title}（预计约 {fmt_dur(e)}）：{st.desc}')
        t0 = time.time()
        with lock:
            track['running'][st.key] = (t0, e, prog, st.title)
        env = dict(os.environ, MAIIG_JOBS=str(max(1, J // nshare)), MAIIG_LIVE_DIR=os.path.join(out_dir, 'work'))
        attempt = 0
        try:
            while True:
                try:                                   # 处理画面：换步骤时清掉上一步的图
                    os.remove(os.path.join(out_dir, 'work', 'preview.jpg'))
                except OSError:
                    pass
                rc = run_cmd(st.cmd(), lg, env=env, proc_holder=proc_holder)
                ok_now = rc == 0 and all(os.path.exists(p) for p in st.outputs)
                stopped = cancel is not None and cancel.is_set()
                if ok_now or stopped or attempt >= retries:
                    break
                if rc == 2 and st.key in FALLBACK_KEYS:         # 确定性的“没成功”：重试结果一样，直接走退路
                    break
                attempt += 1
                retried[0] += 1
                wait = 5 * attempt
                log(f'[重试] {st.title}：失败了（退出码 {rc}），{wait} 秒后自动重试（第 {attempt}/{retries} 次）')
                on_step(st.key, 'progress', _t('retry_now', w=wait, a=attempt, n=retries))
                if attempt == retries and J > 1:          # 最后一次用一半的核，避开内存 / 资源不够
                    env = dict(env, MAIIG_JOBS=str(max(1, int(env.get('MAIIG_JOBS', J)) // 2)))
                time.sleep(wait)
                prog.parts.clear()
        finally:
            dt = time.time() - t0
            with lock:
                track['running'].pop(st.key, None)
                track['finished'].add(st.key)
                track['act'] += dt; track['est'] += e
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
        if st.sig is not None:
            open(_sig_path(st), 'w').write(st.sig)
        on_step(st.key, 'done', _t('took', x=fmt_dur(dt)))
        log(f'[完成] {st.title}（用时 {fmt_dur(dt)}，预计 {fmt_dur(e)}）')
        return 'done'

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
            run_n = sum(1 for b in batch if force or only or redo_after_sdr or not up_to_date(b))
            with ThreadPoolExecutor(len(batch)) as ex:
                futs = {b.key: ex.submit(do, b, max(1, run_n), f'[{b.key}] ') for b in batch}
                res = {k: f.result() for k, f in futs.items()}
        state['steps'].update(res)
        if 'fail' in res.values():
            stop_tick.set()
            json.dump(state, open(os.path.join(out_dir, 'work', 'state.json'), 'w'), ensure_ascii=False, indent=1)
            if not only:
                _tel_run(video, be, modes, layout, False, next(k for k, v in res.items() if v == 'fail'),
                         time.time() - t_all, retried[0])
            return False, {}
        i += len(batch)
    stop_tick.set()
    state['seconds'] = round(time.time() - t_all)
    try:
        from maimai_rectify import REPO_URL
    except Exception:
        REPO_URL = 'https://github.com/uesrbai/maimai-ideal-guide'
    log(f'完成，用时 {state["seconds"] // 60} 分 {state["seconds"] % 60} 秒。maimai-ideal-guide：{REPO_URL}')
    json.dump(state, open(os.path.join(out_dir, 'work', 'state.json'), 'w'), ensure_ascii=False, indent=1)
    if not only:
        _tel_run(video, be, modes, layout, True, '', state['seconds'], retried[0])
    results = {}
    for m in modes:
        d = os.path.join(out_dir, m)
        main = os.path.join(d, {'stab': 'stabilized.mp4', 'compose': 'composed.mp4'}.get(m, 'rectified.mp4'))
        if os.path.exists(main):
            results[m] = dict(main=main, compare=os.path.join(d, 'compare.mp4'))
    return True, results


def plan(video, out_dir, modes=('stab', 'cabinet', 'screen'), backend=None, song_screen=True, layout=None):
    """开始前的预估：返回 (dict 步骤 -> 预计秒数（已完成的为 None）, 总秒数, 说明文字)。"""
    import parallel
    J = parallel.jobs()
    be, why = resolve_backend(backend)
    modes = expand_modes(modes, layout)
    steps = build_steps(video, out_dir, modes, layout=layout, backend=be, song_screen=song_screen)
    try:
        prev = json.load(open(os.path.join(out_dir, 'work', 'state.json'))).get('backend', 'cpu')
    except Exception:
        prev = be
    redo = prev != be and os.path.exists(os.path.join(out_dir, 'work', 'track2.npz'))
    nf, vw, vh, dur = video_frames(video)
    gpu = be != 'cpu' and any(k in why for k in ('CUDA', 'ROCM', 'MIGraphX', 'Dml', 'CoreML'))
    run_ = [st for st in steps if not up_to_date(st) or (redo and st.key != 'sdr')]
    gn = {}
    for st in run_:
        if st.group:
            gn[st.group] = gn.get(st.group, 0) + 1
    out, serial, groups = {}, 0.0, {}
    for st in steps:
        if st not in run_:
            out[st.key] = None
            continue
        e = estimate(st.key, nf, max(1, J // gn.get(st.group, 1)) if st.group else J, vw, vh, gpu)
        if st.key == 'cabinet' and song_screen:
            e *= 1.2
        out[st.key] = e
        if st.group:
            groups[st.group] = max(groups.get(st.group, 0), e)
        else:
            serial += e
    total = serial + sum(groups.values())
    low = (' ' + _t('lowres', w=vw, h=vh)) if 0 < min(vw, vh) < LOWRES else ''
    note = _t('plan_note', dur=fmt_dur(dur), nf=nf, w=vw, h=vh, j=J, why=why,
              tail=_t('plan_run', n=len(run_), x=fmt_dur(total)) if run_ else _t('plan_all_done')) + low
    return out, total, note


def step_list(modes=('stab', 'cabinet', 'screen', 'compose'), layout=None, backend='cpu'):
    return [(s.key, s.title) for s in build_steps('in.mp4', 'out', expand_modes(modes, layout), layout=layout, backend=backend)]
