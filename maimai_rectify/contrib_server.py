"""数据包接收服务（部署在维护者自己的服务器 / 域名上）：用户在 maiig 里点一下就把贡献包 / 分析包直接传上来，不用 GitHub。

  maiig contrib-server --dir /srv/maiig_inbox [--host 0.0.0.0] [--port 8780] [--key 上传口令] [--admin-token 管理口令]

只用 Python 标准库。前面建议套 nginx / Caddy / frp 提供 HTTPS 和域名（服务本身只说 HTTP）。

接口：
  POST /api/upload?kind=contrib|analysis&name=原文件名   请求体就是 zip（maiig contribute / maiig pack 生成的）
       头：X-Maiig-Key（服务设了 --key 时必须一致）、X-Maiig-Version
       回：{"id": ..., "status": "received"}；贡献包会在后台自动审查（tools/contrib_review.py，仓库里有时）
  GET  /api/status/<id>            这个包的审查结果
  GET  /admin?token=管理口令        收到的包列表（审查结论、大小、时间），可下载
  GET  /health

防滥用：单个包大小上限、每个 IP 每天上传次数上限、总磁盘配额；只收 zip，文件名一律由服务端生成。
收到的包不会自动进训练集：贡献包审查通过后放进 accepted/，维护者再合并（maiig model fetch-data 的本地版：见 docs/contrib_server.md）。
"""
import argparse, collections, hashlib, html, io, json, os, re, sys, threading, time, urllib.parse, uuid, zipfile
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

MAX_BYTES = 60 * 1024 * 1024          # 单个包
PER_IP_DAY = 20                        # 每个 IP 每天
QUOTA_BYTES = 20 * 1024 ** 3           # 收件箱总大小
KINDS = ('contrib', 'analysis')


