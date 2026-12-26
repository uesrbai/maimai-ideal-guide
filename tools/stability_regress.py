"""稳定性回归：按 tests/stability_cases.json 逐个用例跑独立指标（shake_metric.py），
和 tests/stability_baseline.json 比较，并检查验收上限。

  合成用例（不需要原片）：tools/make_shaky_video.py 生成已知抖动 + 已知锁定的视频，
    跑 stabilize.py 出 compare.mp4，再测左/右半边。改了 stabilize.py 也能被抓到。
  原片用例：成品视频存在才测（data/<素材>/out_stab/compare.mp4、out_cab/rectified.mp4），否则跳过。

判定：p95 超过验收上限 -> 不通过；比基线变差超过 max(10%, 0.15 px) -> 退步（也算不通过）。
usage:
  python tools/stability_regress.py DATASET_DIR            # 跑并比较
  python tools/stability_regress.py DATASET_DIR --update   # 把这次结果写成新基线（确认变好后再用）
DATASET_DIR 是 YOLO 训练集目录（合成用例要用）；没有就只跑原片用例。
"""
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
sys.path.insert(0, os.path.join(ROOT, 'maimai_rectify'))
import shake_metric as sm

CASES = os.path.join(ROOT, 'tests', 'stability_cases.json')
BASE = os.path.join(ROOT, 'tests', 'stability_baseline.json')
WORK = os.environ.get('MAIMAI_TEST_WORK', '/tmp/maimai_stability')


def synth(dataset, spec):
    """生成（有缓存）合成视频并跑 stabilize.py，返回 compare.mp4 路径。"""
    tag = f'j{spec["jitter"]}_n{spec["lock_noise"]}_s{spec["seed"]}'
    d = os.path.join(WORK, tag)
    cmp_ = os.path.join(d, 'stab', 'compare.mp4')
    os.makedirs(d, exist_ok=True)
    v, lk = os.path.join(d, 'shaky.mp4'), os.path.join(d, 'lock.npz')
    if not os.path.exists(v):
        subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'make_shaky_video.py'), dataset, v,
                        os.path.join(d, 'gt.csv'), '--jitter', str(spec['jitter']), '--frames', '300',
                        '--seed', str(spec['seed']), '--lock', lk, '--lock-noise', str(spec['lock_noise'])],
                       check=True, stdout=subprocess.DEVNULL)
    # stabilize.py 每次都重跑：它是被测对象
    subprocess.run([sys.executable, '-W', 'ignore', os.path.join(ROOT, 'maimai_rectify', 'stabilize.py'), v, lk,
                    os.path.join(d, 'stab')], check=True, stdout=subprocess.DEVNULL)
    return cmp_


def main():
    dataset = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith('--') else None
    update = '--update' in sys.argv
    cases = json.load(open(CASES, encoding='utf-8'))['cases']
    base = json.load(open(BASE, encoding='utf-8')) if os.path.exists(BASE) else {}
    results, bad = {}, 0
    for c in cases:
        name = c['name']
        if 'synthetic' in c:
            if not dataset:
                print(f'[跳过] {name}：没给训练集目录'); continue
            video = synth(dataset, c['synthetic'])
        else:
            video = os.path.join(ROOT, c['video'])
            if not os.path.exists(video):
                print(f'[跳过] {name}：没有 {c["video"]}'); continue
        args = [video] + (['--half', c['half']] if c.get('half') else []) + c.get('args', []) + ['--quiet']
        t0 = time.time()
        a = sm.parse_args(args)
        excl = [tuple(float(v) for v in e.split(',')) for e in a.exclude]
        s, _ = sm.measure(a.video, a.half, a.sigma, excl, a.stationary)
        results[name] = s
        verdict = []
        p95 = s['jitter']['p95'] if s and s['jitter'] else None
        if p95 is None:
            verdict.append('测不出'); bad += 1
        else:
            if c.get('max_p95') is not None and p95 > c['max_p95']:
                verdict.append(f'超过上限 {c["max_p95"]}'); bad += 1
            b = base.get(name)
            if b and b.get('jitter'):
                old = b['jitter']['p95']
                if p95 > old + max(0.1 * old, 0.15):
                    verdict.append(f'比基线差（{old:.2f} -> {p95:.2f}）'); bad += 1
                elif p95 < old - max(0.1 * old, 0.15):
                    verdict.append(f'比基线好（{old:.2f} -> {p95:.2f}）')
        print(f'[{"通过" if not any(v.startswith(("超过", "比基线差", "测不出")) for v in verdict) else "不通过"}] '
              f'{name}: {sm.fmt(s)}  {"；".join(verdict)}  ({time.time()-t0:.0f}s)', flush=True)
    if update:
        base.update(results)
        json.dump(base, open(BASE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print('基线已更新：', BASE)
    print('全部通过' if bad == 0 else f'{bad} 项不通过')
    sys.exit(1 if bad and not update else 0)


if __name__ == '__main__':
    main()
