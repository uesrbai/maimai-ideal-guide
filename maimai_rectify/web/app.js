// maiig 网页界面：单页，地址栏 # 后面是页面（#/new、#/jobs、#/job/<id>…）。所有请求都用相对地址（套反向代理也能用）。
'use strict';
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const main = $('#main');
let INFO = null, pollTimer = null;
const form = { video: '', modes: ['stab', 'cabinet'], song: true, backend: 'auto' };

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || ('请求失败 ' + r.status));
  return d;
}
function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove('show'), 4000); }
const fmtSize = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + ' GB' : (b / 1e6).toFixed(0) + ' MB';
const fmtTime = (t) => t ? new Date(t * 1000).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';
const STATE = { queued: ['排队中', 'b-wait'], running: ['处理中', 'b-run'], done: ['已完成', 'b-done'], failed: ['失败', 'b-fail'], stopped: ['已停止', 'b-stop'] };
const MODES = [['stab', '防抖版', '保留拍摄角度，只去掉手抖'], ['cabinet', '回正机台版', '转成正对机台的视角'], ['screen', '纯屏幕版', '只留圆形屏幕，适合看谱面'], ['compose', '版式合成版', '画中画、谱面视频、贴图（版式在终端界面里设）']];
const ROUTES = [['auto', '自动（推荐）', '有模型和显卡就用模型，没有就用算法。'], ['cpu', '算法（CPU）', '不需要显卡，最稳；拍得很斜时可能找不到机台。'], ['gpu', '模型（显卡）', '拍得很斜也能找到；NVIDIA / AMD / Mac 都支持（要先装模型）。'], ['yolo', 'YOLO 模型', '另一种模型（可选，要装 ultralytics 和 YOLO 模型）。']];

// ---------------------------------------------------------------- 路由
function route() {
  clearInterval(pollTimer);
  const h = location.hash.replace(/^#\/?/, '') || 'new';
  const [page, arg] = h.split('/');
  document.querySelectorAll('.side a').forEach((a) => a.classList.toggle('on', a.dataset.nav === (page === 'job' ? 'jobs' : page)));
  ({ new: viewNew, jobs: viewJobs, job: () => viewJob(decodeURIComponent(arg || '')), marker: viewMarker, layout: viewLayout, env: viewEnv, help: viewHelp }[page] || viewNew)();
  main.focus({ preventScroll: true });
}
window.addEventListener('hashchange', route);

// ---------------------------------------------------------------- 一键出片
function viewNew() {
  main.innerHTML = `<div class="wrap">
  <div class="head"><h1>一键出片 <em>maiig</em></h1><a class="btn" href="#/jobs">我的视频</a></div>
  <div class="row">
    <div class="grow panel">
      <div class="panel-b" style="display:flex;flex-direction:column;gap:18px">
        <section><h2>视频</h2>
          <div class="field" style="margin-top:8px"><input type="text" id="video" placeholder="视频文件的完整路径（.mov / .mp4 / .qt）" value="${esc(form.video)}" aria-label="视频路径">
          <button class="btn" id="browse">在这台电脑上选</button></div>
          <div class="drop" id="drop" style="margin-top:10px">在手机或别的电脑上用？把视频拖到这里，或 <label style="color:var(--blue);cursor:pointer;text-decoration:underline">选择文件上传<input type="file" id="file" accept="video/*,.mov,.qt" hidden></label><div class="sub" id="upmsg"></div></div>
        </section>
        <section><h2>要出哪些成品</h2><div class="sub">每种成品都附一个“左原片、右成品”的对比视频。</div>
          <div class="cards" id="modes" style="margin-top:8px"></div>
          <label style="display:flex;align-items:center;gap:8px;margin-top:10px;min-height:36px;cursor:pointer"><input type="checkbox" id="song" ${form.song ? 'checked' : ''} style="width:16px;height:16px;accent-color:#f59f00">回正机台版把上方的歌曲屏一起框进来</label>
        </section>
        <section><h2>识别方式</h2><div class="sub">成品一样，区别在速度，以及拍得很斜时稳不稳。</div>
          <div class="seg" id="routes" style="margin-top:8px"></div><div class="sub" id="routeDesc" style="margin-top:8px"></div>
        </section>
      </div>
    </div>
    <div class="side-col panel">
      <div class="panel-b" style="border-bottom:1px solid var(--line)"><div class="sub">预计耗时</div><div class="big" id="eta">—</div><div class="sub" id="etaNote">填好视频后自动估算</div></div>
      <div class="panel-b"><div id="etaRows"></div>
        <button class="btn btn-p btn-big" id="start" style="margin-top:14px">开始处理</button>
        <div class="sub" style="margin-top:8px">处理中可以随时看进度、去标点；关掉网页也会继续，停了再开始会接着做。</div></div>
    </div>
  </div></div>`;
  const drawModes = () => { $('#modes').innerHTML = MODES.map(([k, n, d]) => `<button class="card ${form.modes.includes(k) ? 'on' : ''}" data-k="${k}" aria-pressed="${form.modes.includes(k)}"><b><span class="box">${form.modes.includes(k) ? '✓' : ''}</span>${n}</b><span class="sub">${d}</span></button>`).join(''); };
  const drawRoutes = () => { $('#routes').innerHTML = ROUTES.map(([k, n]) => `<button class="${form.backend === k ? 'on' : ''}" data-k="${k}" aria-pressed="${form.backend === k}">${n}</button>`).join(''); $('#routeDesc').textContent = ROUTES.find((r) => r[0] === form.backend)[2]; };
  drawModes(); drawRoutes();
  $('#modes').onclick = (e) => { const b = e.target.closest('[data-k]'); if (!b) return; const k = b.dataset.k; form.modes = form.modes.includes(k) ? form.modes.filter((x) => x !== k) : [...form.modes, k]; drawModes(); plan(); };
  $('#routes').onclick = (e) => { const b = e.target.closest('[data-k]'); if (!b) return; form.backend = b.dataset.k; drawRoutes(); plan(); };
  $('#song').onchange = (e) => { form.song = e.target.checked; plan(); };
  $('#video').oninput = (e) => { form.video = e.target.value.trim().replace(/^"|"$/g, ''); clearTimeout(plan.t); plan.t = setTimeout(plan, 500); };
  $('#browse').onclick = () => openPicker((p) => { form.video = p; $('#video').value = p; plan(); });
  const drop = $('#drop');
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove('over'); if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); };
  $('#file').onchange = (e) => e.target.files[0] && upload(e.target.files[0]);
  $('#start').onclick = start;
  if (form.video) plan();
}

