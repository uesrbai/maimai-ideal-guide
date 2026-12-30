"""多核并行：把整段视频按帧切成几段，每段一个进程。

每段自己打开视频、跳到起点（work/sdr.mp4 是我们自己转的恒定帧率 H.264，OpenCV 跳帧逐帧精确，已验证），
处理完把结果按帧号拼回去。逐帧互不依赖的步骤（锁定的测量、渲染）可以直接用。

核数：环境变量 MAIIG_JOBS（maiig run -j N 会设置它），默认用全部核。1 = 不并行（和以前完全一样）。
"""
import os
import cv2
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp


def jobs():
    try:
        j = int(os.environ.get('MAIIG_JOBS', '0'))
    except ValueError:
        j = 0
    return j if j > 0 else (os.cpu_count() or 1)


def chunks(n, k, min_len=150):
    """[0, n) 切成至多 k 段，每段至少 min_len 帧。"""
    k = max(1, min(k, n // max(min_len, 1) or 1))
    b = [round(i * n / k) for i in range(k + 1)]
    return [(b[i], b[i + 1]) for i in range(k) if b[i + 1] > b[i]]


def read_range(video, start, end):
    """依次产出 (帧号, 帧)，帧号从 start 到 end-1。"""
    cap = cv2.VideoCapture(video)
    if start:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start)
    for i in range(start, end):
        ok, fr = cap.read()
        if not ok:
            break
        yield i, fr
    cap.release()


_last = {}


def progress(done, total, wid=0, every=1.0, lo=0.0, hi=1.0):
    """给流水线报进度：打印一行 `@progress 进程号 已完成 总数`（流水线汇总后显示百分比和剩余时间，不进日志）。
    同一进程最多每 every 秒报一次，最后一帧一定报。lo / hi：这一轮在整个步骤里占的进度区间（一步有几轮时用）。"""
    import time
    t = time.time()
    if done < total and t - _last.get(wid, 0) < every:
        return
    _last[wid] = t
    print(f'@progress {wid} {done} {total} {lo:.2f} {hi:.2f}', flush=True)


def _init_worker():
    cv2.setNumThreads(1)            # 进程之间已经并行，每个进程里 OpenCV 再开线程只会互相抢


def map_ranges(fn, n, args=(), k=None, min_len=150):
    """对每一段调用 fn(start, end, *args)，返回 [(start, end, 结果)]（按 start 排序）。
    fn 必须是模块顶层函数（Windows / macOS 用 spawn，要能 pickle）。只有一段时直接在本进程里跑。"""
    k = k or jobs()
    rs = chunks(n, k, min_len)
    if len(rs) == 1:
        return [(rs[0][0], rs[0][1], fn(rs[0][0], rs[0][1], *args))]
    ctx = mp.get_context('spawn')   # 不用 fork：OpenCV 的线程池在 fork 后会死锁（实测卡住）
    with ProcessPoolExecutor(max_workers=len(rs), mp_context=ctx, initializer=_init_worker) as ex:
        futs = [(s, e, ex.submit(fn, s, e, *args)) for s, e in rs]
        return [(s, e, f.result()) for s, e, f in futs]
