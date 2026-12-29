"""Align an external music file (the song) to the gameplay video's own sound.

Both signals become onset-strength curves (spectral flux of a log mel
spectrogram: "when does the sound suddenly get louder, per band"). Crowd noise,
button clicks and the arcade's EQ change the loudness, not where the beats
fall, so the cross-correlation peak of the two curves is the offset. A second,
finer pass refines it to about a millisecond.

usage:
  python audio_sync.py segments video.mp4 reference.(mp4|wav|...)
      分段对齐（剪辑过的视频：先放高光再放完整、中间剪掉都可以），打印每段的对应关系；另外打印两边的开歌时间和开歌前节拍声
  python audio_sync.py align video.mp4 music.(mp3|wav|flac|...) out_dir [--mix 0.15]
      -> sync.json (offset, confidence), music_aligned.wav (same length as the video),
         and video_with_music.mp4 (video + aligned music, original sound mixed in at --mix)
  python audio_sync.py selftest video.mp4
      -> cuts a piece of the video's own sound, changes it (EQ, noise, gain), and checks
         that the offset is found again
"""
import os, sys, json, subprocess
import numpy as np
from scipy.signal import stft, fftconvolve

SR = 22050


def load(path, start=None, dur=None):
    cmd = ['ffmpeg', '-v', 'error']
    if start is not None:
        cmd += ['-ss', str(start)]
    cmd += ['-i', path]
    if dur is not None:
        cmd += ['-t', str(dur)]
    cmd += ['-vn', '-ac', '1', '-ar', str(SR), '-f', 'f32le', '-']
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.float32).copy()


def mel_fb(n_fft, n_mels=64, fmin=60, fmax=9000):
    def hz2mel(f): return 2595 * np.log10(1 + f / 700)
    def mel2hz(m): return 700 * (10 ** (m / 2595) - 1)
    edges = mel2hz(np.linspace(hz2mel(fmin), hz2mel(fmax), n_mels + 2))
    bins = np.fft.rfftfreq(n_fft, 1 / SR)
    fb = np.zeros((n_mels, len(bins)))
    for m in range(n_mels):
        lo, c, hi = edges[m], edges[m + 1], edges[m + 2]
        fb[m] = np.clip(np.minimum((bins - lo) / (c - lo), (hi - bins) / (hi - c)), 0, None)
    return fb


def onset_curve(x, hop):
    n_fft = 2048
    _, _, Z = stft(x, SR, nperseg=n_fft, noverlap=n_fft - hop, boundary=None, padded=False)
    S = np.log1p(100 * (mel_fb(n_fft) @ np.abs(Z)))
    flux = np.clip(np.diff(S, axis=1), 0, None).sum(0)
    flux = flux - np.convolve(flux, np.ones(31) / 31, 'same')     # remove slow loudness changes
    flux = np.clip(flux, 0, None)
    return (flux - flux.mean()) / (flux.std() + 1e-9)


def xcorr(a, b):
    """Correlation of a (video) against b (music) for every lag; lag L means music frame 0 sits at video frame L."""
    c = fftconvolve(a, b[::-1], mode='full')
    lags = np.arange(-len(b) + 1, len(a))
    # normalise by overlap length so partial overlaps are not favoured
    ov = np.minimum(len(a), lags + len(b)) - np.maximum(0, lags)
    return lags, c / np.maximum(ov, 1)