async function plan() {
  if (!$('#eta')) return;
  if (!form.video) { $('#eta').textContent = '—'; $('#etaRows').innerHTML = ''; return; }
  try {
    const d = await api('api/plan', { video: form.video, modes: form.modes, backend: form.backend, song: form.song });
    const allDone = d.steps.every((s) => s.est === null || s.est === undefined);
    $('#eta').textContent = allDone ? '已经处理过了' : '约 ' + d.total_text;
    $('#start').textContent = allDone ? '再处理一次' : '开始处理';
    $('#etaNote').textContent = d.note;
    $('#etaRows').innerHTML = d.steps.filter((s) => s.est !== undefined).map((s) => `<div class="kv"><span title="${esc(s.desc)}">${esc(s.title)}</span><span>${s.est === null ? '已完成' : '约 ' + fmtDur(s.est)}</span></div>`).join('');
  } catch (e) { $('#eta').textContent = '—'; $('#etaNote').textContent = e.message; $('#etaRows').innerHTML = ''; }
}
const fmtDur = (s) => { s = Math.round(s); if (s < 60) return s + ' 秒'; if (s < 3600) return Math.floor(s / 60) + ' 分' + (s % 60 ? ' ' + (s % 60) + ' 秒' : ''); return Math.floor(s / 3600) + ' 小时 ' + Math.round((s % 3600) / 60) + ' 分'; };

function upload(f) {
  const msg = $('#upmsg');
  const x = new XMLHttpRequest();
  x.open('POST', 'api/upload?name=' + encodeURIComponent(f.name));
  x.upload.onprogress = (e) => { if (e.lengthComputable) msg.textContent = `上传中 ${Math.round(100 * e.loaded / e.total)}%（${fmtSize(e.loaded)} / ${fmtSize(e.total)}）`; };
  x.onload = () => { try { const d = JSON.parse(x.responseText); if (x.status !== 200) throw new Error(d.error); form.video = d.path; $('#video').value = d.path; msg.textContent = '上传完成'; plan(); } catch (e) { msg.textContent = '上传失败：' + e.message; } };
  x.onerror = () => { msg.textContent = '上传失败（网络断了？）'; };
  x.send(f);
}

