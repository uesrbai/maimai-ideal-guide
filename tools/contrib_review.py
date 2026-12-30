"""自动审查一个训练数据贡献包（maiig contribute 生成的 zip）。GitHub Actions 的审查工作流调用它，本地也能单独跑。

  python tools/contrib_review.py 包.zip [--index 已有数据索引.json] [--out 通过的样本目录] [--report 报告.json]

检查：
  1. 安全：只解压允许的文件（.jpg / .json / .jsonl / .txt），没有 ../ 路径，解压后总大小、文件数有上限
  2. 格式：summary.json、labels.jsonl 齐全；每行 16 个点、16 个可见标记；图片能读、尺寸合理
  3. 标注几何：判定点（>= 5 个在画面内）拟合单应，残差 < 2% 环半径；按键点换到判定环坐标后应是以原点为中心、
     半径约 1.33 的圆（按键层视差会让它整体偏一点）：圆心偏移 < 0.35、半径 1.1~1.6、离散 < 0.08
  4. 重复：图片内容哈希和已有数据集比
  5. 隐私：OpenCV 自带的人脸检测；有疑似人脸的图会被单独列出，整包转人工复核（不自动合入）

结论：accept（自动合入）/ needs-review（转人工）/ reject（附原因）。只有通过几何检查的样本会被收进 --out。
"""
import argparse, hashlib, io, json, os, shutil, sys, zipfile
import cv2
import numpy as np

ANG = np.deg2rad(22.5 + 45 * np.arange(8))
U = np.stack([np.sin(ANG), -np.cos(ANG)], 1)
ALLOWED = ('.jpg', '.jpeg', '.json', '.jsonl', '.txt')
MAX_FILES, MAX_BYTES = 3000, 300 * 1024 * 1024
MIN_SAMPLES, MIN_PASS = 20, 0.8


def geom_check(pts, vis):
    """返回 (是否通过, 原因)。"""
    P = np.asarray(pts, float)
    v = np.asarray(vis, bool)
    d_ok = v[:8]
    if d_ok.sum() < 5:
        return False, '判定点在画面内少于 5 个'
    G, _ = cv2.findHomography(U[d_ok], P[:8][d_ok], 0)
    if G is None:
        return False, '判定点拟合不出单应'
    proj = cv2.perspectiveTransform(U[d_ok][None], G)[0]
    ring = np.median(np.linalg.norm(P[:8][d_ok] - P[:8][d_ok].mean(0), axis=1)) or 1
    res = np.linalg.norm(proj - P[:8][d_ok], axis=1).max() / ring
    if res > 0.02:
        return False, f'判定点不在一个圆环上（残差 {res:.3f} 环半径）'
    k_ok = v[8:]
    if k_ok.sum() >= 4:
        q = cv2.perspectiveTransform(P[8:][k_ok][None], np.linalg.inv(G))[0]
        A = np.c_[2 * q, np.ones(len(q))]
        cx, cy, c = np.linalg.lstsq(A, (q ** 2).sum(1), rcond=None)[0]
        r = np.sqrt(max(c + cx * cx + cy * cy, 0))
        spread = np.hypot(q[:, 0] - cx, q[:, 1] - cy).std()
        if np.hypot(cx, cy) > 0.35 or not 1.1 < r < 1.6 or spread > 0.08:
            return False, f'按键点和判定环对不上（圆心偏 {np.hypot(cx, cy):.2f}，半径 {r:.2f}，离散 {spread:.3f}）'
    return True, ''


_EYES = None
_YUNET = {}


def yunet_faces(img, model, thr=0.85):
    """OpenCV YuNet 人脸检测（模型文件由工作流下载，环境变量 CONTRIB_FACE_MODEL 指定）。"""
    h, w = img.shape[:2]
    s = min(1.0, 960 / max(h, w))
    im = cv2.resize(img, None, fx=s, fy=s) if s < 1 else img
    key = (im.shape[1], im.shape[0])
    if key not in _YUNET:
        _YUNET[key] = cv2.FaceDetectorYN.create(model, '', key, thr)
    _, f = _YUNET[key].detect(im)
    return 0 if f is None else len(f)