def find_offset(video_audio, music):
    hop1 = 512
    a, b = onset_curve(video_audio, hop1), onset_curve(music, hop1)
    lags, c = xcorr(a, b)
    valid = (np.minimum(len(a), lags + len(b)) - np.maximum(0, lags)) > min(len(a), len(b)) * 0.25
    c = np.where(valid, c, -np.inf)
    k = int(np.argmax(c))
    top = c[k]
    mask = np.abs(lags - lags[k]) > 40                  # second-best peak at least ~1 s away
    second = np.max(c[mask & valid]) if (mask & valid).any() else 0
    coarse = lags[k] * hop1 / SR
    # fine pass around the coarse offset, hop 64 (~3 ms), parabolic peak
    hop2 = 64
    a2, b2 = onset_curve(video_audio, hop2), onset_curve(music, hop2)
    lags2, c2 = xcorr(a2, b2)
    centre = int(round(coarse * SR / hop2))
    win = (lags2 > centre - 24) & (lags2 < centre + 24)
    j = np.where(win)[0][np.argmax(c2[win])]
    d = 0.0
    if 0 < j < len(c2) - 1:
        y0, y1, y2 = c2[j - 1], c2[j], c2[j + 1]
        den = y0 - 2 * y1 + y2
        d = 0.5 * (y0 - y2) / den if den < 0 else 0.0
    fine = (lags2[j] + d) * hop2 / SR
    return {'offset_s': float(fine), 'coarse_s': float(coarse), 'peak': float(top),
            'peak_ratio': float(top / second) if second > 0 else float('inf')}


def _norm_xcorr(win, ref):
    """win（短）在 ref（长）里每个位置的归一化相关（皮尔逊）。返回长度 len(ref)-len(win)+1。"""
    n = len(win)
    w = (win - win.mean()) / (win.std() + 1e-9)
    num = fftconvolve(ref, w[::-1], mode='valid')
    c1 = np.convolve(ref, np.ones(n), 'valid')
    c2 = np.convolve(ref ** 2, np.ones(n), 'valid')
    sd = np.sqrt(np.maximum(c2 / n - (c1 / n) ** 2, 1e-12))
    return num / (n * sd)


