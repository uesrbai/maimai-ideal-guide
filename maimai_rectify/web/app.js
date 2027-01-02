// maiig 网页界面：单页，地址栏 # 后面是页面（#/new、#/jobs、#/job/<id>…）。所有请求都用相对地址（套反向代理也能用）。
// 文字都在 i18n.js（中文 / 日本語 / English）。
'use strict';
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const main = $('#main');
let INFO = null, pollTimer = null;
const form = { video: '', modes: ['stab', 'cabinet'], song: true, backend: 'auto' };

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
  return d;
}
function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove('show'), 4000); }
const fmtSize = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + ' GB' : (b / 1e6).toFixed(0) + ' MB';
const LOCALE = () => ({ zh: 'zh-CN', ja: 'ja-JP', en: 'en-US' }[LANG] || 'zh-CN');
const fmtTime = (t) => t ? new Date(t * 1000).toLocaleString(LOCALE(), { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';
const fmtDur = (s) => {
  s = Math.round(s); const m = Math.floor(s / 60), r = s % 60, h = Math.floor(s / 3600);
  if (LANG === 'en') return s < 60 ? s + 's' : s < 3600 ? m + 'm' + (r ? ' ' + r + 's' : '') : h + 'h ' + Math.round((s % 3600) / 60) + 'm';
  if (s < 60) return s + ' 秒'; if (s < 3600) return m + ' 分' + (r ? ' ' + r + ' 秒' : '');
  return h + (LANG === 'ja' ? ' 時間 ' : ' 小时 ') + Math.round((s % 3600) / 60) + ' 分';
};
const STATE = () => ({ queued: [T('st_queued'), 'b-wait'], running: [T('st_running'), 'b-run'], done: [T('st_done'), 'b-done'], failed: [T('st_failed'), 'b-fail'], stopped: [T('st_stopped'), 'b-stop'] });
const MODES = () => ['stab', 'cabinet', 'screen', 'compose'].map((k) => [k, T('m_' + k), T('m_' + k + '_d')]);
const ROUTES = () => ['auto', 'cpu', 'gpu', 'yolo'].map((k) => [k, T('r_' + k), T('r_' + k + '_d')]);

// ---------------------------------------------------------------- 语言
function applyStatic() {
  document.documentElement.lang = { zh: 'zh-CN', ja: 'ja', en: 'en' }[LANG];
  document.title = T('app');
  $('.title').textContent = T('app');
  document.querySelectorAll('[data-t]').forEach((el) => { el.textContent = T(el.dataset.t); });
  const ub = $('#btn-update'); if (ub && ub.dataset.newv) ub.textContent = T('update_to', { v: 'v' + ub.dataset.newv });
  const sel = $('#lang');
  sel.setAttribute('aria-label', T('lang'));
  sel.value = LANG;
}
$('#lang').onchange = async (e) => {
  LANG = e.target.value; localStorage.setItem('maiig_lang', LANG);
  await api('api/lang', { lang: LANG }).catch(() => {});      // 服务端的步骤名称、进度文字也换
  applyStatic(); route();
};

// ---------------------------------------------------------------- 路由
function route() {
  clearInterval(pollTimer); pollTimer = null;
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
  <div class="head"><h1>${esc(T('h_new'))} <em>maiig</em></h1><a class="btn" href="#/jobs">${esc(T('my_videos'))}</a></div>
  <div class="row">
    <div class="grow panel">
      <div class="panel-b" style="display:flex;flex-direction:column;gap:18px">
        <section><h2>${esc(T('video'))}</h2>
          <div class="field" style="margin-top:8px"><input type="text" id="video" placeholder="${esc(T('video_ph'))}" value="${esc(form.video)}" aria-label="${esc(T('video'))}">
          <button class="btn" id="browse">${esc(T('pick_here'))}</button></div>
          <div class="drop" id="drop" style="margin-top:10px">${esc(T('drop'))} <label style="color:var(--blue);cursor:pointer;text-decoration:underline">${esc(T('drop_pick'))}<input type="file" id="file" accept="video/*,.mov,.qt,.mkv,.flv,.ts,.m2ts,.mts,.wmv,.rmvb" hidden></label><div class="sub" id="upmsg"></div></div>
        </section>
        <section><h2>${esc(T('outputs'))}</h2><div class="sub">${esc(T('outputs_sub'))}</div>
          <div class="cards" id="modes" style="margin-top:8px"></div>
          <label style="display:flex;align-items:center;gap:8px;margin-top:10px;min-height:36px;cursor:pointer"><input type="checkbox" id="song" ${form.song ? 'checked' : ''} style="width:16px;height:16px;accent-color:#f59f00">${esc(T('song'))}</label>
        </section>
        <section><h2>${esc(T('route'))}</h2><div class="sub">${esc(T('route_sub'))}</div>
          <div class="seg" id="routes" style="margin-top:8px"></div><div class="sub" id="routeDesc" style="margin-top:8px"></div>
        </section>
      </div>
    </div>
    <div class="side-col panel">
      <div class="panel-b" style="border-bottom:1px solid var(--line)"><div class="sub">${esc(T('eta'))}</div><div class="big" id="eta">—</div><div class="sub" id="etaNote">${esc(T('eta_wait'))}</div></div>
      <div class="panel-b"><div id="etaRows"></div>
        <button class="btn btn-p btn-big" id="start" style="margin-top:14px">${esc(T('start'))}</button>
        <div class="sub" style="margin-top:8px">${esc(T('start_note'))}</div></div>
    </div>
  </div></div>`;
  const drawModes = () => { $('#modes').innerHTML = MODES().map(([k, n, d]) => `<button class="card ${form.modes.includes(k) ? 'on' : ''}" data-k="${k}" aria-pressed="${form.modes.includes(k)}"><b><span class="box">${form.modes.includes(k) ? '✓' : ''}</span>${esc(n)}</b><span class="sub">${esc(d)}</span></button>`).join(''); };
  const drawRoutes = () => { $('#routes').innerHTML = ROUTES().map(([k, n]) => `<button class="${form.backend === k ? 'on' : ''}" data-k="${k}" aria-pressed="${form.backend === k}">${esc(n)}</button>`).join(''); $('#routeDesc').textContent = ROUTES().find((r) => r[0] === form.backend)[2]; };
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
    $('#eta').textContent = allDone ? T('already') : T('about', { x: fmtDur(d.total) });
    $('#start').textContent = allDone ? T('again') : T('start');
    $('#etaNote').textContent = d.note;
    $('#etaRows').innerHTML = d.steps.filter((s) => s.est !== undefined).map((s) => `<div class="kv"><span title="${esc(s.desc)}">${esc(s.title)}</span><span>${s.est === null ? esc(T('done_step')) : esc(T('about', { x: fmtDur(s.est) }))}</span></div>`).join('');
  } catch (e) { $('#eta').textContent = '—'; $('#etaNote').textContent = e.message; $('#etaRows').innerHTML = ''; }
}

function upload(f) {
  const msg = $('#upmsg');
  const x = new XMLHttpRequest();
  x.open('POST', 'api/upload?name=' + encodeURIComponent(f.name));
  x.upload.onprogress = (e) => { if (e.lengthComputable) msg.textContent = T('up_prog', { p: Math.round(100 * e.loaded / e.total), a: fmtSize(e.loaded), b: fmtSize(e.total) }); };
  x.onload = () => { try { const d = JSON.parse(x.responseText); if (x.status !== 200) throw new Error(d.error); form.video = d.path; $('#video').value = d.path; msg.textContent = T('up_done'); plan(); } catch (e) { msg.textContent = T('up_fail', { e: e.message }); } };
  x.onerror = () => { msg.textContent = T('up_net'); };
  x.send(f);
}

async function start() {
  if (!form.video) return toast(T('need_video'));
  if (!form.modes.length) return toast(T('need_mode'));
  $('#start').disabled = true;
  try { const j = await api('api/jobs', { video: form.video, modes: form.modes, backend: form.backend, song: form.song }); location.hash = '#/job/' + encodeURIComponent(j.id); }
  catch (e) { toast(e.message); $('#start').disabled = false; }
}

// ---------------------------------------------------------------- 选文件（服务器这台电脑上）
const sep = (d) => (d.includes('\\') && !d.includes('/') ? '\\' : '/');
const join = (d, n) => d + (d.endsWith('/') || d.endsWith('\\') ? '' : sep(d)) + n;
// 先请服务端调起系统的选文件窗口（本机打开时）；不行再用页面里的列表
async function openPicker(cb, dir, kind) {
  try {
    const d = await api('api/pick', { kind: kind || 'video', title: T('pick_title'), dir: dir || (form.video ? form.video.replace(/[\\/][^\\/]*$/, '') : '') });
    if (d.path) cb(d.path);
    return;
  } catch (e) { /* 远程访问或没有图形界面：用下面的列表 */ }
  return openListPicker(cb, dir, kind);
}
async function openListPicker(cb, dir, kind) {
  const dlg = $('#picker');
  try {
    const d = await api('api/browse?dir=' + encodeURIComponent(dir || (form.video ? form.video.replace(/[\\/][^\\/]*$/, '') : (INFO && INFO.home) || '')) + (kind ? '&kind=' + kind : ''));
    $('#picker-title').textContent = T('pick_title'); dlg.querySelector('[data-close]').textContent = T('close');
    $('#picker-path').textContent = d.dir;
    const items = [];
    if (d.parent) items.push(`<button data-dir="${esc(d.parent)}">⬆ ${esc(T('up'))}</button>`);
    (d.roots || []).forEach((r) => items.push(`<button data-dir="${esc(r)}">💽 ${esc(r)}</button>`));
    d.dirs.forEach((n) => items.push(`<button data-dir="${esc(join(d.dir, n))}">📁 ${esc(n)}</button>`));
    d.files.forEach((f) => items.push(`<button data-file="${esc(join(d.dir, f.name))}">🎞 ${esc(f.name)} <span class="sub">${fmtSize(f.size)}</span></button>`));
    $('#picker-list').innerHTML = items.join('') || `<div class="empty">${esc(T('no_video_here'))}</div>`;
    $('#picker-list').onclick = (e) => { const b = e.target.closest('button'); if (!b) return; if (b.dataset.dir) openListPicker(cb, b.dataset.dir, kind); else { dlg.close(); cb(b.dataset.file); } };
    dlg.querySelector('[data-close]').onclick = () => dlg.close();
    if (!dlg.open) dlg.showModal();
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- 我的视频
async function viewJobs() {
  main.innerHTML = `<div class="wrap"><div class="head"><h1>${esc(T('my_videos'))}</h1><div style="display:flex;gap:8px"><button class="btn" id="jl-refresh">⟳ ${esc(T('refresh'))}</button><a class="btn btn-p" href="#/new">${esc(T('new_job'))}</a></div></div><div class="panel list" id="jl"><div class="empty">${esc(T('loading'))}</div></div></div>`;
  const draw = async () => {
    let js; try { js = await api('api/jobs'); } catch (e) { return toast(e.message); }
    if (!$('#jl')) return;
    const S = STATE();
    $('#jl').innerHTML = js.length ? js.map((j) => { const [t, c] = S[j.state] || [j.state, 'b-wait'];
      return `<div class="it"><div class="nm"><a href="#/job/${encodeURIComponent(j.id)}">${esc(j.video || j.id)}</a><div class="sub">${fmtTime(j.started || j.created)} · ${esc(T('n_outputs', { n: (j.modes || []).length }))} · ${esc(j.backend)}${j.state === 'running' ? ' · ' + esc(j.total) : ''}</div></div>
      <span class="badge ${c}">${esc(t)}${j.state === 'running' ? ` ${j.steps_done}/${j.steps_all}` : ''}</span><a class="btn" href="#/job/${encodeURIComponent(j.id)}">${esc(j.state === 'running' ? T('view_progress') : T('open'))}</a></div>`; }).join('')
      : `<div class="empty"><div class="ic"><svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="#868e96" stroke-width="1.5"><rect x="3" y="5" width="18" height="14" rx="2"></rect><path d="M10 9.5l4.5 2.5-4.5 2.5z"></path></svg></div><b>${esc(T('no_jobs'))}</b><div>${esc(T('no_jobs_sub'))}</div></div>`;
  };
  await draw();
  $('#jl-refresh').onclick = () => draw();
  pollTimer = setInterval(draw, 2000);
}

// ---------------------------------------------------------------- 一个任务
async function viewJob(id) {
  main.innerHTML = `<div class="wrap"><div class="empty">${esc(T('loading'))}</div></div>`;
  let showLog = false, cur = null, built = false, last = null;
  const enc = encodeURIComponent(id);
  const draw = async () => {
    let j;
    try { j = await api('api/jobs/' + enc + '?log=300'); last = j; }
    catch (e) {                                   // 连不上：页面上的内容留着，提示一下，继续每秒重试
      if (!built) { main.innerHTML = `<div class="wrap"><div class="panel empty">${esc(e.message)}</div></div>`; return; }
      $('#j-total').textContent = T('conn_lost'); if (!pollTimer) pollTimer = setInterval(draw, 1000); return;
    }
    const [t, c] = STATE()[j.state] || [j.state, 'b-wait'];
    // 进度 = 已完成的步数 + 正在跑那一步的百分比（每秒更新，进度条平滑过渡）
    const runStep = (j.steps || []).find((s) => s.state === 'run');
    const runFrac = runStep ? Math.min(0.99, (parseInt(String(runStep.info).match(/^(\d+)%/)?.[1] || '0', 10)) / 100) : 0;
    const pctF = j.steps_all ? 100 * (j.steps_done + (j.state === 'running' ? runFrac : 0)) / j.steps_all : 0;
    const pct = Math.round(pctF);
    const active = j.state === 'running' || j.state === 'queued';
    if (!built) {
      main.innerHTML = `<div class="wrap">
        <div class="head"><h1 style="word-break:break-all">${esc(j.video || j.id)}</h1>
          <div style="display:flex;flex-wrap:wrap;gap:8px">
            <button class="btn" id="b-refresh" title="${esc(T('refresh_tip'))}">⟳ ${esc(T('refresh'))}</button>
            <a class="btn" href="mark/${enc}/" target="_blank" rel="noopener">${esc(T('marker_btn'))}</a>
            <button class="btn" id="b-open">${esc(T('open_dir'))}</button>
            <button class="btn btn-danger" id="b-stop">${esc(T('stop'))}</button>
            <button class="btn btn-p" id="b-restart">${esc(T('restart'))}</button>
          </div></div>
        <div class="panel"><div class="panel-b">
          <div class="head"><span style="font-weight:700;font-size:16px" id="j-head"></span><span class="sub" id="j-total"></span></div>
          <div class="bar" style="margin-top:10px" role="progressbar" aria-valuemin="0" aria-valuemax="100"><i id="j-bar"></i></div>
        </div></div>
        <div class="row">
          <div class="grow panel"><div class="panel-h"><h2>${esc(T('steps'))}</h2><span class="sub">${esc(T('steps_sub'))}</span></div><ol class="steps" id="j-steps"></ol></div>
          <div class="side-col" style="display:flex;flex-direction:column;gap:16px">
            <div class="panel"><div class="panel-h"><h2>${esc(T('live'))}</h2>
              <label style="display:flex;align-items:center;gap:6px;cursor:pointer"><input type="checkbox" id="j-live" style="width:16px;height:16px;accent-color:#f59f00">${esc(T('live_on'))}</label></div>
              <div class="panel-b" id="j-live-b"><div class="sub">${esc(T('live_sub'))}</div></div></div>
            <div class="panel" id="j-res"></div>
            <div class="panel"><div class="panel-h"><h2>${esc(T('help_improve'))}</h2></div><div class="panel-b" style="display:flex;flex-direction:column;gap:8px">
              <button class="btn" id="b-pack">${esc(T('pack'))}</button>
              <button class="btn" id="b-contrib">${esc(T('contrib'))}</button><div class="sub" id="j-pk"></div></div></div>
          </div>
        </div>
        <div class="panel"><div class="panel-h"><h2>${esc(T('log'))}</h2><button class="btn" id="b-log">${esc(T('expand'))}</button></div><pre class="log" id="j-log" hidden></pre></div>
      </div>`;
      $('#b-refresh').onclick = async () => {        // 立刻重新拉一次，并把轮询接上
        const b = $('#b-refresh'); b.disabled = true;
        const lb = $('#j-live-b'); if (lb) lb.dataset.t = '';
        const rb = $('#j-res'); if (rb) rb.dataset.cur = '';
        await draw(); if (!pollTimer && last && (last.state === 'running' || last.state === 'queued')) pollTimer = setInterval(draw, 1000);
        setTimeout(() => { b.disabled = false; }, 400);
      };
      $('#b-stop').onclick = async () => { if (!confirm(T('confirm_stop'))) return; try { await api(`api/jobs/${enc}/stop`, {}); draw(); } catch (e) { toast(e.message); } };
      $('#b-restart').onclick = async () => { try { await api(`api/jobs/${enc}/restart`, {}); toast(T('queued_msg')); draw(); } catch (e) { toast(e.message); } };
      $('#b-open').onclick = async () => { try { await api(`api/jobs/${enc}/open`, {}); } catch (e) { toast(e.message); } };
      $('#b-log').onclick = () => { showLog = !showLog; $('#j-log').hidden = !showLog; $('#b-log').textContent = showLog ? T('collapse') : T('expand'); };
      const pk = (act, name) => async () => {
        $('#j-pk').textContent = T('making', { x: T(name) });
        try {
          const d = await api(`api/jobs/${enc}/${act}`, {});
          $('#j-pk').innerHTML = esc(T('made')) + `<a href="api/jobs/${enc}/file?p=${encodeURIComponent(d.file)}">${esc(T('download'))} ${esc(d.file)}</a>` +
            (d.can_upload ? `<div style="margin-top:8px"><button class="btn btn-p" id="b-upl">${esc(T('upload_direct'))}</button></div>`
              : (act === 'contribute' ? esc(T('contrib_next')) + `<a href="https://github.com/uesrbai/maimai-ideal-guide/issues/new?template=contribution.yml" target="_blank" rel="noopener">${esc(T('open_submit'))}</a>）` : ''));
          const ub = $('#b-upl');
          if (ub) ub.onclick = async () => {
            if (!confirm(T('upload_confirm'))) return;
            ub.disabled = true; ub.textContent = T('uploading');
            try { const r = await api(`api/jobs/${enc}/upload`, { file: d.file, kind: act }); ub.textContent = T('uploaded', { id: r.id }); }
            catch (e) { ub.disabled = false; ub.textContent = T('upload_direct'); toast(e.message); }
          };
        } catch (e) { $('#j-pk').textContent = e.message; }
      };
      $('#b-pack').onclick = pk('pack', 'pack_name'); $('#b-contrib').onclick = pk('contribute', 'contrib_name');
      $('#j-live').onchange = async (e) => { try { await api(`api/jobs/${enc}/live`, { on: e.target.checked }); } catch (er) { toast(er.message); } draw(); };
      built = true;
    }
    $('#j-head').innerHTML = `<span class="badge ${c}">${esc(t)}</span> ` + esc(T('progress_head', { a: j.steps_done, b: j.steps_all, p: pct }));
    $('#j-total').textContent = j.total || '';
    $('#j-live').checked = !!j.live;
    const lb = $('#j-live-b');
    if (j.live && j.live_t && active) {
      const src = `api/jobs/${enc}/file?p=${encodeURIComponent('work/preview.jpg')}&t=${j.live_t}`;
      if (lb.dataset.t !== String(j.live_t)) { lb.dataset.t = String(j.live_t); lb.innerHTML = `<img alt="${esc(T('live'))}" src="${src}" style="width:100%;border-radius:4px;border:1px solid var(--line)"><div class="sub" style="margin-top:6px">${esc(T('live_legend'))}</div>`; }
    } else if (j.live && active) { if (lb.dataset.t !== 'wait') { lb.dataset.t = 'wait'; lb.innerHTML = `<div class="sub">${esc(T('live_wait'))}</div>`; } }
    else if (lb.dataset.t !== 'off') { lb.dataset.t = 'off'; lb.innerHTML = `<div class="sub">${esc(T(active ? 'live_sub' : 'live_idle'))}</div>`; }
    $('#j-bar').style.width = pctF.toFixed(2) + '%'; $('#j-bar').parentElement.setAttribute('aria-valuenow', pct);
    $('#j-bar').parentElement.classList.toggle('live', j.state === 'running');
    $('#b-stop').disabled = !active; $('#b-restart').disabled = active;
    const ICON = { done: '✓', skip: '✓', run: '▶', fail: '✗', fallback: '!', wait: '' };
    $('#j-steps').innerHTML = j.steps.map((s) => `<li class="${s.state === 'run' ? 'run' : s.state === 'wait' ? 'wait' : ''}" title="${esc(s.desc)}"><span class="st ${esc(s.state)}">${ICON[s.state] ?? ''}</span><div class="t"><div>${esc(s.title)}</div><div class="sub">${esc(s.desc)}</div></div><span class="i">${esc(s.state === 'skip' ? T('skip_info') : s.info)}</span></li>`).join('');
    const res = j.results || {}; const keys = Object.keys(res);
    if (keys.length) {
      if (!cur || !res[cur]) cur = keys.includes('cabinet') ? 'cabinet' : keys[0];
      const r = res[cur]; const vf = (p) => `api/jobs/${enc}/file?p=${encodeURIComponent(p)}`;
      const box = $('#j-res');
      if (box.dataset.cur !== cur + keys.join() + LANG) {
        box.dataset.cur = cur + keys.join() + LANG;
        box.innerHTML = `<div class="panel-h"><h2>${esc(T('results'))}</h2><div class="seg" id="j-tabs">${keys.map((k) => `<button class="${k === cur ? 'on' : ''}" data-k="${k}">${esc(T('m_' + k))}</button>`).join('')}</div></div>
          <div class="panel-b"><video controls preload="metadata" src="${vf(r.compare || r.main)}"></video>
          <div class="sub" style="margin-top:6px">${r.compare ? esc(T('lr')) : ''}</div>
          <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px"><a class="btn" href="${vf(r.main)}" download>${esc(T('dl_main'))}</a>${r.compare ? `<a class="btn" href="${vf(r.compare)}" download>${esc(T('dl_cmp'))}</a>` : ''}</div></div>`;
        $('#j-tabs').onclick = (e) => { const b = e.target.closest('[data-k]'); if (b) { cur = b.dataset.k; draw(); } };
      }
    } else {
      $('#j-res').innerHTML = `<div class="panel-h"><h2>${esc(T('results'))}</h2></div><div class="empty">${esc(active ? T('res_wait') : T('res_none'))}</div>`;
    }
    const lg = $('#j-log'); const atBottom = lg.scrollTop + lg.clientHeight >= lg.scrollHeight - 8;
    lg.textContent = (j.log || []).join('\n'); if (atBottom) lg.scrollTop = lg.scrollHeight;
    if (!active) { clearInterval(pollTimer); pollTimer = null; }
    else if (!pollTimer) pollTimer = setInterval(draw, 1000);
  };
  await draw();
}

