"""Align an external music file (the song) to the gameplay video's own sound.

Both signals become onset-strength curves (spectral flux of a log mel
spectrogram: "when does the sound suddenly get louder, per band"). Crowd noise,
button clicks and the arcade's EQ change the loudness, not where the beats
fall, so the cross-correlation peak of the two curves is the offset. A second,
finer pass refines it to about a millisecond.

usage:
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


if __name__ == '__main__':
    {'align': cmd_align, 'selftest': cmd_selftest}[sys.argv[1]](sys.argv[2:])