def align_segments(video_audio, ref, win_s=8.0, hop_s=2.0, min_corr=0.25, min_ratio=1.25, tol_s=0.08):
    """分段对齐：视频音频切成小窗，每个窗各自在参照音频（谱面视频的音乐）里找位置。
    剪辑过的视频（先放高光片段、再放完整一遍、中间剪掉）会得到多段，选歌/结算等没音乐的部分不对。
    返回 [dict(start, end, shift, corr)]：视频时间 t（start<=t<end）对应参照时间 t+shift（秒）。"""
    hop = 512
    a, b = onset_curve(video_audio, hop), onset_curve(ref, hop)
    fr = SR / hop
    W, H = int(win_s * fr), int(hop_s * fr)
    wins = []
    for s0 in range(0, max(1, len(a) - W + 1), H):
        seg = a[s0:s0 + W]
        if seg.std() < 1e-6 or len(seg) < W or len(b) < W:
            continue
        c = _norm_xcorr(seg, b)
        k = int(np.argmax(c))
        far = np.abs(np.arange(len(c)) - k) > fr * 1.0
        second = c[far].max() if far.any() else 0
        ratio = c[k] / max(second, 1e-6)
        if c[k] >= min_corr and ratio >= min_ratio:
            wins.append((s0 / fr, (k - s0) / fr, float(c[k])))
    # 合并：相邻窗偏移相同 -> 一段
    segs = []
    for t0, sh, cc in wins:
        if segs and abs(sh - segs[-1]['shift']) < tol_s and t0 - segs[-1]['last'] <= hop_s * 2.5:
            s = segs[-1]
            s['last'] = t0; s['n'] += 1; s['corr'] = max(s['corr'], cc)
            s['shifts'].append(sh)
        else:
            segs.append(dict(first=t0, last=t0, shift=sh, shifts=[sh], n=1, corr=cc))
    out = []
    for s in segs:
        if s['n'] < 2:                                 # 只有一个窗支持：不可信
            continue
        out.append(dict(start=s['first'], end=s['last'] + win_s, shift=float(np.median(s['shifts'])), corr=s['corr'], windows=s['n']))
    # 精修每段偏移（hop 64 ≈ 3 ms，段内整体相关）
    hop2 = 64
    a2, b2 = onset_curve(video_audio, hop2), onset_curve(ref, hop2)
    fr2 = SR / hop2
    for s in out:
        i0, i1 = int(s['start'] * fr2), min(len(a2), int(s['end'] * fr2))
        seg = a2[i0:i1]
        centre = int(round((s['start'] + s['shift']) * fr2))
        lo, hi = max(0, centre - 40), min(len(b2) - len(seg), centre + 40)
        if hi <= lo or len(seg) < 10:
            continue
        c = _norm_xcorr(seg, b2[lo:hi + len(seg)])
        j = int(np.argmax(c)); d = 0.0
        if 0 < j < len(c) - 1:
            y0, y1, y2 = c[j - 1], c[j], c[j + 1]
            den = y0 - 2 * y1 + y2
            d = 0.5 * (y0 - y2) / den if den < 0 else 0.0
        s['shift'] = float((lo + j + d) / fr2 - s['start'])
    # 边界精修：固定该段偏移，用 1 秒小窗从边缘往里扫，吻合度掉下去的地方就是剪辑点
    def local(t, shift, L=1.0):
        i0, i1 = int(t * fr2), int((t + L) * fr2)
        j0 = i0 + int(round(shift * fr2))
        if i0 < 0 or i1 > len(a2) or j0 < 0 or j0 + (i1 - i0) > len(b2):
            return -1.0
        u, v = a2[i0:i1], b2[j0:j0 + (i1 - i0)]
        if u.std() < 1e-9 or v.std() < 1e-9:
            return -1.0
        return float(np.corrcoef(u, v)[0, 1])
    for s in out:
        ref_c = np.median([local(t, s['shift']) for t in np.arange(s['start'] + 2, s['end'] - 3, 1.0)] or [0.5])
        thr = max(0.15, 0.4 * ref_c)
        e = s['end'] - 1.0
        while e > s['start'] + 1 and local(e, s['shift']) < thr:
            e -= 0.25
        s['end'] = e + 1.0
        b0 = s['start']
        while b0 < s['end'] - 2 and local(b0, s['shift']) < thr:
            b0 += 0.25
        s['start'] = b0
    out.sort(key=lambda s: s['start'])
    for p, q in zip(out[:-1], out[1:]):                # 仍有重叠就在中点切开
        if q['start'] < p['end']:
            m = (p['end'] + q['start']) / 2
            p['end'], q['start'] = m, m
    return out


def music_start(x, min_gap=1.5):
    """音乐开始时间：第一个“前面相对安静、之后持续密集”的强起拍；同时找开歌前等间隔的节拍声（count-in）。
    返回 dict(start, count_in=[...时间], interval)。"""
    hop = 128
    on = onset_curve(x, hop)
    fr = SR / hop
    from scipy.signal import find_peaks
    hi = np.percentile(on, 97)
    pk, _ = find_peaks(on, height=hi * 0.6, distance=int(0.08 * fr))
    start = None
    for i in pk:
        before = on[max(0, i - int(min_gap * fr)): max(0, i - 2)]
        after = pk[(pk > i) & (pk < i + int(4 * fr))]
        if len(after) >= 6 and (len(before) == 0 or before.max() < on[i] * 0.5):
            start = i; break
    if start is None:
        return dict(start=None, count_in=[], interval=None)
    # 开歌前 3 秒内的较弱节拍，找等间隔的一串
    weak, _ = find_peaks(on[max(0, start - int(3 * fr)): start - 2], height=on[start] * 0.12, distance=int(0.15 * fr))
    weak = (weak + max(0, start - int(3 * fr))) / fr
    best = []
    for i in range(len(weak)):
        for j in range(i + 1, len(weak)):
            iv = weak[j] - weak[i]
            if not 0.2 < iv < 1.2:
                continue
            chain = [weak[i], weak[j]]
            while True:
                nxt = [w for w in weak if abs(w - (chain[-1] + iv)) < 0.03]
                if not nxt:
                    break
                chain.append(nxt[0])
            if len(chain) > len(best):
                best = chain
    st = start / fr
    return dict(start=float(st), count_in=[float(c) for c in best] if len(best) >= 3 else [],
                interval=float(np.diff(best).mean()) if len(best) >= 3 else None)


