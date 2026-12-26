"""Export a finished clip for editing software.

Writes a folder with:
  media/rectified.mp4, media/compare.mp4   rendered result and side-by-side
  markers.srt                              segments (song select / play / results) for 剪映 and others
  timeline.fcpxml                          Final Cut Pro / DaVinci Resolve (FCPXML 1.9)
  timeline_premiere.xml                    Premiere Pro / DaVinci Resolve (FCP7 XML, xmeml v4)
  after_effects_rebuild.jsx                After Effects: rebuilds the render from the original
                                           footage with Corner Pin keyframes on every frame
                                           (screen layer + button layer, feathered seam)
  segments.json, README.txt

usage: python export_editors.py clip_dir original_name out_dir view screen_lock.npz [button_lock.npz]
  clip_dir      folder with sdr.mp4, track2.npz and the render folder
  original_name the user's own file name of the original video (e.g. IMG_4861.mov)
  view          the render3.py view used for the render in clip_dir/out_<...>
"""
import os, sys, json, shutil, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from urllib.parse import quote
import render3 as r3

GAME_GAP = 90


def probe(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                          'stream=width,height,nb_frames', '-of', 'csv=p=0', path],
                         capture_output=True, text=True).stdout.strip().split(',')
    return int(out[0]), int(out[1]), int(out[2])


def segments(lock, fps):
    """Gameplay = within 3 s of a frame showing >= 3 ring dots; the rest is menus/results."""
    sc = lock['score_before']
    seen = (sc > 0.65).sum(1) >= 3
    game = np.convolve(seen.astype(float), np.ones(2 * GAME_GAP + 1), 'same') > 0
    segs, s = [], 0
    for i in range(1, len(game) + 1):
        if i == len(game) or game[i] != game[s]:
            segs.append((s, i - 1, bool(game[s])))
            s = i
    out = []
    n_game = 0
    for k, (a, b, g) in enumerate(segs):
        if g:
            n_game += 1
            label = f'打歌 {n_game}'
        else:
            label = '选歌/准备' if k + 1 < len(segs) else '结算'
            if k == 0 and len(segs) == 1:
                label = '非打歌'
        out.append({'start_frame': int(a), 'end_frame': int(b), 'start_s': a / fps, 'end_s': (b + 1) / fps,
                    'label': label, 'gameplay': g})
    return out