async function start() {
  if (!form.video) return toast('先选视频');
  if (!form.modes.length) return toast('至少选一种成品');
  $('#start').disabled = true;
  try { const j = await api('api/jobs', { video: form.video, modes: form.modes, backend: form.backend, song: form.song }); location.hash = '#/job/' + encodeURIComponent(j.id); }
  catch (e) { toast(e.message); $('#start').disabled = false; }
}

// ---------------------------------------------------------------- 选文件（服务器这台电脑上）
async function openPicker(cb, dir) {
  const dlg = $('#picker');
  try {
    const d = await api('api/browse?dir=' + encodeURIComponent(dir || (form.video ? form.video.replace(/[\\/][^\\/]*$/, '') : (INFO && INFO.home) || '')));
    $('#picker-path').textContent = d.dir;
    const items = [];
    if (d.parent) items.push(`<button data-dir="${esc(d.parent)}">⬆ 上一级</button>`);
    (d.roots || []).forEach((r) => items.push(`<button data-dir="${esc(r)}">💽 ${esc(r)}</button>`));
    d.dirs.forEach((n) => items.push(`<button data-dir="${esc(d.dir + (d.dir.endsWith('/') || d.dir.endsWith('\\') ? '' : sep(d.dir)) + n)}">📁 ${esc(n)}</button>`));
    d.files.forEach((f) => items.push(`<button data-file="${esc(d.dir + (d.dir.endsWith('/') || d.dir.endsWith('\\') ? '' : sep(d.dir)) + f.name)}">🎞 ${esc(f.name)} <span class="sub">${fmtSize(f.size)}</span></button>`));
    $('#picker-list').innerHTML = items.join('') || '<div class="empty">这里没有视频</div>';
    $('#picker-list').onclick = (e) => { const b = e.target.closest('button'); if (!b) return; if (b.dataset.dir) openPicker(cb, b.dataset.dir); else { dlg.close(); cb(b.dataset.file); } };
    dlg.querySelector('[data-close]').onclick = () => dlg.close();
    if (!dlg.open) dlg.showModal();
  } catch (e) { toast(e.message); }
}
const sep = (d) => (d.includes('\\') && !d.includes('/') ? '\\' : '/');

// ---------------------------------------------------------------- 我的视频
async function viewJobs() {
  main.innerHTML = `<div class="wrap"><div class="head"><h1>我的视频</h1><a class="btn btn-p" href="#/new">新建处理</a></div><div class="panel list" id="jl"><div class="empty">读取中…</div></div></div>`;
  const draw = async () => {
    let js; try { js = await api('api/jobs'); } catch (e) { return toast(e.message); }
    if (!$('#jl')) return;
    $('#jl').innerHTML = js.length ? js.map((j) => { const [t, c] = STATE[j.state] || [j.state, 'b-wait'];
      return `<div class="it"><div class="nm"><a href="#/job/${encodeURIComponent(j.id)}">${esc(j.video || j.id)}</a><div class="sub">${fmtTime(j.started || j.created)} · ${(j.modes || []).length} 种成品 · ${esc(j.backend)}${j.state === 'running' ? ' · ' + esc(j.total) : ''}</div></div>
      <span class="badge ${c}">${t}${j.state === 'running' ? ` ${j.steps_done}/${j.steps_all}` : ''}</span><a class="btn" href="#/job/${encodeURIComponent(j.id)}">${j.state === 'running' ? '看进度' : '打开'}</a></div>`; }).join('')
      : `<div class="empty"><div class="ic"><svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="#868e96" stroke-width="1.5"><rect x="3" y="5" width="18" height="14" rx="2"></rect><path d="M10 9.5l4.5 2.5-4.5 2.5z"></path></svg></div><b>还没有处理过视频</b><div>点「新建处理」开始第一段</div></div>`;
  };
  await draw();
  pollTimer = setInterval(draw, 3000);
}

