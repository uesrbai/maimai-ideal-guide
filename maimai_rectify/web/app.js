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
          <div class="drop" id="drop" style="margin-top:10px">${esc(T('drop'))} <label style="color:var(--blue);cursor:pointer;text-decoration:underline">${esc(T('drop_pick'))}<input type="file" id="file" accept="video/*,.mov,.qt" hidden></label><div class="sub" id="upmsg"></div></div>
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
async function openPicker(cb, dir) {
  const dlg = $('#picker');
  try {
    const d = await api('api/browse?dir=' + encodeURIComponent(dir || (form.video ? form.video.replace(/[\\/][^\\/]*$/, '') : (INFO && INFO.home) || '')));
    $('#picker-title').textContent = T('pick_title'); dlg.querySelector('[data-close]').textContent = T('close');
    $('#picker-path').textContent = d.dir;
    const items = [];
    if (d.parent) items.push(`<button data-dir="${esc(d.parent)}">⬆ ${esc(T('up'))}</button>`);
    (d.roots || []).forEach((r) => items.push(`<button data-dir="${esc(r)}">💽 ${esc(r)}</button>`));
    d.dirs.forEach((n) => items.push(`<button data-dir="${esc(join(d.dir, n))}">📁 ${esc(n)}</button>`));
    d.files.forEach((f) => items.push(`<button data-file="${esc(join(d.dir, f.name))}">🎞 ${esc(f.name)} <span class="sub">${fmtSize(f.size)}</span></button>`));
    $('#picker-list').innerHTML = items.join('') || `<div class="empty">${esc(T('no_video_here'))}</div>`;
    $('#picker-list').onclick = (e) => { const b = e.target.closest('button'); if (!b) return; if (b.dataset.dir) openPicker(cb, b.dataset.dir); else { dlg.close(); cb(b.dataset.file); } };
    dlg.querySelector('[data-close]').onclick = () => dlg.close();
    if (!dlg.open) dlg.showModal();
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- 我的视频
async function viewJobs() {
  main.innerHTML = `<div class="wrap"><div class="head"><h1>${esc(T('my_videos'))}</h1><a class="btn btn-p" href="#/new">${esc(T('new_job'))}</a></div><div class="panel list" id="jl"><div class="empty">${esc(T('loading'))}</div></div></div>`;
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
  pollTimer = setInterval(draw, 3000);
}

// ---------------------------------------------------------------- 一个任务
async function viewJob(id) {
  main.innerHTML = `<div class="wrap"><div class="empty">${esc(T('loading'))}</div></div>`;
  let showLog = false, cur = null, built = false;
  const enc = encodeURIComponent(id);
  const draw = async () => {
    let j; try { j = await api('api/jobs/' + enc + '?log=300'); } catch (e) { main.innerHTML = `<div class="wrap"><div class="panel empty">${esc(e.message)}</div></div>`; return; }
    const [t, c] = STATE()[j.state] || [j.state, 'b-wait'];
    const pct = j.steps_all ? Math.round(100 * j.steps_done / j.steps_all) : 0;
    const active = j.state === 'running' || j.state === 'queued';
    if (!built) {
      main.innerHTML = `<div class="wrap">
        <div class="head"><h1 style="word-break:break-all">${esc(j.video || j.id)}</h1>
          <div style="display:flex;flex-wrap:wrap;gap:8px">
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
            <div class="panel" id="j-res"></div>
            <div class="panel"><div class="panel-h"><h2>${esc(T('help_improve'))}</h2></div><div class="panel-b" style="display:flex;flex-direction:column;gap:8px">
              <button class="btn" id="b-pack">${esc(T('pack'))}</button>
              <button class="btn" id="b-contrib">${esc(T('contrib'))}</button><div class="sub" id="j-pk"></div></div></div>
          </div>
        </div>
        <div class="panel"><div class="panel-h"><h2>${esc(T('log'))}</h2><button class="btn" id="b-log">${esc(T('expand'))}</button></div><pre class="log" id="j-log" hidden></pre></div>
      </div>`;
      $('#b-stop').onclick = async () => { if (!confirm(T('confirm_stop'))) return; try { await api(`api/jobs/${enc}/stop`, {}); draw(); } catch (e) { toast(e.message); } };
      $('#b-restart').onclick = async () => { try { await api(`api/jobs/${enc}/restart`, {}); toast(T('queued_msg')); draw(); } catch (e) { toast(e.message); } };
      $('#b-open').onclick = async () => { try { await api(`api/jobs/${enc}/open`, {}); } catch (e) { toast(e.message); } };
      $('#b-log').onclick = () => { showLog = !showLog; $('#j-log').hidden = !showLog; $('#b-log').textContent = showLog ? T('collapse') : T('expand'); };
      const pk = (act, name) => async () => {
        $('#j-pk').textContent = T('making', { x: T(name) });
        try {
          const d = await api(`api/jobs/${enc}/${act}`, {});
          $('#j-pk').innerHTML = esc(T('made')) + `<a href="api/jobs/${enc}/file?p=${encodeURIComponent(d.file)}">${esc(T('download'))} ${esc(d.file)}</a>` +
            (act === 'contribute' ? esc(T('contrib_next')) + `<a href="https://github.com/uesrbai/maimai-ideal-guide/issues/new?template=contribution.yml" target="_blank" rel="noopener">${esc(T('open_submit'))}</a>）` : '');
        } catch (e) { $('#j-pk').textContent = e.message; }
      };
      $('#b-pack').onclick = pk('pack', 'pack_name'); $('#b-contrib').onclick = pk('contribute', 'contrib_name');
      built = true;
    }
    $('#j-head').innerHTML = `<span class="badge ${c}">${esc(t)}</span> ` + esc(T('progress_head', { a: j.steps_done, b: j.steps_all, p: pct }));
    $('#j-total').textContent = j.total || '';
    $('#j-bar').style.width = pct + '%'; $('#j-bar').parentElement.setAttribute('aria-valuenow', pct);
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
    else if (!pollTimer) pollTimer = setInterval(draw, 1500);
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
function viewLayout() {
  main.innerHTML = `<div class="wrap"><div class="head"><h1>${esc(T('nav_layout'))}</h1></div><div class="panel empty"><b>${esc(T('layout_todo'))}</b><div>${esc(T('layout_todo_sub'))}</div></div></div>`;
}
async function viewEnv() {
  main.innerHTML = `<div class="wrap"><div class="head"><h1>${esc(T('nav_env'))}</h1></div><div class="panel" id="env"><div class="empty">${esc(T('loading'))}</div></div></div>`;
  INFO = await api('api/info').catch(() => INFO);
  if (!INFO) return;
  $('#env').innerHTML = `<div class="panel-b">
    <div class="kv"><span>${esc(T('version'))}</span><span>maiig ${esc(INFO.version)}</span></div>
    <div class="kv"><span>${esc(T('cpu'))}</span><span>${esc(T('cores', { n: INFO.cores }))}</span></div>
    ${INFO.gpu.map((g) => `<div class="kv"><span>${esc(g.name)}</span><span style="color:${g.ok ? 'var(--ok)' : '#868e96'};white-space:normal;text-align:right">${esc(g.info)}</span></div>`).join('')}
    <div class="kv"><span>${esc(T('out_base'))}</span><span style="word-break:break-all;white-space:normal">${esc(INFO.out_base)}</span></div>
    <div class="kv"><span>${esc(T('update'))}</span><span style="white-space:normal">${INFO.update.length ? esc(INFO.update.join('；')) : esc(T('up_to_date'))}</span></div>
    <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:14px">
      <button class="btn btn-p" id="b-up">${esc(T('check_update'))}</button>
      <button class="btn btn-danger" id="b-quit">${esc(T('quit'))}</button></div>
    <div class="sub" id="env-msg" style="margin-top:8px">${esc(T('quit_note'))}</div></div>`;
  $('#b-up').onclick = async () => { $('#env-msg').textContent = T('updating'); try { const d = await api('api/update', {}); $('#env-msg').textContent = d.log.join('；') + T('update_after'); } catch (e) { $('#env-msg').textContent = e.message; } };
  $('#b-quit').onclick = async () => { if (!confirm(T('confirm_quit'))) return; await api('api/shutdown', {}).catch(() => {}); document.body.innerHTML = `<div class="empty" style="margin-top:20vh"><b>${esc(T('quitted'))}</b><div>${esc(T('quitted_sub'))}</div></div>`; };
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
    if (INFO.update && INFO.update.length) { const b = $('#btn-update'); b.hidden = false; b.title = INFO.update.join('；'); b.onclick = () => { location.hash = '#/env'; }; }
    if (INFO.repo) $('#repo').href = INFO.repo;
    const ok = (INFO.gpu || []).some((g) => /kpnet|关键点模型|keypoint/i.test(g.name) && g.ok);
    $('#chip-route').dataset.t = ok ? 'route_model' : 'route_cpu';
  } catch (e) {}
  if (location.search.includes('token=')) history.replaceState(null, '', location.pathname + location.hash);
  applyStatic();
  route();
})();