class Inbox:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        for d in ('incoming', 'accepted', 'needs-review', 'rejected', 'analysis', 'meta'):
            os.makedirs(os.path.join(self.root, d), exist_ok=True)
        self.lock = threading.Lock()
        self.hits = collections.defaultdict(list)

    def used(self):
        tot = 0
        for dp, _, fs in os.walk(self.root):
            tot += sum(os.path.getsize(os.path.join(dp, f)) for f in fs)
        return tot

    def allow(self, ip):
        now = time.time()
        with self.lock:
            self.hits[ip] = [t for t in self.hits[ip] if now - t < 86400]
            if len(self.hits[ip]) >= PER_IP_DAY:
                return False
            self.hits[ip].append(now)
            return True

    def meta_path(self, pid):
        return os.path.join(self.root, 'meta', pid + '.json')

    def save_meta(self, m):
        tmp = self.meta_path(m['id']) + '.tmp'
        json.dump(m, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        os.replace(tmp, self.meta_path(m['id']))

    def get_meta(self, pid):
        if not re.fullmatch(r'[0-9a-f]{8,40}', pid or ''):
            return None
        try:
            return json.load(open(self.meta_path(pid), encoding='utf-8'))
        except Exception:
            return None

    def all_meta(self):
        out = []
        for f in sorted(os.listdir(os.path.join(self.root, 'meta')), reverse=True):
            if f.endswith('.json'):
                try:
                    out.append(json.load(open(os.path.join(self.root, 'meta', f), encoding='utf-8')))
                except Exception:
                    pass
        return sorted(out, key=lambda m: m.get('time', 0), reverse=True)


def _review(inbox, m):
    """贡献包：调用仓库里的 tools/contrib_review.py 自动审查，按结论把包挪到 accepted / needs-review / rejected。"""
    src = os.path.join(inbox.root, 'incoming', m['file'])
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        sys.path.insert(0, os.path.join(os.path.dirname(here), 'tools'))
        import contrib_review
        rep = contrib_review.review(src, None, None)
        verdict = rep.get('verdict', 'needs-review')
        m['review'] = {k: rep.get(k) for k in ('verdict', 'reasons', 'samples', 'passed', 'faces') if k in rep}
    except Exception as e:                       # 没有审查脚本（只装了 maiig 包）或出错：转人工
        verdict = 'needs-review'
        m['review'] = dict(verdict=verdict, reasons=[f'自动审查没跑成：{e}'])
    dst_dir = {'accept': 'accepted', 'reject': 'rejected'}.get(verdict, 'needs-review')
    os.replace(src, os.path.join(inbox.root, dst_dir, m['file']))
    m['status'], m['dir'] = dst_dir, dst_dir
    inbox.save_meta(m)


def make_handler(inbox, key, admin_token):
    class H(BaseHTTPRequestHandler):
        server_version = 'maiig-contrib/1'

        def log_message(self, fmt, *a):
            sys.stderr.write('%s %s\n' % (self.client_address[0], fmt % a))

        def _ip(self):
            return (self.headers.get('X-Forwarded-For') or self.client_address[0]).split(',')[0].strip()

        def _send(self, code, obj, ctype='application/json; charset=utf-8'):
            body = obj if isinstance(obj, bytes) else (obj.encode() if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False).encode())
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path == '/health':
                return self._send(200, dict(ok=True))
            m = re.match(r'^/api/status/([0-9a-f]+)$', u.path)
            if m:
                meta = inbox.get_meta(m.group(1))
                if not meta:
                    return self._send(404, dict(error='没有这个包'))
                return self._send(200, {k: meta.get(k) for k in ('id', 'kind', 'status', 'review', 'time', 'size')})
            if u.path in ('/admin', '/admin/file'):
                if not admin_token or q.get('token', [''])[0] != admin_token:
                    return self._send(403, dict(error='需要管理口令'))
                if u.path == '/admin/file':
                    meta = inbox.get_meta(q.get('id', [''])[0])
                    if not meta:
                        return self._send(404, dict(error='没有这个包'))
                    p = os.path.join(inbox.root, meta['dir'], meta['file'])
                    return self._send(200, open(p, 'rb').read(), 'application/zip')
                rows = ''.join(
                    f"<tr><td>{time.strftime('%Y-%m-%d %H:%M', time.localtime(m_['time']))}</td><td>{html.escape(m_['kind'])}</td>"
                    f"<td>{html.escape(m_.get('status', ''))}</td><td>{m_['size'] / 1e6:.1f} MB</td><td>{html.escape(m_.get('name', ''))}</td>"
                    f"<td>{html.escape(m_.get('version', ''))}</td><td>{html.escape('; '.join((m_.get('review') or {}).get('reasons') or []))}</td>"
                    f"<td><a href='/admin/file?id={m_['id']}&token={urllib.parse.quote(admin_token)}'>下载</a></td></tr>"
                    for m_ in inbox.all_meta())
                page = (f"<!doctype html><meta charset=utf-8><title>maiig 收件箱</title><style>body{{font:14px sans-serif;margin:24px}}"
                        f"td,th{{border-bottom:1px solid #ddd;padding:4px 8px;text-align:left}}</style><h1>maiig 收件箱</h1>"
                        f"<p>已用 {inbox.used() / 1e9:.2f} GB / {QUOTA_BYTES / 1e9:.0f} GB</p><table><tr><th>时间</th><th>类型</th><th>状态</th>"
                        f"<th>大小</th><th>文件名</th><th>版本</th><th>审查</th><th></th></tr>{rows}</table>")
                return self._send(200, page, 'text/html; charset=utf-8')
            return self._send(404, dict(error='not found'))

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            if u.path != '/api/upload':
                return self._send(404, dict(error='not found'))
            q = urllib.parse.parse_qs(u.query)
            if key and self.headers.get('X-Maiig-Key', '') != key:
                return self._send(403, dict(error='上传口令不对'))
            kind = q.get('kind', ['contrib'])[0]
            if kind not in KINDS:
                return self._send(400, dict(error='kind 只能是 contrib / analysis'))
            n = int(self.headers.get('Content-Length') or 0)
            if n <= 0:
                return self._send(411, dict(error='需要 Content-Length'))
            if n > MAX_BYTES:
                return self._send(413, dict(error=f'包太大（上限 {MAX_BYTES // 1024 // 1024} MB）'))
            if not inbox.allow(self._ip()):
                return self._send(429, dict(error='今天上传次数太多了，明天再试'))
            if inbox.used() + n > QUOTA_BYTES:
                return self._send(507, dict(error='收件箱满了，请联系维护者'))
            data, left = io.BytesIO(), n
            while left > 0:
                b = self.rfile.read(min(1 << 20, left))
                if not b:
                    break
                data.write(b); left -= len(b)
            if left:
                return self._send(400, dict(error='上传中断了'))
            raw = data.getvalue()
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    names = z.namelist()
                    if not names or any(x.startswith('/') or '..' in x.split('/') for x in names):
                        raise ValueError('包里的路径不安全')
            except Exception as e:
                return self._send(400, dict(error=f'不是有效的 zip：{e}'))
            sha = hashlib.sha1(raw).hexdigest()
            for m_ in inbox.all_meta():
                if m_.get('sha1') == sha:
                    return self._send(200, dict(id=m_['id'], status=m_.get('status'), duplicate=True))
            pid = uuid.uuid4().hex[:16]
            fname = f'{time.strftime("%Y%m%d-%H%M%S")}_{kind}_{pid}.zip'
            sub = 'incoming' if kind == 'contrib' else 'analysis'
            with open(os.path.join(inbox.root, sub, fname), 'wb') as f:
                f.write(raw)
            m = dict(id=pid, kind=kind, file=fname, dir=sub, size=n, sha1=sha, time=time.time(),
                     name=os.path.basename(q.get('name', [''])[0])[:120], version=self.headers.get('X-Maiig-Version', '')[:40],
                     status='received' if kind == 'contrib' else 'analysis')
            inbox.save_meta(m)
            if kind == 'contrib':
                threading.Thread(target=_review, args=(inbox, m), daemon=True).start()
            return self._send(200, dict(id=pid, status=m['status']))
    return H


def main(argv=None):
    ap = argparse.ArgumentParser(description='maiig 数据包接收服务')
    ap.add_argument('--dir', required=True, help='收件箱目录')
    ap.add_argument('--host', default='127.0.0.1', help='默认只听本机（前面用 nginx / frp 转发）；直接对外用 0.0.0.0')
    ap.add_argument('--port', type=int, default=8780)
    ap.add_argument('--key', default=os.environ.get('MAIIG_CONTRIB_KEY', ''), help='上传口令（客户端在 X-Maiig-Key 里带上）；空 = 不要口令')
    ap.add_argument('--admin-token', default=os.environ.get('MAIIG_ADMIN_TOKEN', ''), help='/admin 页面的管理口令')
    a = ap.parse_args(argv)
    inbox = Inbox(a.dir)
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(inbox, a.key, a.admin_token))
    srv.daemon_threads = True
    print(f'maiig 数据包接收服务：http://{a.host}:{a.port}/  收件箱 {inbox.root}'
          f'{"（要上传口令）" if a.key else "（没设上传口令）"}{"" if a.admin_token else "；没设 --admin-token，/admin 页面关闭"}', flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