// ---------------------------------------------------------------- 其他页
async function viewMarker() {
  let js = []; try { js = await api('api/jobs'); } catch (e) {}
  const S = STATE();
  main.innerHTML = `<div class="wrap"><div class="head"><h1>${esc(T('nav_marker'))}</h1></div>
    <div class="panel"><div class="panel-b"><p style="margin-top:0">${esc(T('marker_intro'))}</p></div>
    <div class="list">${js.length ? js.map((j) => `<div class="it"><div class="nm">${esc(j.video || j.id)}<div class="sub">${esc((S[j.state] || [j.state])[0])}</div></div><a class="btn btn-p" href="mark/${encodeURIComponent(j.id)}/" target="_blank" rel="noopener">${esc(T('open_marker'))}</a></div>`).join('') : `<div class="empty">${esc(T('marker_empty'))}</div>`}</div></div></div>`;
}
// 版式示意图：按版式画画布、主画面、焦点（蒙版）和组件；主画面可以拖动
function layoutSVG(L, comps, slots) {
  const W = L.canvas.width, H = L.canvas.height, k = 300 / Math.max(W, H), w = W * k, h = H * k;
  const m = L.main, sc = m.scale ?? 1;
  const ar = m.layer === 'stab' ? 9 / 16 : 1;                 // 主画面宽高比（示意）
  let mh = (m.fit === 'width' ? w / ar : h) * sc, mw = mh * ar;
  if (m.fit === 'width') { mw = w * sc; mh = mw / ar; }
  const cx = (m.x ?? 0.5) * w, cy = (m.y ?? 0.5) * h, r = Math.min(mw, mh) * 0.36;
  const shape = (L.focus || {}).shape || 'circle';
  let focus = '';
  if (shape === 'circle') focus = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="#fff3bf" stroke="#f59f00" stroke-width="1.5"/>`;
  else if (shape === 'ellipse') focus = `<ellipse cx="${cx}" cy="${cy}" rx="${r * 1.25}" ry="${r}" fill="#fff3bf" stroke="#f59f00" stroke-width="1.5"/>`;
  else if (shape === 'roundrect') focus = `<rect x="${cx - r * 1.1}" y="${cy - r}" width="${r * 2.2}" height="${r * 2}" rx="${r * 0.3}" fill="#fff3bf" stroke="#f59f00" stroke-width="1.5"/>`;
  const orient = W >= H ? 'landscape' : 'portrait';
  const ovs = (comps || []).map((o, n) => {
    const g = compGeo(o, orient, slots);
    const x = g.x * w, y = g.y * h, s = g.size * h;
    const lab = `<text x="${x}" y="${y + 4}" font-size="11" text-anchor="middle" fill="#495057">${n + 1}</text>`;
    if (o.type === 'pip') return `<circle cx="${x}" cy="${y}" r="${s / 2}" fill="#e7f5ff" stroke="#1c7ed6" stroke-width="1.2"/>` + lab;
    if (o.type === 'media') return `<rect x="${x - s * 0.8}" y="${y - s / 2}" width="${s * 1.6}" height="${s}" rx="3" fill="#f3f0ff" stroke="#7048e8" stroke-width="1.2"/>` + lab;
    if (o.type === 'image') return `<rect x="${x - g.width * w / 2}" y="${y - g.width * w * 0.3}" width="${g.width * w}" height="${g.width * w * 0.6}" rx="2" fill="#fff0f6" stroke="#d6336c"/>` + lab;
    if (o.type === 'text') return `<text x="${x}" y="${y + s * 0.35}" font-size="${Math.max(8, s)}" text-anchor="middle" fill="${esc(o.color || '#fff')}" stroke="#000" stroke-width=".6">${esc((o.text || '').slice(0, 14) || 'Aa')}</text>`;
    if (o.type === 'template') return `<rect x="2" y="2" width="${w - 4}" height="${h - 4}" fill="none" stroke="#e8590c" stroke-width="3" stroke-dasharray="6 4"/>`;
    return '';
  }).join('');
  const bgt = (L.background || {}).type;
  const bg = bgt === 'color' ? (L.background.color || '#222') : bgt === 'image' ? '#d0bfff' : '#adb5bd';
  return `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" data-w="${w}" data-h="${h}" style="max-width:100%;height:auto;touch-action:none;cursor:move">
    <rect width="${w}" height="${h}" fill="${bg}"/>
    <rect class="mainbox" x="${cx - mw / 2}" y="${cy - mh / 2}" width="${mw}" height="${mh}" fill="#ced4da" stroke="#868e96" stroke-dasharray="3 3" style="cursor:move"/>${focus}
    <circle cx="${cx}" cy="${cy}" r="3" fill="#e8590c"/>${ovs}</svg>`;
}
function compGeo(o, orient, slots) {
  const sl = (slots && slots[orient] && slots[orient][o.slot || 'left']) || [0.15, 0.3, 0.35];
  return { x: o.x ?? (o.type === 'media' ? sl[0] : 0.85), y: o.y ?? (o.type === 'media' ? sl[1] : 0.2),
           size: o.size ?? (o.type === 'media' ? sl[2] : o.type === 'text' ? 0.06 : 0.3), width: o.width ?? 0.2 };
}

const lay = { job: '', preset: 'landscape_blur', canvas: '1920x1080', main: '', shape: '',
  pos: { x: 0.5, y: 0.5, scale: 1 }, background: { image: '' },
  outside: { blur: 0.012, dim: 1.0, desaturate: 0, tint: '#000000', tint_alpha: 0 }, comps: null, frame: '' };
async function viewLayout() {
  main.innerHTML = `<div class="wrap"><div class="empty">${esc(T('loading'))}</div></div>`;
  let presets = [], slots = {}, jobs = [];
  try { const [a, b] = await Promise.all([api('api/layouts'), api('api/jobs')]); presets = a.presets; slots = a.slots; jobs = b; } catch (e) { return toast(e.message); }
  jobs = jobs.filter((j) => ['stab', 'cabinet', 'screen'].some((m) => (j.modes || []).includes(m)) && j.state === 'done');
  if (!lay.job && jobs.length) lay.job = jobs[0].id;
  const P = () => presets.find((p) => p.key === lay.preset) || presets[0];
  const seedComps = () => { lay.comps = JSON.parse(JSON.stringify(P().layout.overlays || [])); };
  if (!lay.comps) seedComps();
  const sel = (id, opts, v, cls = '') => `<select id="${id}" class="${cls}">${opts.map(([k, n]) => `<option value="${esc(k)}" ${k === v ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select>`;
  const range = (id, lab, min, max, step, v) => `<label>${esc(lab)} <output id="${id}-v"></output><input type="range" id="${id}" min="${min}" max="${max}" step="${step}" value="${v}"></label>`;
  main.innerHTML = `<div class="wrap">
  <div class="head"><h1>${esc(T('nav_layout'))}</h1></div>
  ${jobs.length ? '' : `<div class="panel empty"><b>${esc(T('lay_nojob'))}</b></div>`}
  <div class="row">
    <div class="grow panel"><div class="panel-b" style="display:flex;flex-direction:column;gap:20px">
      <section><h2>${esc(T('lay_job'))}</h2><div style="margin-top:8px">${sel('l-job', jobs.map((j) => [j.id, j.video || j.id]), lay.job, 'inp')}</div></section>
      <section><h2>${esc(T('lay_preset'))}</h2><div class="sub">${esc(T('lay_preset_sub'))}</div>
        <div class="cards" id="l-presets" style="margin-top:8px"></div></section>
      <section><h2>${esc(T('lay_frame_h'))}</h2><div class="sub">${esc(T('lay_drag'))}</div>
        <div class="form-grid" style="margin-top:8px">
          <label>${esc(T('lay_canvas'))}${sel('l-canvas', [['1920x1080', T('lay_land')], ['1080x1920', T('lay_port')], ['1080x1080', T('lay_sq')], ['3840x2160', T('lay_land4k')], ['', T('lay_follow')]], lay.canvas)}</label>
          <label>${esc(T('lay_main'))}${sel('l-main', [['', T('lay_follow')], ['cabinet', T('m_cabinet')], ['stab', T('m_stab')], ['screen', T('m_screen')]], lay.main)}</label>
          ${range('p-x', T('lay_px'), 0.1, 0.9, 0.005, lay.pos.x)}${range('p-y', T('lay_py'), 0.1, 0.9, 0.005, lay.pos.y)}${range('p-s', T('lay_ps'), 0.5, 1.6, 0.01, lay.pos.scale)}
        </div><button class="btn" id="p-reset" style="margin-top:8px">${esc(T('lay_center'))}</button></section>
      <section><h2>${esc(T('lay_mask_h'))}</h2><div class="sub">${esc(T('lay_hint_dim'))}</div>
        <div class="form-grid" style="margin-top:8px">
          <label>${esc(T('lay_shape'))}${sel('l-shape', [['', T('lay_follow')], ['circle', T('sh_circle')], ['ellipse', T('sh_ellipse')], ['roundrect', T('sh_roundrect')], ['none', T('sh_none')]], lay.shape)}</label>
          ${range('o-blur', T('lay_oblur'), 0, 0.04, 0.002, lay.outside.blur)}${range('o-dim', T('lay_odim'), 0.3, 1, 0.05, lay.outside.dim)}
          ${range('o-desat', T('lay_odesat'), 0, 1, 0.05, lay.outside.desaturate)}
          <label>${esc(T('lay_tint'))}<input type="color" id="o-tint" value="${lay.outside.tint}"></label>${range('o-tinta', T('lay_tinta'), 0, 0.8, 0.05, lay.outside.tint_alpha)}
        </div></section>
      <section><h2>${esc(T('lay_set_h'))}</h2><div class="sub">${esc(T('lay_set_sub'))}</div>
        <label class="sub" style="display:block;margin-top:8px">${esc(T('lay_bgimg'))}</label>
        <div class="field"><input type="text" id="l-bg" placeholder="${esc(T('lay_path_ph'))}" value="${esc(lay.background.image)}"><button class="btn" id="l-bg-b">${esc(T('pick_here'))}</button><label class="btn">${esc(T('upload'))}<input type="file" id="l-bg-u" accept="image/*" hidden></label></div>
        <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:10px"><button class="btn" data-add="template">+ ${esc(T('c_template'))}</button></div>
      </section>
      <section><h2>${esc(T('lay_comp_h'))}</h2><div class="sub">${esc(T('lay_comp_sub'))}</div>
        <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px">
          ${['pip', 'media', 'image', 'text'].map((t) => `<button class="btn" data-add="${t}">+ ${esc(T('c_' + t))}</button>`).join('')}
          <button class="btn" id="c-reset">${esc(T('c_reset'))}</button></div>
        <div id="l-comps" class="comps"></div>
      </section>
    </div></div>
    <div class="side-col panel" style="align-self:flex-start;position:sticky;top:12px">
      <div class="panel-h"><h2>${esc(T('lay_preview'))}</h2></div>
      <div class="panel-b">
        <div id="l-diag" class="pv"></div>
        <div id="l-pv" style="margin-top:8px"></div>
        <label class="sub" style="display:flex;align-items:center;gap:8px;margin-top:8px">${esc(T('lay_frame'))}<input type="number" id="l-frame" min="0" step="1" style="width:90px" value="${esc(lay.frame)}"></label>
        <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:10px">
          <button class="btn" id="l-preview" ${jobs.length ? '' : 'disabled'}>${esc(T('lay_preview'))}</button>
          <button class="btn btn-p" id="l-compose" ${jobs.length ? '' : 'disabled'}>${esc(T('lay_compose'))}</button></div>
        <div class="sub" id="l-msg" style="margin-top:8px"></div>
      </div>
    </div>
  </div></div>`;

  const cur = () => {   // 页面上的设置 -> 版式（示意图用）
    const L = JSON.parse(JSON.stringify(P().layout));
    if (lay.canvas) { const [w, h] = lay.canvas.split('x').map(Number); L.canvas = { width: w, height: h }; L.main.fit = h > w ? 'width' : 'height'; }
    if (lay.main) L.main.layer = lay.main;
    Object.assign(L.main, { x: lay.pos.x, y: lay.pos.y, scale: lay.pos.scale });
    if (lay.shape) L.focus.shape = lay.shape;
    if (lay.background.image) L.background = { type: 'image' };
    return L;
  };
  const diag = () => { $('#l-diag').innerHTML = layoutSVG(cur(), lay.comps, slots); };
  const drawPresets = () => {
    $('#l-presets').innerHTML = presets.map((p) => `<button class="card lay-card ${p.key === lay.preset ? 'on' : ''}" data-k="${esc(p.key)}" aria-pressed="${p.key === lay.preset}">
      <div class="thumb">${layoutSVG(p.layout, p.layout.overlays, slots).replace('width="300"', 'width="150"').replace(/height="(\d+(\.\d+)?)"/, (a, v) => `height="${v / 2}"`)}</div><b>${esc(p.title)}</b><span class="sub">${esc(p.desc)}</span></button>`).join('');
    diag();
  };
  const fmt = { blur: (v) => v.toFixed(3), pct: (v) => Math.round(v * 100) + '%', pos: (v) => Math.round(v * 100) + '%', sc: (v) => v.toFixed(2) + '×' };
  const outs = () => {
    for (const [id, obj, k, f] of [['o-blur', lay.outside, 'blur', fmt.blur], ['o-dim', lay.outside, 'dim', fmt.pct], ['o-desat', lay.outside, 'desaturate', fmt.pct],
      ['o-tinta', lay.outside, 'tint_alpha', fmt.pct], ['p-x', lay.pos, 'x', fmt.pos], ['p-y', lay.pos, 'y', fmt.pos], ['p-s', lay.pos, 'scale', fmt.sc]]) {
      obj[k] = +$('#' + id).value; $('#' + id + '-v').textContent = f(obj[k]);
    }
    diag();
  };
  const setRange = (id, v) => { $('#' + id).value = v; };

  // ---- 组件列表
  const orient = () => (cur().canvas.width >= cur().canvas.height ? 'landscape' : 'portrait');
  const drawComps = () => {
    const box = $('#l-comps');
    if (!lay.comps.length) { box.innerHTML = `<div class="sub" style="padding:8px 0">${esc(T('c_none'))}</div>`; diag(); return; }
    box.innerHTML = lay.comps.map((c, n) => {
      const g = compGeo(c, orient(), slots);
      const head = `<div class="comp-h"><b>${n + 1}. ${esc(T('c_' + c.type))}</b><button class="btn btn-danger btn-s" data-del="${n}">${esc(T('c_del'))}</button></div>`;
      let body = '';
      if (c.type === 'pip') body = `<label>${esc(T('c_layer'))}${sel('', [['screen', T('m_screen')], ['cabinet', T('m_cabinet')], ['stab', T('m_stab')]], c.layer || 'screen').replace('<select id=""', `<select data-n="${n}" data-k="layer"`)}</label>
        <label>${esc(T('c_shape'))}${sel('', [['circle', T('sh_circle')], ['roundrect', T('sh_roundrect')]], c.shape || 'circle').replace('<select id=""', `<select data-n="${n}" data-k="shape"`)}</label>
        <label class="wide">${esc(T('c_frame'))}<span class="field"><input type="text" data-n="${n}" data-k="frame" value="${esc(c.frame || '')}" placeholder="${esc(T('lay_path_ph'))}"><button class="btn" data-pick="${n}:frame">${esc(T('pick_here'))}</button></span></label>`;
      if (c.type === 'media') body = `<label class="wide">${esc(T('c_media_path'))}<span class="field"><input type="text" data-n="${n}" data-k="path" value="${esc(c.path || '')}" placeholder="${esc(T('lay_path_ph'))}"><button class="btn" data-pick="${n}:path">${esc(T('pick_here'))}</button><label class="btn">${esc(T('upload'))}<input type="file" data-up="${n}:path" hidden></label></span></label>
        <label>${esc(T('c_offset'))}<input type="number" step="0.01" data-n="${n}" data-k="offset" value="${c.offset ?? ''}" placeholder="${esc(T('c_auto'))}"></label>`;
      if (c.type === 'image' || c.type === 'template') body = `<label class="wide">${esc(T('c_img_path'))}<span class="field"><input type="text" data-n="${n}" data-k="path" value="${esc(c.path || '')}" placeholder="${esc(T('lay_path_ph'))}"><button class="btn" data-pick="${n}:path">${esc(T('pick_here'))}</button><label class="btn">${esc(T('upload'))}<input type="file" accept="image/*" data-up="${n}:path" hidden></label></span></label>`;
      if (c.type === 'text') body = `<label class="wide">${esc(T('c_textv'))}<input type="text" data-n="${n}" data-k="text" value="${esc(c.text || '')}" placeholder="${esc(T('c_text_ph'))}"></label>
        <label>${esc(T('c_color'))}<input type="color" data-n="${n}" data-k="color" value="${esc(c.color || '#ffffff')}"></label>`;
      const geo = c.type === 'template' ? '' : `<label>${esc(T('lay_px'))}<input type="range" min="0" max="1" step="0.005" data-n="${n}" data-k="x" value="${g.x}"></label>
        <label>${esc(T('lay_py'))}<input type="range" min="0" max="1" step="0.005" data-n="${n}" data-k="y" value="${g.y}"></label>
        ${c.type === 'image' ? `<label>${esc(T('c_width'))}<input type="range" min="0.03" max="1" step="0.01" data-n="${n}" data-k="width" value="${g.width}"></label>`
          : `<label>${esc(T('c_size'))}<input type="range" min="0.02" max="0.8" step="0.005" data-n="${n}" data-k="size" value="${g.size}"></label>`}`;
      return `<div class="comp">${head}<div class="form-grid">${body}${geo}</div></div>`;
    }).join('');
    diag();
  };
  $('#l-comps').oninput = (e) => {
    const el = e.target; if (el.dataset.n === undefined || !el.dataset.k) return;
    const c = lay.comps[+el.dataset.n]; const k = el.dataset.k;
    c[k] = el.type === 'range' ? +el.value : el.type === 'number' ? (el.value === '' ? null : +el.value) : el.value;
    if (k === 'x' || k === 'y' || k === 'size' || k === 'width') { const g = compGeo(c, orient(), slots); c.x = g.x; c.y = g.y; if (c.type !== 'image') c.size = g.size; }
    diag();
  };
  $('#l-comps').onchange = $('#l-comps').oninput;
  const upFile = (f, cb) => {
    const x = new XMLHttpRequest(); x.open('POST', 'api/upload?name=' + encodeURIComponent(f.name));
    $('#l-msg').textContent = T('uploading');
    x.onload = () => { try { const d = JSON.parse(x.responseText); if (x.status !== 200) throw new Error(d.error); cb(d.path); $('#l-msg').textContent = T('up_done'); } catch (e) { $('#l-msg').textContent = T('up_fail', { e: e.message }); } };
    x.onerror = () => { $('#l-msg').textContent = T('up_net'); }; x.send(f);
  };
  $('#l-comps').onclick = (e) => {
    const d = e.target.closest('[data-del]'); if (d) { lay.comps.splice(+d.dataset.del, 1); drawComps(); return; }
    const p = e.target.closest('[data-pick]'); if (p) { const [n, k] = p.dataset.pick.split(':'); openPicker((v) => { lay.comps[+n][k] = v; drawComps(); }, null, 'media'); }
  };
  $('#l-comps').addEventListener('change', (e) => { const u = e.target.dataset && e.target.dataset.up; if (!u || !e.target.files[0]) return; const [n, k] = u.split(':'); upFile(e.target.files[0], (v) => { lay.comps[+n][k] = v; drawComps(); }); });
  document.querySelectorAll('[data-add]').forEach((b) => { b.onclick = () => {
    const t = b.dataset.add; const o = orient();
    const c = { pip: { type: 'pip', layer: 'screen', shape: 'circle', x: 0.13, y: o === 'landscape' ? 0.27 : 0.14, size: o === 'landscape' ? 0.38 : 0.17, border: 0.008 },
      media: { type: 'media', slot: 'left', path: '', shape: 'roundrect', border: 0.006 }, image: { type: 'image', path: '', x: 0.86, y: 0.18, width: 0.2 },
      text: { type: 'text', text: '', color: '#ffffff', x: 0.5, y: 0.08, size: 0.05 }, template: { type: 'template', path: '' } }[t];
    if (t === 'media' && lay.comps.some((x) => x.type === 'media' && x.slot === 'left')) c.slot = 'right';
    lay.comps.push(c); drawComps(); }; });
  $('#c-reset').onclick = () => { seedComps(); drawComps(); };

  // ---- 拖动示意图上的主画面改中心
  $('#l-diag').addEventListener('pointerdown', (e) => {
    const svg = $('#l-diag svg'); if (!svg) return;
    const rect = svg.getBoundingClientRect(); svg.setPointerCapture(e.pointerId); e.preventDefault();
    const move = (ev) => { lay.pos.x = Math.min(0.9, Math.max(0.1, (ev.clientX - rect.left) / rect.width)); lay.pos.y = Math.min(0.9, Math.max(0.1, (ev.clientY - rect.top) / rect.height));
      setRange('p-x', lay.pos.x); setRange('p-y', lay.pos.y); outs(); };
    const up = () => { svg.removeEventListener('pointermove', move); svg.removeEventListener('pointerup', up); };
    svg.addEventListener('pointermove', move); svg.addEventListener('pointerup', up);
  });

  drawPresets(); outs(); drawComps();
  $('#l-presets').onclick = (e) => { const b = e.target.closest('[data-k]'); if (!b) return; lay.preset = b.dataset.k; const o = P().layout.focus.outside || {};
    Object.assign(lay.outside, { blur: o.blur ?? 0.012, dim: o.dim ?? 1, desaturate: o.desaturate ?? 0, tint_alpha: o.tint_alpha ?? 0 });
    const c = P().layout.canvas; lay.canvas = `${c.width}x${c.height}`; $('#l-canvas').value = lay.canvas;
    [['o-blur', 'blur'], ['o-dim', 'dim'], ['o-desat', 'desaturate'], ['o-tinta', 'tint_alpha']].forEach(([id, k]) => setRange(id, lay.outside[k]));
    seedComps(); outs(); drawPresets(); drawComps(); };
  $('#l-job').onchange = (e) => { lay.job = e.target.value; };
  for (const [id, k] of [['l-canvas', 'canvas'], ['l-main', 'main'], ['l-shape', 'shape']]) $('#' + id).onchange = (e) => { lay[k] = e.target.value; diag(); drawComps(); };
  ['o-blur', 'o-dim', 'o-desat', 'o-tinta', 'p-x', 'p-y', 'p-s'].forEach((id) => { $('#' + id).oninput = outs; });
  $('#p-reset').onclick = () => { Object.assign(lay.pos, { x: 0.5, y: 0.5, scale: 1 }); ['p-x', 'p-y'].forEach((id) => setRange(id, 0.5)); setRange('p-s', 1); outs(); };
  $('#o-tint').oninput = (e) => { lay.outside.tint = e.target.value; if (!lay.outside.tint_alpha) { setRange('o-tinta', 0.3); outs(); } };
  $('#l-bg').oninput = (e) => { lay.background.image = e.target.value.trim(); diag(); };
  $('#l-bg-b').onclick = () => openPicker((p) => { lay.background.image = p; $('#l-bg').value = p; diag(); }, null, 'media');
  $('#l-bg-u').onchange = (e) => e.target.files[0] && upFile(e.target.files[0], (p) => { lay.background.image = p; $('#l-bg').value = p; diag(); });
  $('#l-frame').oninput = (e) => { lay.frame = e.target.value; };
  const body = () => ({ preset: lay.preset, canvas: lay.canvas, main: lay.main, shape: lay.shape, pos: lay.pos, background: lay.background, outside: lay.outside,
    components: lay.comps.filter((c) => (c.type !== 'image' && c.type !== 'template') || c.path).map((c) => (c.type === 'media' && !c.path ? { ...c, default: 'screen' } : c)),
    frame: lay.frame === '' ? null : Math.round(+lay.frame * 29.97), tag: 'web' });
  const enc = () => encodeURIComponent(lay.job);
  $('#l-preview').onclick = async () => {
    $('#l-msg').textContent = T('lay_previewing'); $('#l-preview').disabled = true;
    try { const d = await api(`api/jobs/${enc()}/layout/preview`, body());
      $('#l-pv').innerHTML = `<img alt="${esc(T('lay_preview'))}" src="api/jobs/${enc()}/file?p=${encodeURIComponent(d.file)}&t=${d.t}" style="width:100%;border:1px solid var(--line);border-radius:4px">`; $('#l-msg').textContent = '';
    } catch (e) { $('#l-msg').textContent = e.message; }
    $('#l-preview').disabled = false;
  };
  $('#l-compose').onclick = async () => {
    try { await api(`api/jobs/${enc()}/layout/compose`, body()); } catch (e) { $('#l-msg').textContent = e.message; return; }
    $('#l-compose').disabled = true;
    const poll = async () => {
      let j; try { j = await api('api/jobs/' + enc()); } catch (e) { return; }
      const c = j.comp || {};
      if (!$('#l-msg')) return;
      if (c.state === 'running') { $('#l-msg').textContent = T('lay_composing') + (c.msg ? ' ' + c.msg : ''); setTimeout(poll, 1000); }
      else if (c.state === 'done') { $('#l-msg').innerHTML = esc(T('lay_done')) + `<a href="#/job/${enc()}">${esc(T('lay_play'))}</a>`; $('#l-compose').disabled = false; }
      else if (c.state === 'failed') { $('#l-msg').textContent = T('lay_failed') + c.msg; $('#l-compose').disabled = false; }
    };
    poll();
  };
}

async function viewEnv() {
  main.innerHTML = `<div class="wrap"><div class="head"><h1>${esc(T('nav_env'))}</h1></div><div class="panel" id="env"><div class="empty">${esc(T('loading'))}</div></div></div>`;
  INFO = await api('api/info').catch(() => INFO);
  if (!INFO) return;
  $('#env').innerHTML = `<div class="panel-b">
    <div class="kv"><span>${esc(T('version'))}</span><span>maiig ${esc(INFO.version_str || INFO.version)}${INFO.new_version ? ' → v' + esc(INFO.new_version) : ''}</span></div>
    <div class="kv"><span>${esc(T('cpu'))}</span><span>${esc(T('cores', { n: INFO.cores }))}</span></div>
    ${INFO.gpu.map((g) => `<div class="kv"><span>${esc(g.name)}</span><span style="color:${g.ok ? 'var(--ok)' : '#868e96'};white-space:normal;text-align:right">${esc(g.info)}</span></div>`).join('')}
    <div class="kv"><span>${esc(T('out_base'))}</span><span style="word-break:break-all;white-space:normal">${esc(INFO.out_base)}</span></div>
    <div class="kv"><span>${esc(T('tel_row'))}</span><span style="white-space:normal;text-align:right">${esc(telState())}
      ${INFO.telemetry && INFO.telemetry.url ? `<button class="btn" id="b-tel" style="margin-left:8px">${esc(T(INFO.telemetry.state ? 'tel_turn_off' : 'tel_turn_on'))}</button>` : ''}
      <a href="#" id="tel-what" style="margin-left:8px">${esc(T('tel_what'))}</a></span></div>
    <pre id="tel-pre" hidden style="background:var(--bg2,#fafafa);padding:8px;font-size:12px;overflow:auto">${esc((INFO.telemetry || {}).preview || '')}</pre>
    <div class="kv"><span>${esc(T('update'))}</span><span style="white-space:normal">${INFO.update.length ? esc(INFO.update.join('；')) : esc(T('up_to_date'))}</span></div>
    <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:14px">
      <button class="btn btn-p" id="b-up">${esc(T('check_update'))}</button>
      <button class="btn btn-danger" id="b-quit">${esc(T('quit'))}</button></div>
    <div class="sub" id="env-msg" style="margin-top:8px">${esc(T('quit_note'))}</div></div>`;
  $('#tel-what').onclick = (e) => { e.preventDefault(); $('#tel-pre').hidden = !$('#tel-pre').hidden; };
  if ($('#b-tel')) $('#b-tel').onclick = async () => { INFO.telemetry = await api('api/telemetry', { on: !INFO.telemetry.state }); viewEnv(); };
  $('#b-up').onclick = async () => { $('#env-msg').textContent = T('updating'); try { const d = await api('api/update', {}); $('#env-msg').textContent = d.log.join('；') + T('update_after'); } catch (e) { $('#env-msg').textContent = e.message; } };
  $('#b-quit').onclick = async () => { if (!confirm(T('confirm_quit'))) return; await api('api/shutdown', {}).catch(() => {}); document.body.innerHTML = `<div class="empty" style="margin-top:20vh"><b>${esc(T('quitted'))}</b><div>${esc(T('quitted_sub'))}</div></div>`; };
}
function telState() {
  const t = INFO.telemetry || {};
  if (!t.url) return T('tel_off') + ' ' + T('tel_nourl');
  return t.state ? T('tel_on') : (t.state === false ? T('tel_off') : T('tel_unset'));
}
function telBanner() {
  const t = INFO && INFO.telemetry;
  if (!t || !t.ask || document.getElementById('tel-banner')) return;
  const d = document.createElement('div');
  d.id = 'tel-banner'; d.className = 'panel';
  d.style.cssText = 'position:fixed;right:18px;bottom:18px;max-width:420px;z-index:50;box-shadow:0 4px 18px rgba(0,0,0,.12)';
  d.innerHTML = `<div class="panel-b"><b>${esc(T('tel_title'))}</b><div class="sub" style="margin:6px 0 10px">${esc(T('tel_body'))}</div>
    <pre id="tb-pre" hidden style="font-size:11px;max-height:180px;overflow:auto">${esc(t.preview || '')}</pre>
    <div style="display:flex;gap:8px;align-items:center"><button class="btn btn-p" id="tb-yes">${esc(T('tel_yes'))}</button>
    <button class="btn" id="tb-no">${esc(T('tel_no'))}</button><a href="#" id="tb-what" style="margin-left:auto">${esc(T('tel_what'))}</a></div></div>`;
  document.body.appendChild(d);
  const done = async (on) => { INFO.telemetry = await api('api/telemetry', { on }).catch(() => INFO.telemetry); d.innerHTML = on ? `<div class="panel-b">${esc(T('tel_thanks'))}</div>` : ''; setTimeout(() => d.remove(), on ? 3000 : 0); };
  $('#tb-yes').onclick = () => done(true);
  $('#tb-no').onclick = () => done(false);
  $('#tb-what').onclick = (e) => { e.preventDefault(); $('#tb-pre').hidden = !$('#tb-pre').hidden; };
}
function viewHelp() {
  main.innerHTML = `<div class="wrap"><div class="head"><h1>${esc(T('nav_help'))}</h1></div><div class="panel"><div class="panel-b" style="max-width:760px">${T('help_html')}
  <p class="sub"><a href="https://github.com/uesrbai/maimai-ideal-guide" target="_blank" rel="noopener">github.com/uesrbai/maimai-ideal-guide</a> · AGPL-3.0</p></div></div></div>`;
}

// ---------------------------------------------------------------- 启动
(async () => {
  try {
    INFO = await api('api/info');
    if (!localStorage.getItem('maiig_lang') && INFO.lang) LANG = INFO.lang;      // 第一次：跟服务器（系统 / 设置）的语言
    else if (INFO.lang !== LANG) api('api/lang', { lang: LANG }).catch(() => {});
    $('#chip-ver').textContent = INFO.version_str || ('v' + INFO.version);
    if (INFO.update && INFO.update.length) { const b = $('#btn-update'); b.hidden = false; b.title = INFO.update.join('；'); b.dataset.newv = INFO.new_version || ''; b.onclick = () => { location.hash = '#/env'; }; }
    if (INFO.repo) $('#repo').href = INFO.repo;
    const ok = (INFO.gpu || []).some((g) => /kpnet|关键点模型|keypoint/i.test(g.name) && g.ok);
    $('#chip-route').dataset.t = ok ? 'route_model' : 'route_cpu';
  } catch (e) {}
  if (location.search.includes('token=')) history.replaceState(null, '', location.pathname + location.hash);
  applyStatic();
  route();
  telBanner();
})();