def cmd_align(a):
    video, music, out_dir = a[0], a[1], a[2]
    mix = float(a[a.index('--mix') + 1]) if '--mix' in a else 0.15
    os.makedirs(out_dir, exist_ok=True)
    va, mu = load(video), load(music)
    r = find_offset(va, mu)
    r['meaning'] = 'music time 0 is at video time offset_s (negative: the music started before the video)'
    r['confidence'] = 'high' if r['peak_ratio'] > 1.5 else 'medium' if r['peak_ratio'] > 1.2 else 'low'
    json.dump(r, open(os.path.join(out_dir, 'sync.json'), 'w'), indent=1)
    off = r['offset_s']
    aligned = os.path.join(out_dir, 'music_aligned.wav')
    if off >= 0:
        filt = f'adelay={int(round(off * 1000))}|{int(round(off * 1000))},apad'
        cmd = ['ffmpeg', '-v', 'error', '-y', '-i', music, '-af', filt, '-ar', '48000', '-ac', '2']
    else:
        cmd = ['ffmpeg', '-v', 'error', '-y', '-ss', f'{-off:.4f}', '-i', music, '-af', 'apad', '-ar', '48000', '-ac', '2']
    dur = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', video],
                         capture_output=True, text=True).stdout.strip()
    subprocess.run(cmd + ['-t', dur, aligned], check=True)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', video, '-i', aligned, '-filter_complex',
                    f'[0:a]volume={mix}[o];[1:a][o]amix=inputs=2:normalize=0[a]', '-map', '0:v', '-map', '[a]',
                    '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', os.path.join(out_dir, 'video_with_music.mp4')],
                   check=True)
    print(json.dumps(r, ensure_ascii=False, indent=1))


def cmd_selftest(a):
    video = a[0]
    full = load(video)
    rng = np.random.default_rng(0)
    for start, dur in [(12.0, 120.0), (40.37, 60.0), (0.0, 30.0)]:
        piece = full[int(start * SR): int((start + dur) * SR)].copy()
        # make it "different audio": tilt the EQ, add noise, change the level
        piece = np.convolve(piece, [0.6, 0.3, 0.1], 'same') * 0.4 + rng.normal(0, 0.02, len(piece)).astype(np.float32)
        r = find_offset(full, piece)
        print(f'cut at {start:7.3f}s ({dur:.0f}s): found {r["offset_s"]:8.4f}s  error {1000*(r["offset_s"]-start):+6.1f} ms  '
              f'peak ratio {r["peak_ratio"]:.2f}')


def cmd_segments(a):
    va, ref = load(a[0]), load(a[1])
    for s in align_segments(va, ref):
        print(f"视频 {s['start']:7.2f} ~ {s['end']:7.2f} s  ->  参照 {s['start'] + s['shift']:7.2f} ~ {s['end'] + s['shift']:7.2f} s"
              f"  （偏移 {s['shift']:+.3f} s，相关 {s['corr']:.2f}，{s['windows']} 窗）")
    for name, x in (('视频', va), ('参照', ref)):
        m = music_start(x)
        ci = f"，开歌前节拍 {len(m['count_in'])} 下（间隔 {m['interval']:.3f} s）" if m['count_in'] else ''
        print(f"{name}开歌：{m['start']:.3f} s{ci}" if m['start'] is not None else f'{name}：没找到开歌点')


if __name__ == '__main__':
    {'align': cmd_align, 'selftest': cmd_selftest, 'segments': cmd_segments}[sys.argv[1]](sys.argv[2:])