// ---------------------------------------------------------------- 一个任务
async function viewJob(id) {
  main.innerHTML = `<div class="wrap"><div class="empty">读取中…</div></div>`;
  let showLog = false, cur = null, built = false;
  const draw = async () => {
    let j; try { j = await api('api/jobs/' + encodeURIComponent(id) + '?log=300'); } catch (e) { main.innerHTML = `<div class="wrap"><div class="panel empty">${esc(e.message)}</div></div>`; return; }
    const [t, c] = STATE[j.state] || [j.state, 'b-wait'];
    const pct = j.steps_all ? Math.round(100 * j.steps_done / j.steps_all) : 0;
    const active = j.state === 'running' || j.state === 'queued';
    if (!built) {
      main.innerHTML = `<div class="wrap">
        <div class="head"><h1 style="word-break:break-all">${esc(j.video || j.id)}</h1>
          <div style="display:flex;flex-wrap:wrap;gap:8px">
            <a class="btn" href="mark/${encodeURIComponent(j.id)}/" target="_blank" rel="noopener">画面框定位器（标点）</a>
            <button class="btn" id="b-open">打开输出目录</button>
            <button class="btn btn-danger" id="b-stop">停止</button>
            <button class="btn btn-p" id="b-restart">继续 / 重新开始</button>
          </div></div>
        <div class="panel"><div class="panel-b">
          <div class="head"><span style="font-weight:700;font-size:16px" id="j-head"></span><span class="sub" id="j-total"></span></div>
          <div class="bar" style="margin-top:10px" role="progressbar" aria-label="总进度" aria-valuemin="0" aria-valuemax="100"><i id="j-bar"></i></div>
        </div></div>
        <div class="row">
          <div class="grow panel"><div class="panel-h"><h2>每一步</h2><span class="sub">鼠标放在步骤上看它在做什么</span></div><ol class="steps" id="j-steps"></ol></div>
          <div class="side-col" style="display:flex;flex-direction:column;gap:16px">
            <div class="panel" id="j-res"></div>
            <div class="panel"><div class="panel-h"><h2>帮忙改进</h2></div><div class="panel-b" style="display:flex;flex-direction:column;gap:8px">
              <button class="btn" id="b-pack">打包分析包（定位不准时发给开发者）</button>
              <button class="btn" id="b-contrib">生成训练数据贡献包</button><div class="sub" id="j-pk"></div></div></div>
          </div>
        </div>
        <div class="panel"><div class="panel-h"><h2>日志</h2><button class="btn" id="b-log">展开</button></div><pre class="log" id="j-log" hidden></pre></div>
      </div>`;
      $('#b-stop').onclick = async () => { if (!confirm('停止这次处理？已完成的步骤会保留，之后可以接着做。')) return; try { await api(`api/jobs/${encodeURIComponent(id)}/stop`, {}); draw(); } catch (e) { toast(e.message); } };
      $('#b-restart').onclick = async () => { try { await api(`api/jobs/${encodeURIComponent(id)}/restart`, {}); toast('已加入队列，会从没完成的步骤接着做'); draw(); } catch (e) { toast(e.message); } };
      $('#b-open').onclick = async () => { try { await api(`api/jobs/${encodeURIComponent(id)}/open`, {}); } catch (e) { toast(e.message); } };
      $('#b-log').onclick = () => { showLog = !showLog; $('#j-log').hidden = !showLog; $('#b-log').textContent = showLog ? '收起' : '展开'; };
      const pk = (act, label) => async () => { $('#j-pk').textContent = label + '生成中…'; try { const d = await api(`api/jobs/${encodeURIComponent(id)}/${act}`, {}); $('#j-pk').innerHTML = `已生成：<a href="api/jobs/${encodeURIComponent(id)}/file?p=${encodeURIComponent(d.file)}">下载 ${esc(d.file)}</a>` + (act === 'contribute' ? '。先看一眼里面的画面，再到 GitHub 提 Issue 拖进去（<a href="https://github.com/uesrbai/maimai-ideal-guide/issues/new?template=contribution.yml" target="_blank" rel="noopener">打开提交页面</a>）' : ''); } catch (e) { $('#j-pk').textContent = e.message; } };
      $('#b-pack').onclick = pk('pack', '分析包'); $('#b-contrib').onclick = pk('contribute', '贡献包');
      built = true;
    }
    $('#j-head').innerHTML = `<span class="badge ${c}">${t}</span> 第 ${j.steps_done} 步完成 / 共 ${j.steps_all} 步 · ${pct}%`;
    $('#j-total').textContent = j.total || '';
    $('#j-bar').style.width = pct + '%';
    $('#b-stop').disabled = !active; $('#b-restart').disabled = active;
    const ICON = { done: '✓', skip: '✓', run: '▶', fail: '✗', fallback: '!', wait: '' };
    $('#j-steps').innerHTML = j.steps.map((s) => `<li class="${s.state === 'run' ? 'run' : s.state === 'wait' ? 'wait' : ''}" title="${esc(s.desc)}"><span class="st ${esc(s.state)}">${ICON[s.state] ?? ''}</span><div class="t"><div>${esc(s.title)}</div><div class="sub">${esc(s.desc)}</div></div><span class="i">${esc(s.state === 'skip' ? '已有结果，跳过' : s.info)}</span></li>`).join('');
    const res = j.results || {}; const keys = Object.keys(res);
    if (keys.length) {
      if (!cur || !res[cur]) cur = keys.includes('cabinet') ? 'cabinet' : keys[0];
      const NAMES = { stab: '防抖版', cabinet: '回正机台版', screen: '纯屏幕版', compose: '版式合成版' };
      const r = res[cur]; const vf = (p) => `api/jobs/${encodeURIComponent(id)}/file?p=${encodeURIComponent(p)}`;
      const box = $('#j-res');
      if (box.dataset.cur !== cur + keys.join()) {
        box.dataset.cur = cur + keys.join();
        box.innerHTML = `<div class="panel-h"><h2>成品</h2><div class="seg" id="j-tabs">${keys.map((k) => `<button class="${k === cur ? 'on' : ''}" data-k="${k}">${NAMES[k] || k}</button>`).join('')}</div></div>
          <div class="panel-b"><video controls preload="metadata" src="${vf(r.compare || r.main)}"></video>
          <div class="sub" style="margin-top:6px">${r.compare ? '左原片、右成品' : ''}</div>
          <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px"><a class="btn" href="${vf(r.main)}" download>下载成品</a>${r.compare ? `<a class="btn" href="${vf(r.compare)}" download>下载对比视频</a>` : ''}</div></div>`;
        $('#j-tabs').onclick = (e) => { const b = e.target.closest('[data-k]'); if (b) { cur = b.dataset.k; draw(); } };
      }
    } else {
      $('#j-res').innerHTML = `<div class="panel-h"><h2>成品</h2></div><div class="empty">${active ? '出片后在这里直接播放' : '还没有成品'}</div>`;
    }
    const lg = $('#j-log'); const atBottom = lg.scrollTop + lg.clientHeight >= lg.scrollHeight - 8;
    lg.textContent = (j.log || []).join('\n'); if (atBottom) lg.scrollTop = lg.scrollHeight;
    if (!active) { clearInterval(pollTimer); pollTimer = null; }
    else if (!pollTimer) pollTimer = setInterval(draw, 1500);
  };
  await draw();
}

