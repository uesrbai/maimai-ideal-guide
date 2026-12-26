"""联合锁定的受控仿真：真值用 data/ 里一段素材的真实相机运动和真实视差，模拟检测噪声和遮挡，
比较三种求解：只用判定点 / 判定点 + 按键 / 判定点 + 按键 + 音符轨道约束。

遮挡模型（每帧独立抽）：手臂挡住一段连续扇区的判定点（60% 的帧，90~200°），手挡住一段按键（50%，45~135°）；
另有 10% 的帧判定点全部看不到（菜单、特效爆满）。检测噪声：判定点 1.0 px、按键 1.5 px、音符 2 px（全分辨率）。
音符：每帧泊松(4) 个，半径 0.3~0.95，20% 是外点（星星滑条离开轨道）。先验位姿 = 真值 + 约 5 px 的跟踪误差。

usage: python tools/sim_jointlock.py data/IMG_5980/lockS3.npz data/IMG_5980/lockB3r2.npz [--frames 600] [--lane-known] [--hard]
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'maimai_rectify'))
import numpy as np
import jointlock as jl

rng = np.random.default_rng(0)
LANE_KNOWN = '--lane-known' in sys.argv          # 视频里音符的轨道可由运动轨迹确定
HARD = '--hard' in sys.argv                      # 按键也大量被挡


def arc_mask(width_deg):
    c = rng.uniform(0, 360)
    a = np.degrees(jl.ANG)
    d = np.abs((a - c + 180) % 360 - 180)
    return d < width_deg / 2


def main():
    lockS, lockB = sys.argv[1], sys.argv[2]
    nf = int(sys.argv[sys.argv.index('--frames') + 1]) if '--frames' in sys.argv else 600
    _, Gs, vs = jl.load_G(lockS)
    _, Gb, vb = jl.load_G(lockB)
    both = vs & vb
    Ws, _ = jl.estimate_parallax(Gs, Gb, both)
    idx = np.where(both)[0]
    idx = idx[np.linspace(0, len(idx) - 1, nf).astype(int)]
    res = {m: dict(scr=[], key=[]) for m in ('dots', 'dots+keys', 'dots+keys+lanes', 'dots+keys+hits')}
    cond = []
    for i in idx:
        Gt, w = jl.norm_G(Gs[i]), Ws[i]
        dots = jl.proj(Gt, jl.DOTS) + rng.normal(0, 1.0, (8, 2))
        keys = jl.proj(jl.layer_G(Gt, w), jl.KEYS) + rng.normal(0, 1.5, (8, 2))
        hidden_all = rng.random() < 0.10
        if hidden_all:
            dots[:] = np.nan
        elif rng.random() < 0.6:
            dots[arc_mask(rng.uniform(90, 200))] = np.nan
        if rng.random() < (0.9 if HARD else 0.5):
            keys[arc_mask(rng.uniform(135, 250) if HARD else rng.uniform(45, 135))] = np.nan
        notes = []
        for _ in range(rng.poisson(4)):
            k = rng.integers(8)
            r = rng.uniform(0.3, 0.95)
            outlier = rng.random() < 0.2
            ang = jl.ANG[k] if not outlier else rng.uniform(0, 2 * np.pi)
            p = jl.proj(Gt, np.array([[r * np.sin(ang), -r * np.cos(ang)]]))[0] + rng.normal(0, 2.0, 2)
            notes.append((p[0], p[1], int(k) if LANE_KNOWN else -1))
        # 判定时刻的音符（谱面 + 音频对点给出“此刻在第 k 个判定点”）：每帧泊松(0.3)，一半被手挡住
        hits = []
        for _ in range(rng.poisson(0.3)):
            k = int(rng.integers(8))
            if rng.random() < 0.5:
                p = jl.proj(Gt, jl.DOTS[k][None])[0] + rng.normal(0, 1.5, 2)
                hits.append((p[0], p[1], k))
        # 先验：真值 + 跟踪误差（锚点约 5 px）
        src = jl.proj(Gt, jl.ANCH).astype(np.float32)
        import cv2
        D = cv2.getPerspectiveTransform(src, (src + rng.normal(0, 5.0, (4, 2))).astype(np.float32))
        G0 = jl.norm_G(D @ Gt)
        n_dots = int(np.isfinite(dots[:, 0]).sum())
        cond.append(n_dots)
        for m in res:
            G, _ = jl.solve_frame(G0, w, dots=dots,
                                  keys=keys if 'keys' in m else None,
                                  notes=notes if 'lanes' in m else None,
                                  hits=hits if 'hits' in m else None)
            res[m]['scr'].append(np.abs(jl.proj(G, jl.DOTS) - jl.proj(Gt, jl.DOTS)).max())
            res[m]['key'].append(np.abs(jl.proj(jl.layer_G(G, w), jl.KEYS) - jl.proj(jl.layer_G(Gt, w), jl.KEYS)).max())
    cond = np.array(cond)
    groups = [('全部帧', np.ones(len(cond), bool)), ('判定点 ≥6 个可见', cond >= 6),
              ('判定点 2~5 个', (cond >= 2) & (cond <= 5)), ('判定点 ≤1 个', cond <= 1)]
    print(f'{os.path.basename(os.path.dirname(lockS))}：{len(cond)} 帧；误差 = 8 个判定点 / 8 个按键相对真值的最大偏差（px，全分辨率），p50 / p95')
    print(f'{"":14}' + ''.join(f'{m:>30}' for m in res))
    for name, g in groups:
        line = f'{name}（{g.sum()}帧）'.ljust(14)
        for m in res:
            s, k = np.array(res[m]['scr'])[g], np.array(res[m]['key'])[g]
            line += f'   屏 {np.median(s):4.1f}/{np.percentile(s,95):5.1f} 键 {np.median(k):4.1f}/{np.percentile(k,95):5.1f}'
        print(line)


if __name__ == '__main__':
    main()
