"""校验 shake_metric.py：合成多档已知抖动的视频，比较指标与真值。

  - 抖动 0：只剩慢速平移，测出的就是指标的噪声底
  - 逐帧：指标的共模高频位移向量与真值的相关、误差
验收（写在 HANDOFF §8）：噪声底 p95 ≤ 0.3 px；各档 p50/p95 与真值相差 ≤ 15% 或 0.2 px；逐帧相关 ≥ 0.9。

usage: python tools/validate_shake_metric.py DATASET_DIR [WORKDIR] [--frames 240]
"""
import os, sys, subprocess
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'maimai_rectify'))
import numpy as np
import shake_metric as sm

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    root = sys.argv[1]
    work = sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith('--') else '/tmp/maimai_shake_validate'
    frames = int(sys.argv[sys.argv.index('--frames') + 1]) if '--frames' in sys.argv else 240
    os.makedirs(work, exist_ok=True)
    ok_all = True
    print(f'{"注入 RMS":>8} | {"真值 p50":>8} {"指标 p50":>8} | {"真值 p95":>8} {"指标 p95":>8} | {"逐帧相关":>8} {"逐帧误差 p95":>10} | 结论')
    for seed, jit in enumerate((0.0, 0.5, 1.0, 2.0, 4.0)):
        v, g = os.path.join(work, f'j{jit}.mp4'), os.path.join(work, f'j{jit}.csv')
        subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'make_shaky_video.py'), root, v, g,
                        '--jitter', str(jit), '--frames', str(frames), '--seed', str(seed)],
                       check=True, stdout=subprocess.DEVNULL)
        s, (m, k) = sm.measure(v)
        G = np.loadtxt(g, delimiter=',', skiprows=1)
        e = int(np.ceil(2 * 0.1 * 30))
        sel = np.isfinite(m['jitter'])
        sel[:e] = False; sel[-e:] = False
        gj, mj = G[sel, 1], m['jitter'][sel] * k
        gv, mv = G[sel, 2:4], np.column_stack([m['dx'], m['dy']])[sel] * k
        err = np.linalg.norm(gv - mv, axis=1)
        corr = np.corrcoef(gv.ravel(), mv.ravel())[0, 1] if jit > 0 else float('nan')
        gp50, gp95, mp50, mp95 = (np.percentile(gj, 50), np.percentile(gj, 95), np.percentile(mj, 50), np.percentile(mj, 95))
        close = lambda a, b: abs(a - b) <= max(0.2, 0.15 * b)
        if jit == 0:
            ok = mp95 <= 0.3
        else:
            ok = close(mp50, gp50) and close(mp95, gp95) and corr >= 0.9
        ok_all &= ok
        print(f'{jit:8.1f} | {gp50:8.2f} {mp50:8.2f} | {gp95:8.2f} {mp95:8.2f} | {corr:8.3f} {np.percentile(err, 95):10.2f} | '
              f'{"通过" if ok else "不通过"}  （覆盖 {s["coverage"]:.0%}）', flush=True)
    print('全部通过' if ok_all else '有不通过的档位')
    sys.exit(0 if ok_all else 1)


if __name__ == '__main__':
    main()