// ---------------------------------------------------------------- 其他页
async function viewMarker() {
  let js = []; try { js = await api('api/jobs'); } catch (e) {}
  main.innerHTML = `<div class="wrap"><div class="head"><h1>画面框定位器</h1></div>
    <div class="panel"><div class="panel-b"><p style="margin-top:0">自动找机台不准、或者想让定位更准时，在视频上手动标一下：按住 <b>I</b> 点判定环（内框），按住 <b>O</b> 点 8 个按键中心（外框），按住 <b>D</b> 点判定点。标完重新开始处理，就会用你的标注起步。处理进行中也可以标。</p></div>
    <div class="list">${js.length ? js.map((j) => `<div class="it"><div class="nm">${esc(j.video || j.id)}<div class="sub">${(STATE[j.state] || [j.state])[0]}</div></div><a class="btn btn-p" href="mark/${encodeURIComponent(j.id)}/" target="_blank" rel="noopener">打开标点</a></div>`).join('') : '<div class="empty">先在「一键出片」里开始处理一段视频</div>'}</div></div></div>`;
}
function viewLayout() {
  main.innerHTML = `<div class="wrap"><div class="head"><h1>版式与蒙版</h1></div><div class="panel empty"><b>网页版还没做这一页</b><div>版式（画中画、谱面视频、蒙版、贴图）暂时在终端界面里设：双击 maiig.bat → 「版式与蒙版」。</div></div></div>`;
}
async function viewEnv() {
  main.innerHTML = `<div class="wrap"><div class="head"><h1>环境与更新</h1></div><div class="panel" id="env"><div class="empty">读取中…</div></div></div>`;
  INFO = await api('api/info').catch(() => INFO);
  if (!INFO) return;
  $('#env').innerHTML = `<div class="panel-b">
    <div class="kv"><span>版本</span><span>maiig ${esc(INFO.version)}</span></div>
    <div class="kv"><span>CPU</span><span>${INFO.cores} 核</span></div>
    ${INFO.gpu.map((g) => `<div class="kv"><span>${esc(g.name)}</span><span style="color:${g.ok ? 'var(--ok)' : '#868e96'}">${esc(g.info)}</span></div>`).join('')}
    <div class="kv"><span>成品保存在</span><span style="word-break:break-all">${esc(INFO.out_base)}</span></div>
    <div class="kv"><span>更新</span><span>${INFO.update.length ? esc(INFO.update.join('；')) : '已是最新（或没检查）'}</span></div>
    <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:14px">
      <button class="btn btn-p" id="b-up">检查并更新</button>
      <button class="btn btn-danger" id="b-quit">停止服务</button></div>
    <div class="sub" id="env-msg" style="margin-top:8px">停止服务会结束这个网页界面（正在处理的视频也会停，下次接着做）。终端界面照常能用。</div></div>`;
  $('#b-up').onclick = async () => { $('#env-msg').textContent = '更新中…'; try { const d = await api('api/update', {}); $('#env-msg').textContent = d.log.join('；') + '（程序更新后要重新启动服务才生效）'; } catch (e) { $('#env-msg').textContent = e.message; } };
  $('#b-quit').onclick = async () => { if (!confirm('停止 maiig 网页服务？')) return; await api('api/shutdown', {}).catch(() => {}); document.body.innerHTML = '<div class="empty" style="margin-top:20vh"><b>maiig 网页服务已停止</b><div>要再用，重新运行 maiig web</div></div>'; };
}
function viewHelp() {
  main.innerHTML = `<div class="wrap"><div class="head"><h1>使用说明</h1></div><div class="panel"><div class="panel-b" style="max-width:760px">
  <h2>三步出片</h2><ol><li>「一键出片」选视频（这台电脑上的直接选；在手机或别的电脑上就上传）。</li><li>勾要出的成品，看预计耗时，点「开始处理」。</li><li>处理中可以看每一步的进度、去标点；完成后在页面里直接播放对比视频、下载成品。</li></ol>
  <h2>在手机 / 别的电脑上用</h2><p>启动时用 <code>maiig web --host 0.0.0.0</code>，按终端里打印的局域网地址（带口令）打开。要从外网用，可以用 frp 或反向代理把端口映射到域名，同样带口令。</p>
  <h2>终端界面</h2><p>双击 maiig.bat（Mac：maiig.command）打开的终端界面照常能用，两者看到的是同一份成品。</p>
  <p class="sub">仓库：<a href="https://github.com/uesrbai/maimai-ideal-guide" target="_blank" rel="noopener">github.com/uesrbai/maimai-ideal-guide</a> · AGPL-3.0</p></div></div></div>`;
}

// ---------------------------------------------------------------- 启动
(async () => {
  try {
    INFO = await api('api/info');
    if (INFO.update && INFO.update.length) { const b = $('#btn-update'); b.hidden = false; b.title = INFO.update.join('；'); b.onclick = () => { location.hash = '#/env'; }; }
    if (INFO.repo) $('#repo').href = INFO.repo;
    const ok = (INFO.gpu || []).some((g) => g.name.includes('关键点模型') && g.ok);
    $('#chip-route').textContent = ok ? '模型可用' : 'CPU 路线';
  } catch (e) {}
  if (location.search.includes('token=')) history.replaceState(null, '', location.pathname + location.hash);
  route();
})();