def srt_time(t):
    h, m = int(t // 3600), int(t % 3600 // 60)
    s = t % 60
    return f'{h:02d}:{m:02d}:{int(s):02d},{int(round((s - int(s)) * 1000)):03d}'


def rate_str(frames):
    return f'{frames * 1001}/30000s'


def write_fcpxml(path, name, n, vw, vh, cw, ch, ow, oh, orig_name, segs, rect_name, comp_name):
    def asset(aid, fid, nm, src, w, h):
        return (f'    <asset id="{aid}" name="{nm}" start="0s" duration="{rate_str(n)}" hasVideo="1" hasAudio="1" '
                f'format="{fid}" audioSources="1" audioChannels="2" audioRate="48000">\n'
                f'      <media-rep kind="original-media" src="file:///REPLACE_WITH_FOLDER/{quote(src)}"/>\n    </asset>\n')
    marks = ''.join(f'        <marker start="{rate_str(s["start_frame"])}" duration="{rate_str(1)}" value="{s["label"]}"/>\n'
                    for s in segs)
    x = f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.9">
  <resources>
    <format id="f1" frameDuration="1001/30000s" width="{vw}" height="{vh}" colorSpace="1-1-1 (Rec. 709)"/>
    <format id="f2" frameDuration="1001/30000s" width="{cw}" height="{ch}" colorSpace="1-1-1 (Rec. 709)"/>
    <format id="f3" frameDuration="1001/30000s" width="{ow}" height="{oh}"/>
{asset("a1", "f1", "成品", rect_name, vw, vh)}{asset("a2", "f2", "对比", comp_name, cw, ch)}{asset("a3", "f3", "原片", orig_name, ow, oh)}  </resources>
  <library>
    <event name="maimai {name}">
      <project name="{name} 舞萌正视角">
        <sequence format="f1" duration="{rate_str(n)}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
            <asset-clip ref="a1" name="成品" offset="0s" start="0s" duration="{rate_str(n)}" format="f1">
              <asset-clip ref="a2" lane="1" name="对比" offset="0s" start="0s" duration="{rate_str(n)}" enabled="0" audioRole="dialogue"/>
              <asset-clip ref="a3" lane="2" name="原片" offset="0s" start="0s" duration="{rate_str(n)}" enabled="0"/>
{marks}            </asset-clip>
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
'''
    open(path, 'w', encoding='utf-8').write(x)


def write_xmeml(path, name, n, vw, vh, cw, ch, orig_name, ow, oh, segs, rect_name, comp_name):
    rate = '<rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>'

    def fileref(fid, nm, src, w, h, full=True):
        if not full:
            return f'<file id="{fid}"/>'
        return (f'<file id="{fid}"><name>{nm}</name><pathurl>file://localhost/REPLACE_WITH_FOLDER/{quote(src)}</pathurl>{rate}'
                f'<duration>{n}</duration><media><video><samplecharacteristics><width>{w}</width><height>{h}</height>'
                f'</samplecharacteristics></video><audio><channelcount>2</channelcount></audio></media></file>')

    def clip(cid, nm, f, enabled=True):
        return (f'<clipitem id="{cid}"><name>{nm}</name><enabled>{"TRUE" if enabled else "FALSE"}</enabled>'
                f'<duration>{n}</duration>{rate}<start>0</start><end>{n}</end><in>0</in><out>{n}</out>{f}</clipitem>')
    marks = ''.join(f'<marker><name>{s["label"]}</name><comment/><in>{s["start_frame"]}</in><out>-1</out></marker>'
                    for s in segs)
    x = f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xmeml>
<xmeml version="4"><sequence id="seq1"><name>{name} 舞萌正视角</name><duration>{n}</duration>{rate}
<media><video><format><samplecharacteristics>{rate}<width>{vw}</width><height>{vh}</height><pixelaspectratio>square</pixelaspectratio></samplecharacteristics></format>
<track>{clip("c1", "成品", fileref("file1", rect_name, rect_name, vw, vh))}</track>
<track>{clip("c2", "对比", fileref("file2", comp_name, comp_name, cw, ch), False)}</track>
<track>{clip("c3", "原片", fileref("file3", orig_name, orig_name, ow, oh), False)}</track>
</video><audio><track><clipitem id="c4"><name>成品 音频</name><duration>{n}</duration>{rate}<start>0</start><end>{n}</end><in>0</in><out>{n}</out>
<file id="file1"/><sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack></clipitem></track></audio></media>
{marks}</sequence></xmeml>
'''
    open(path, 'w', encoding='utf-8').write(x)


def corner_tracks(Hs, A, W, H, far, n):
    """Corner Pin points (output px) for the source frame corners; frames where
    a corner falls behind the camera, or that are not locked, hold the last good value."""
    src = np.array([[0, 0, 1], [W, 0, 1], [0, H, 1], [W, H, 1]], float).T   # UL UR LL LR
    pts = np.zeros((n, 4, 2)); ok = np.zeros(n, bool)
    last = None
    for i in range(n):
        if far[i] <= r3.HOLD_MAX:
            q = (A @ Hs[i]) @ src
            if (q[2] > 1e-6).all():
                p = (q[:2] / q[2]).T
                if np.abs(p).max() < 30000:
                    pts[i], ok[i], last = p, True, p
                    continue
        pts[i] = last if last is not None else 0
    first = np.argmax(ok)
    pts[:first] = pts[first]
    return pts, ok


def write_jsx(path, name, orig_name, n, W, H, vw, vh, A, Hs, Hb, far, seam):
    ps, oks = corner_tracks(Hs, A, W, H, far, n)
    layers = [('屏幕层', ps)]
    okb = oks
    if Hb is not None:
        pb, okb = corner_tracks(Hb, A, W, H, far, n)
        layers.append(('按键层', pb))
    data = {'name': name, 'n': n, 'fps': 30000 / 1001, 'vw': vw, 'vh': vh,
            'layers': [{'label': lb, 'pts': np.round(p, 2).reshape(n, 8).tolist()} for lb, p in layers],
            'seam_px': [float(A[0, 2]), float(A[1, 2]), float(A[0, 0] * seam[0]), float(A[0, 0] * seam[1])]}
    js = '''// After Effects: rebuild the maimai front-on render from the original footage.
// File > Scripts > Run Script File..., then pick the original video when asked.
(function () {
var D = %s;
app.beginUndoGroup("maimai rebuild");
var f = File.openDialog("选择原片 / choose the original video (%s)");
if (!f) { return; }
var item = app.project.importFile(new ImportOptions(f));
var comp = app.project.items.addComp(D.name + " 正视角", D.vw, D.vh, 1, D.n / D.fps, D.fps);
var times = [];
for (var i = 0; i < D.n; i++) times.push(i / D.fps);
var names = ["ADBE Corner Pin-0001", "ADBE Corner Pin-0002", "ADBE Corner Pin-0003", "ADBE Corner Pin-0004"];
for (var L = D.layers.length - 1; L >= 0; L--) {
  var lay = comp.layers.add(item);
  lay.name = D.layers[L].label;
  lay.property("ADBE Transform Group").property("ADBE Anchor Point").setValue([0, 0]);
  lay.property("ADBE Transform Group").property("ADBE Position").setValue([0, 0]);
  if (L > 0) { lay.audioEnabled = false; }
  var cp = lay.property("ADBE Effect Parade").addProperty("ADBE Corner Pin");
  for (var c = 0; c < 4; c++) {
    var vals = [];
    for (var i = 0; i < D.n; i++) vals.push([D.layers[L].pts[i][2 * c], D.layers[L].pts[i][2 * c + 1]]);
    var p = cp.property(names[c]);
    p.setValuesAtTimes(times, vals);
  }
  if (L == 0 && D.layers.length > 1) {
    // screen layer: round mask inside the display, feathered across the bezel seam
    var cx = D.seam_px[0], cy = D.seam_px[1], r = (D.seam_px[2] + D.seam_px[3]) / 2, k = 0.5523;
    var m = lay.property("ADBE Mask Parade").addProperty("ADBE Mask Atom");
    var s = new Shape();
    s.vertices = [[cx, cy - r], [cx + r, cy], [cx, cy + r], [cx - r, cy]];
    s.inTangents = [[-k * r, 0], [0, -k * r], [k * r, 0], [0, k * r]];
    s.outTangents = [[k * r, 0], [0, k * r], [-k * r, 0], [0, -k * r]];
    s.closed = true;
    m.property("ADBE Mask Shape").setValue(s);
    m.property("ADBE Mask Feather").setValue([D.seam_px[3] - D.seam_px[2], D.seam_px[3] - D.seam_px[2]]);
  }
}
app.endUndoGroup();
alert("完成：已建合成，" + D.layers.length + " 层，每层 " + D.n + " 个边角定位关键帧。原片是 HDR 时请在项目设置里选好色彩管理。");
})();
''' % (json.dumps(data, ensure_ascii=False), orig_name)
    open(path, 'w', encoding='utf-8').write(js)
    return int(oks.sum()), int(okb.sum())


def main():
    clip_dir, orig_name, out_dir, view, slock = sys.argv[1:6]
    block = sys.argv[6] if len(sys.argv) > 6 else None
    render_dir = {'cabinet': 'out_cab', 'screen_only': 'out_scr'}.get(view, 'out_' + view)
    rd = os.path.join(clip_dir, render_dir)
    name = os.path.splitext(orig_name)[0]
    label = {'cabinet': '机台版', 'screen_only': '纯屏幕版', 'buttons': '按键版'}.get(view, view)
    rect_name, comp_name = f'{name} {label}.mp4', f'{name} {label} 对比.mp4'   # names of the files already delivered
    os.makedirs(out_dir, exist_ok=True)
    if '--copy-media' in sys.argv:
        shutil.copy(os.path.join(rd, 'rectified.mp4'), os.path.join(out_dir, rect_name))
        shutil.copy(os.path.join(rd, 'compare.mp4'), os.path.join(out_dir, comp_name))
    vw, vh, n = probe(os.path.join(rd, 'rectified.mp4'))
    cw, ch, _ = probe(os.path.join(rd, 'compare.mp4'))
    W, H, _ = probe(os.path.join(clip_dir, 'sdr.mp4'))
    Ls = np.load(os.path.join(clip_dir, slock))
    fps = 30000 / 1001
    segs = segments(Ls, fps)
    json.dump(segs, open(os.path.join(out_dir, 'segments.json'), 'w'), ensure_ascii=False, indent=1)
    with open(os.path.join(out_dir, 'markers.srt'), 'w', encoding='utf-8') as f:
        for k, s in enumerate(segs, 1):
            f.write(f'{k}\n{srt_time(s["start_s"])} --> {srt_time(s["end_s"])}\n{s["label"]}\n\n')
    write_fcpxml(os.path.join(out_dir, 'timeline.fcpxml'), name, n, vw, vh, cw, ch, W, H, orig_name, segs,
                 rect_name, comp_name)
    write_xmeml(os.path.join(out_dir, 'timeline_premiere.xml'), name, n, vw, vh, cw, ch, orig_name, W, H, segs,
                rect_name, comp_name)
    A, _, _ = r3.view_matrix(r3.VIEWS[view], vw)
    Hb = np.load(os.path.join(clip_dir, block))['Hcan'] if block else None
    ks, kb = write_jsx(os.path.join(out_dir, 'after_effects_rebuild.jsx'), name, orig_name, n, W, H, vw, vh,
                       A, Ls['Hcan'], Hb, Ls['far'], r3.LAYER_SEAM)
    print(f'segments: {[(s["label"], round(s["start_s"],1), round(s["end_s"],1)) for s in segs]}')
    print(f'AE keyframes: screen layer valid on {ks}/{n} frames' + (f', button layer {kb}/{n}' if block else ''))


if __name__ == '__main__':
    main()
