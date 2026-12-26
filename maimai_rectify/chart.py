"""Read a simai chart (maidata.txt) and turn it into timed note events.

Each event: time in the music (s, &first included), lane 1..8 (the 8 buttons /
ring stars; None for touch notes), kind (tap, break, ex, hold, slide, touch,
touch_hold), raw text. Lane k sits at 22.5 + 45 (k-1) degrees clockwise from
the top, i.e. ring dot k-1 in the rest of this project.

With the music offset from audio_sync.py, video_time = offset_s + time: the
moment a note's head reaches judgement-ring dot (lane-1).

usage:
  python chart.py events maidata.txt [difficulty 1-7, default 5=Master] [sync.json] > events.csv
  python chart.py overlay rectified_screen_view.mp4 maidata.txt sync.json out.mp4 [difficulty]
      draws a ring flash on the lane dot at every predicted hit, to check the sync by eye
  python chart.py selftest
"""
import re, sys, json
import numpy as np

LANE_RE = re.compile(r'^([1-8])')


def parse_simai(text):
    """Return a list of (time_s, note_text) for every note group in one chart string."""
    t, bpm, div = 0.0, 120.0, 4.0
    abs_step = None
    out = []
    i, n = 0, len(text)
    buf = ''
    while i < n:
        ch = text[i]
        if ch == '(':
            j = text.index(')', i); bpm = float(text[i + 1:j]); i = j + 1; continue
        if ch == '{':
            j = text.index('}', i); v = text[i + 1:j]
            if v.startswith('#'):
                abs_step = float(v[1:])
            else:
                div, abs_step = float(v), None
            i = j + 1; continue
        if ch == '|' and text[i:i + 2] == '||':                 # comment to end of line
            j = text.find('\n', i); i = n if j < 0 else j; continue
        if ch in '\r\n\t ':
            i += 1; continue
        if ch == ',':
            if buf.strip():
                out.append((t, buf.strip()))
            buf = ''
            t += abs_step if abs_step is not None else 240.0 / bpm / div
            i += 1; continue
        if ch == 'E' and (i + 1 >= n or not text[i + 1].isdigit()):
            break
        if ch == '[':                                           # durations may contain ',' or '#'
            j = text.index(']', i); buf += text[i:j + 1]; i = j + 1; continue
        buf += ch; i += 1
    return out


def split_notes(group):
    """'1/5h[4:1]' -> ['1', '5h[4:1]'];  '12' -> ['1', '2'] (each);  '1`2' -> pseudo-each."""
    parts = re.split(r'[/`]', group)
    res = []
    for p in parts:
        if re.fullmatch(r'[1-8]{2,}', p):
            res.extend(list(p))
        elif p:
            res.append(p)
    return res


def classify(note):
    if re.match(r'^[ABDE][1-8]', note) or note.startswith('C'):
        return None, 'touch_hold' if 'h' in note else 'touch'
    m = LANE_RE.match(note)
    if not m:
        return None, 'unknown'
    lane = int(m.group(1))
    body = note[1:]
    if re.search(r'[-^v<>pqszwV]', body.split('[')[0]):
        return lane, 'slide'
    if 'h' in body:
        return lane, 'hold'
    if 'b' in body:
        return lane, 'break'
    if 'x' in body:
        return lane, 'ex'
    return lane, 'tap'


def read_maidata(path, difficulty=5):
    raw = open(path, encoding='utf-8-sig').read()
    fields = {}
    for m in re.finditer(r'&([A-Za-z_0-9]+)=(.*?)(?=\n&|\Z)', raw, re.S):
        fields[m.group(1)] = m.group(2).strip()
    first = float(fields.get('first', fields.get(f'first_{difficulty}', '0')) or 0)
    chart = fields.get(f'inote_{difficulty}')
    if chart is None:
        raise SystemExit(f'no &inote_{difficulty} in {path}; available: '
                         f'{sorted(k for k in fields if k.startswith("inote_"))}')
    events = []
    for t, group in parse_simai(chart):
        for note in split_notes(group):
            lane, kind = classify(note)
            events.append({'time': round(first + t, 4), 'lane': lane, 'kind': kind, 'text': note})
    return {'title': fields.get('title', ''), 'first': first, 'events': events}


def cmd_events(a):
    path = a[0]
    diff = int(a[1]) if len(a) > 1 else 5
    off = json.load(open(a[2]))['offset_s'] if len(a) > 2 else 0.0
    c = read_maidata(path, diff)
    print('video_time,music_time,lane,kind,text')
    for e in c['events']:
        print(f'{e["time"] + off:.4f},{e["time"]:.4f},{e["lane"] or ""},{e["kind"]},{e["text"]}')


def cmd_overlay(a):
    import cv2, subprocess
    video, md, sj, out = a[:4]
    diff = int(a[4]) if len(a) > 4 else 5
    off = json.load(open(sj))['offset_s']
    ev = [e for e in read_maidata(md, diff)['events'] if e['lane']]
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS); W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    R = W / 2.4 if abs(W - H) < 4 else W / 2.28 * 1.0          # screen / screen_only views
    ang = np.deg2rad(22.5 + 45 * np.arange(8))
    dots = np.stack([W / 2 + R * np.sin(ang), H / 2 - R * np.cos(ang)], 1)
    times = np.array([e['time'] + off for e in ev]); lanes = np.array([e['lane'] for e in ev])
    enc = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}',
                            '-r', f'{fps}', '-i', '-', '-i', video, '-map', '0:v', '-map', '1:a?', '-c:v', 'libx264',
                            '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p', '-c:a', 'copy', out],
                           stdin=subprocess.PIPE)
    i = 0
    while True:
        ok, f = cap.read()
        if not ok:
            break
        t = i / fps
        near = np.abs(times - t) < 0.5 / fps * 2
        for ln in set(lanes[near]):
            x, y = dots[ln - 1]
            cv2.circle(f, (int(x), int(y)), int(R * 0.12), (0, 255, 255), 3)
        enc.stdin.write(f.tobytes()); i += 1
    enc.stdin.close(); enc.wait()
    print('wrote', out)


def cmd_selftest(a):
    sample = """&title=test
&first=1.5
&inote_5=(120){4}1,2/7,,3h[4:1],
{8}4-8[8:1],5b,,6x,(240){4}78,1`2,C,
{#0.25}E1,8,
E
"""
    open('/tmp/maidata_test.txt', 'w').write(sample)
    c = read_maidata('/tmp/maidata_test.txt', 5)
    for e in c['events']:
        print(e)
    exp = [1.5, 2.0, 2.0, 3.0, 3.5, 3.75, 4.25, 4.5, 4.5, 4.75, 4.75, 5.0, 5.25, 5.5]
    got = [e['time'] for e in c['events']]
    print('times ok' if np.allclose(got, exp) else f'MISMATCH {got} vs {exp}')


if __name__ == '__main__':
    {'events': cmd_events, 'overlay': cmd_overlay, 'selftest': cmd_selftest}[sys.argv[1]](sys.argv[2:])