def faces_in(img, cascade):
    """疑似人脸数：人脸检测框的上半部分里还要能找到眼睛（只用人脸检测时手臂皮肤误报很多）。"""
    global _EYES
    if _EYES is None:
        _EYES = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, 'haarcascade_eye.xml'))
    g = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    s = min(1.0, 640 / max(g.shape))
    g = cv2.resize(g, None, fx=s, fy=s)
    n = 0
    for x, y, w, h in cascade.detectMultiScale(g, scaleFactor=1.1, minNeighbors=7, minSize=(28, 28)):
        top = g[y:y + h // 2, x:x + w]
        if len(_EYES.detectMultiScale(top, scaleFactor=1.1, minNeighbors=4, minSize=(max(6, w // 10),) * 2)):
            n += 1
    return n


def review(zpath, index=None, out=None):
    rep = dict(pack=os.path.basename(zpath), verdict='reject', reasons=[], samples=0, passed=0, duplicates=0,
               faces=[], fail_examples=[])
    known = set(index or [])
    try:
        z = zipfile.ZipFile(zpath)
    except Exception as e:
        rep['reasons'].append(f'不是有效的 zip：{e}')
        return rep
    infos = z.infolist()
    if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_BYTES:
        rep['reasons'].append('文件太多或解压后太大')
        return rep
    names = {}
    for i in infos:
        n = i.filename.replace('\\', '/')
        if i.is_dir():
            continue
        if n.startswith('/') or '..' in n.split('/') or not n.lower().endswith(ALLOWED):
            rep['reasons'].append(f'包里有不允许的文件：{n}')
            return rep
        names[n] = i
    if 'labels.jsonl' not in names or 'summary.json' not in names:
        rep['reasons'].append('缺 labels.jsonl 或 summary.json（请用 maiig contribute 生成）')
        return rep
    try:
        summary = json.loads(z.read('summary.json'))
        rows = [json.loads(l) for l in z.read('labels.jsonl').decode().splitlines() if l.strip()]
    except Exception as e:
        rep['reasons'].append(f'标注文件读不了：{e}')
        return rep
    rep['summary'] = summary
    rep['samples'] = len(rows)
    cascade = None
    yunet = os.environ.get('CONTRIB_FACE_MODEL')
    if yunet and os.path.exists(yunet) and hasattr(cv2, 'FaceDetectorYN'):
        rep['face_check'] = 'yunet'
    else:
        yunet = None
        if hasattr(cv2, 'CascadeClassifier'):          # OpenCV 4.x 自带；5.x 移走了（工作流里固定装 4.x）
            cascade = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, 'haarcascade_frontalface_default.xml'))
        rep['face_check'] = 'haar+eyes' if cascade is not None else 'unavailable'
    good = []
    reasons_count = {}
    for r in rows:
        try:
            assert isinstance(r.get('img'), str) and r['img'] in names
            pts, vis = r['pts'], r['vis']
            assert len(pts) == 16 and len(vis) == 16 and all(len(p) == 2 for p in pts)
            data = z.read(r['img'])
            img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
            assert img is not None and 64 <= min(img.shape[:2]) and max(img.shape[:2]) <= 4096
        except Exception:
            reasons_count['格式不对'] = reasons_count.get('格式不对', 0) + 1
            continue
        sha = hashlib.sha1(data).hexdigest()
        if sha in known:
            rep['duplicates'] += 1
            continue
        ok, why = geom_check(pts, vis)
        if not ok:
            reasons_count[why.split('（')[0]] = reasons_count.get(why.split('（')[0], 0) + 1
            if len(rep['fail_examples']) < 5:
                rep['fail_examples'].append(dict(img=r['img'], reason=why))
            continue
        nf = yunet_faces(img, yunet) if yunet else (faces_in(img, cascade) if cascade is not None else 0)
        if nf:
            rep['faces'].append(r['img'])
        known.add(sha)
        good.append((r, data, sha))
    rep['passed'] = len(good)
    rep['fail_reasons'] = reasons_count
    usable = rep['samples'] - rep['duplicates']
    if rep['samples'] < MIN_SAMPLES:
        rep['reasons'].append(f'样本太少（{rep["samples"]} 张，至少 {MIN_SAMPLES}）')
    elif usable <= 0:
        rep['reasons'].append('全部和已有数据重复')
    elif len(good) < MIN_PASS * usable:
        rep['reasons'].append(f'通过几何检查的只有 {len(good)}/{usable}（要求 {MIN_PASS:.0%}）：标注可能有问题')
    elif rep['face_check'] == 'unavailable':
        rep['verdict'] = 'needs-review'
        rep['reasons'].append('这台机器上没有人脸检测器（OpenCV 5），按安全默认转人工复核')
    elif rep['faces']:
        rep['verdict'] = 'needs-review'
        rep['reasons'].append(f'{len(rep["faces"])} 张图里检测到疑似人脸，需要人工确认')
    else:
        rep['verdict'] = 'accept'
    if out and rep['verdict'] in ('accept', 'needs-review'):
        os.makedirs(os.path.join(out, 'images'), exist_ok=True)
        with open(os.path.join(out, 'labels.jsonl'), 'w') as f:
            for r, data, sha in good:
                fn = f'images/{sha[:16]}.jpg'
                open(os.path.join(out, fn), 'wb').write(data)
                f.write(json.dumps(dict(img=fn, src=f'contrib:{summary.get("source", "?")}', pts=r['pts'], vis=r['vis'],
                                        w=float(r.get('w', 1.0)), sha1=sha), ensure_ascii=False) + '\n')
        json.dump(summary, open(os.path.join(out, 'summary.json'), 'w'), ensure_ascii=False, indent=1)
        rep['shas'] = [s for _, _, s in good]
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pack'); ap.add_argument('--index'); ap.add_argument('--out'); ap.add_argument('--report')
    a = ap.parse_args()
    idx = json.load(open(a.index)).get('sha1', []) if a.index and os.path.exists(a.index) else []
    rep = review(a.pack, idx, a.out)
    if a.report:
        json.dump(rep, open(a.report, 'w'), ensure_ascii=False, indent=1)
    show = {k: v for k, v in rep.items() if k not in ('shas',)}
    print(json.dumps(show, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
