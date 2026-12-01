/* 光谱后处理 · 前端
   只做三件事：请求快照、按快照渲染、把用户动作发回去。
   这里不算任何数值——峰位/σ/χ² 全来自服务端产物，避免第二套口径。 */

(() => {
  'use strict';

  const TOKEN = window.__UI_TOKEN__;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

  const S = {
    snap: null, sel: null, objIdx: 0, rowIdx: null, tab: 'plot',
    csvPath: null, csv: null, checked: new Set(), known: new Set(),
    timer: null, viewSeq: 0, viewSig: '', browseDir: null, fileInfo: null,
    rowCache: null,
    tab0: new URLSearchParams(location.search).get('tab') || null,
    pane: 'out',          // 底部抽屉：out / log / prob
    issues: [],           // 问题页签的条目（renderProblems 生成，点击时按下标查）
    logEntries: null,     // /api/log 的缓存：只在日志页签打开时才去要
    drawerH: 0,
  };

  // ------------------------------------------------------------------ 工具

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const icon = (name, cls = '') =>
    `<svg class="i ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" ` +
    `stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">` +
    `${(window.ICONS || {})[name] || ''}</svg>`;

  function paintIcons(root = document) {
    $$('[data-icon]', root).forEach((el) => { el.innerHTML = icon(el.dataset.icon); });
  }

  function fmtSize(n) {
    if (!n && n !== 0) return '';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1048576).toFixed(1) + ' MB';
  }

  function fmtNum(v, digits = 4) {
    const f = Number(v);
    if (!isFinite(f)) return String(v == null ? '' : v);
    if (f !== 0 && (Math.abs(f) < 1e-3 || Math.abs(f) >= 1e5)) return f.toExponential(2);
    return String(Number(f.toFixed(digits)));
  }

  function toast(text, level = '') {
    const el = document.createElement('div');
    el.className = 'toast ' + level;
    el.innerHTML = `${icon(level === 'err' ? 'circle-alert' : level === 'ok' ? 'circle-check' : 'scan-line')}` +
      `<span>${esc(text)}</span>`;
    $('#toasts').appendChild(el);
    setTimeout(() => el.remove(), 3600);
  }

  async function api(url, opt = {}) {
    const headers = Object.assign({ 'X-Token': TOKEN }, opt.headers || {});
    if (opt.body) headers['Content-Type'] = 'application/json';
    const r = await fetch(url, Object.assign({}, opt, { headers }));
    const ct = r.headers.get('content-type') || '';
    const data = ct.indexOf('json') >= 0 ? await r.json() : await r.text();
    if (!r.ok) {
      const msg = (data && data.error) ? data.error : ('HTTP ' + r.status);
      const err = new Error(msg);
      err.status = r.status;
      throw err;
    }
    return data;
  }

  const post = (url, body) => api(url, { method: 'POST', body: JSON.stringify(body || {}) });
  const q = (o) => Object.keys(o).map((k) => k + '=' + encodeURIComponent(o[k])).join('&');

  function patch(el, html) {
    if (!el) return false;
    if (el.__html === html) return false;
    el.innerHTML = html;
    el.__html = html;
    return true;
  }

  // ------------------------------------------------------------------ 主题

  const THEMES = ['auto', 'light', 'dark'];

  function applyTheme(t, remember = true) {
    document.documentElement.dataset.theme = t;
    if (remember) localStorage.setItem('spectra.theme', t);
    const dark = t === 'dark' || (t === 'auto' && matchMedia('(prefers-color-scheme: dark)').matches);
    $('#theme').innerHTML = icon(dark ? 'sun' : 'moon');
  }

  // ------------------------------------------------------------------ 渲染

  function render(snap) {
    S.snap = snap;

    // 勾选集合跟着文件清单走：新加进来的默认勾上，已移除的清掉
    const alive = new Set(snap.paths.map((p) => p.path));
    snap.paths.forEach((p) => { if (!S.known.has(p.path)) S.checked.add(p.path); });
    Array.from(S.checked).forEach((p) => { if (!alive.has(p)) S.checked.delete(p); });
    S.known = alive;
    if (S.sel && !alive.has(S.sel)) { S.sel = null; S.fileInfo = null; }

    // 跑完自动落到第一条结果：打开就能看到图，少一次点击
    if (snap.run && !snap.busy && S.rowIdx === null && !S.sel
        && (snap.run.rows || []).length) {
      S.rowIdx = 0;
      S.viewSig = '';
    }

    // 深链：?tab=table / ?tab=diag 直接落到对应视图（也给无头截图用）
    if (S.tab0 && snap.run && S.rowIdx != null) {
      if (['plot', 'table', 'diag'].indexOf(S.tab0) >= 0) S.tab = S.tab0;
      S.tab0 = null;
      S.viewSig = '';
    }

    fillCatalogs(snap);
    renderFiles(snap);
    renderJob(snap);
    renderResult(snap);
    renderProblems(snap);
    if (S.pane === 'log') refreshLog(false);
    renderView(snap);
  }

  // 选项文字一律用后端下发的中文 label；`name` 只进 value，不进眼睛。
  // 后端没有 label 的（老快照/新配方漏登记）才退回 id，并保持 title 可读。
  let LABELS = {};

  function labelOf(name) {
    return LABELS[name] || name;
  }

  function fillCatalogs(snap) {
    const rec = $('#recipe');
    const sty = $('#style');
    LABELS = {};
    snap.recipes.concat(snap.styles).forEach((x) => {
      LABELS[x.name] = x.label || x.name;
    });
    const rnames = snap.recipes.map((r) => r.name).join(',');
    if (rec.dataset.sig !== rnames) {
      const keep = rec.value;
      rec.innerHTML = snap.recipes.map((r) =>
        `<option value="${esc(r.name)}" title="${esc(r.description || r.steps.join(' → '))}">` +
        `${esc(r.label || r.name)}</option>`).join('');
      rec.dataset.sig = rnames;
      rec.value = snap.recipes.some((r) => r.name === keep) ? keep : (snap.defaults.recipe || 'standard_single');
    }
    const snames = snap.styles.map((s) => s.name).join(',');
    if (sty.dataset.sig !== snames) {
      const keep = sty.value;
      sty.innerHTML = snap.styles.map((s) =>
        `<option value="${esc(s.name)}" title="${esc(s.description || '')}">` +
        `${esc(s.label || s.name)}</option>`).join('');
      sty.dataset.sig = snames;
      sty.value = snap.styles.some((s) => s.name === keep) ? keep : (snap.defaults.style || 'nature_1col');
    }
    $('#ver').textContent = 'v' + snap.version;
  }

  function renderFiles(snap) {
    $('#fcount').textContent = snap.paths.length;
    const dot = (p) => p.state === 'error' ? 'err' : p.state === 'ready' ? 'ok'
      : p.state === 'ran' ? 'acc' : '';
    const meta = (p) => {
      if (p.state === 'error') return '解析失败';
      if (p.state === 'ready') return p.n_obj + ' 条谱';
      if (p.state === 'ran') return '已运行';
      return '未导入';
    };
    const html = snap.paths.length ? snap.paths.map((p) => `
      <div class="row ${p.path === S.sel ? 'on' : ''}" data-path="${encodeURIComponent(p.path)}"
           title="${esc(p.path)}">
        <input type="checkbox" ${S.checked.has(p.path) ? 'checked' : ''} aria-label="选择">
        <span class="dot ${dot(p)}"></span>
        <span class="name">${esc(p.name)}</span>
        <span class="meta">${esc(meta(p))}</span>
      </div>`).join('') : `
      <div class="empty" style="min-height:180px">
        ${icon('file-text')}
        <b>还没有文件</b>
        <p>点下面的「打开…」用系统对话框选文件，或按 <kbd>Alt</kbd>+<kbd>P</kbd> 粘贴路径。</p>
      </div>`;
    if (patch($('#files'), html)) {
      $$('#files input[type=checkbox]').forEach((cb) => {
        cb.onchange = (e) => {
          const row = e.target.closest('.row');
          const p = decodeURIComponent(row.dataset.path);
          if (e.target.checked) S.checked.add(p); else S.checked.delete(p);
          renderJob(S.snap);
        };
      });
    }
  }

  function renderJob(snap) {
    const job = snap.job || {};
    const running = snap.busy;
    const n = S.checked.size;
    $('#run').disabled = running || n === 0;
    $('#run-label').textContent = running ? '运行中' : (n ? `运行 ${n} 个` : '运行');
    $('#cancel').hidden = !running;
    $('#cancel').disabled = !!job.stopping;
    $('#recipe').disabled = running;
    $('#style').disabled = running;
    $('#workers').disabled = running;

    const bar = $('#progress');
    if (running) {
      bar.hidden = false;
      const total = job.total || 0;
      const done = job.done || 0;
      bar.classList.toggle('indet', done === 0);
      bar.firstElementChild.style.width = total ? Math.round(done / total * 100) + '%' : '0';
    } else {
      bar.hidden = true;
      bar.classList.remove('indet');
    }

    const jt = $('#job');
    if (running) {
      jt.textContent = job.stopping ? '正在停止…'
        : (job.total ? `${job.done}/${job.total}` : '运行中');
    } else if (job.phase === 'done') {
      jt.textContent = '完成 ' + (job.elapsed_s != null ? job.elapsed_s + 's' : '');
    } else if (job.phase === 'cancelled') {
      jt.textContent = '已中止';
    } else if (job.phase === 'failed') {
      jt.textContent = '失败';
    } else {
      jt.textContent = '—';
    }
    jt.hidden = (jt.textContent === '—');    // 空闲时不要留一个孤零零的破折号

    const last = snap.log && snap.log.length ? snap.log[snap.log.length - 1] : null;
    const ll = $('#logline');
    ll.textContent = last ? (last.t + '  ' + last.text) : '还没有运行记录';
    ll.className = 'logline ' + (last ? last.level : '');
  }

  const STATUS = {
    ok: ['ok', '已产出'], skipped: ['ok', '已存在'], duplicate: ['', '重复'],
    unsupported: ['warn', '仅存档'], blocked: ['warn', '被拦下'],
    failed: ['err', '失败'], cancelled: ['warn', '已中止'], pending: ['', '未开始'],
  };

  function renderResult(snap) {
    const run = snap.run;
    if (!run) {
      patch($('#summary'), '');
      patch($('#ledger'), `
        <div class="empty">
          ${icon('table-2')}
          <b>还没有结果</b>
          <p>勾选文件、选好分析类型，点右上角「运行」。</p>
        </div>`);
      return;
    }
    const sm = run.summary || {};
    const order = ['ok', 'skipped', 'duplicate', 'unsupported', 'blocked', 'failed'];
    const chips = order.filter((k) => sm[k]).map((k) =>
      `<span class="chip"><span class="dot ${STATUS[k][0]}"></span>${STATUS[k][1]} <b>${sm[k]}</b></span>`);
    if (sm.objects && sm.objects !== sm.total) {
      chips.push(`<span class="chip">谱数 <b>${sm.objects}</b></span>`);
    }
    chips.push(`<span class="chip">${esc(labelOf(run.recipe))} <b>${run.elapsed_s}s</b></span>`);
    patch($('#summary'), chips.join(''));

    const html = run.rows.length ? run.rows.map((r, i) => {
      const st = STATUS[r.status] || ['', r.status];
      return `<div class="row ${i === S.rowIdx ? 'on' : ''}" data-i="${i}"
                   title="${esc(r.message || r.path)}">
        <span class="dot ${st[0]}"></span>
        <span class="name">${esc(r.name)}${r.label ? ` <span class="badge plain">${esc(r.label)}</span>` : ''}</span>
        <span class="meta">${r.n_out ? r.n_out + ' 产物' : esc(st[1])}</span>
      </div>`;
    }).join('') : `<div class="empty" style="min-height:160px">${icon('circle-alert')}<b>没有结果行</b></div>`;
    patch($('#ledger'), html);
  }

  // ------------------------------------------------------------------ 底部抽屉

  const PANES = ['out', 'log', 'prob'];

  function openDrawer() {
    if ($('#drawer').classList.contains('collapsed')) toggleDrawer(false);
  }

  function toggleDrawer(force) {
    const d = $('#drawer');
    const now = d.classList.contains('collapsed');
    const want = (force == null) ? !now : !!force;
    d.classList.toggle('collapsed', want);
    try { localStorage.setItem('spectra.drawer', want ? '0' : '1'); } catch (e) { /* 隐私模式 */ }
  }

  function setPane(name) {
    if (PANES.indexOf(name) < 0) return;
    S.pane = name;
    $$('.drawer-head .seg button').forEach((b) => {
      b.classList.toggle('on', b.dataset.pane === name);
    });
    PANES.forEach((p) => { const el = $('#dpane-' + p); if (el) el.hidden = (p !== name); });
    if (name === 'log') refreshLog(true);
    if (name === 'prob') renderProblems(S.snap);
  }

  async function refreshLog(force) {
    if (!force && S.logEntries) return;
    try {
      const d = await api('/api/log');
      S.logEntries = d.entries || [];
    } catch (e) {
      S.logEntries = [];
    }
    renderLog();
  }

  function renderLog() {
    const box = $('#logbody');
    const sc = $('#dpane-log');
    if (!box) return;
    const es = S.logEntries || [];
    if (!es.length) {
      patch(box, `<div class="empty" style="min-height:110px">${icon('scan-line')}<b>还没有日志</b></div>`);
      return;
    }
    const atBottom = sc ? (sc.scrollHeight - sc.scrollTop - sc.clientHeight < 24) : true;
    const html = es.map((e) => `<div class="ln ${esc(e.level || '')}">` +
      `<span class="t">${esc(e.t)}</span><span class="txt">${esc(e.text)}</span></div>`).join('');
    if (patch(box, html) && atBottom && sc) sc.scrollTop = sc.scrollHeight;
  }

  // 「问题」= 失败/被拦下的结果行 + 解析不了的文件 + **本次运行以来**的
  // err/warn 日志。这三样以前散在三个地方：账本里得逐条翻、坏文件只在左侧
  // 一个红点、日志得往下滚。桌面程序该有一个"哪里不对"的单一出口。
  //
  // 日志要按时间截断：会话日志留 200 条，十分钟前加文件失败留下的"路径不存在"
  // 会一直挂着。徽标是"有没有事"的信号，按旧日志亮红点等于误报——而误报几次
  // 之后，用户就不看这个数字了。
  function collectIssues(snap) {
    const out = [];
    const seen = new Set();
    const add = (o) => {
      const k = (o.name || '') + '|' + (o.code || '') + '|' + (o.msg || '');
      if (seen.has(k)) return;
      seen.add(k);
      out.push(o);
    };
    const job = (snap && snap.job) || {};
    const cutoff = job.started || 0;
    ((snap && snap.run && snap.run.rows) || []).forEach((r, i) => {
      if (['failed', 'blocked', 'unsupported'].indexOf(r.status) < 0) return;
      add({
        level: r.status === 'failed' ? 'err' : 'warn',
        name: r.name + (r.label ? ' · ' + r.label : ''),
        code: r.status, msg: r.message || '', row: i,
      });
    });
    ((snap && snap.paths) || []).forEach((p) => {
      if (p.state !== 'error') return;
      add({ level: 'err', name: p.name, code: 'parse',
        msg: p.error || '解析失败', path: p.path });
    });
    ((snap && snap.log) || []).forEach((l) => {
      if (l.level !== 'err' && l.level !== 'warn') return;
      if (cutoff && (l.ts || 0) < cutoff) return;
      add({ level: l.level, name: '', code: l.level,
        msg: l.t + '  ' + l.text, log: true });
    });
    return out;
  }

  function renderProblems(snap) {
    const list = collectIssues(snap);
    S.issues = list;
    const pill = $('#n-prob');
    if (pill) {
      pill.hidden = !list.length;
      pill.textContent = list.length;
    }
    const box = $('#problems');
    if (!box || S.pane !== 'prob') return;
    if (!list.length) {
      patch(box, `<div class="empty">${icon('circle-check')}<b>没有问题</b>` +
        `<p>失败的文件、被拦下的任务、日志里的警告都会出现在这里。</p></div>`);
      return;
    }
    patch(box, list.map((o, i) => `
      <div class="pb ${o.level}" data-i="${i}" title="点一下跳到对应位置">
        <span class="dot ${o.level === 'err' ? 'err' : 'warn'}"></span>
        <div class="txt"><b>${esc(o.name || '运行日志')}</b><span>${esc(o.msg)}</span></div>
        <span class="code">${esc(o.code)}</span>
      </div>`).join(''));
  }

  function bindGrip() {
    // 抽屉高度可拖。固定高度在"日志很长"和"只有一张图"之间永远选不对，
    // 而拖动是桌面面板最不需要解释的交互。
    const grip = $('#drawer-grip');
    if (!grip) return;
    let drag = false, y0 = 0, h0 = 0;
    grip.addEventListener('mousedown', (e) => {
      if ($('#drawer').classList.contains('collapsed')) return;
      drag = true;
      y0 = e.clientY;
      h0 = $('#drawer').getBoundingClientRect().height;
      document.body.style.cursor = 'ns-resize';
      document.body.style.userSelect = 'none';
      e.preventDefault();
    });
    window.addEventListener('mousemove', (e) => {
      if (!drag) return;
      const h = Math.max(96, Math.min(window.innerHeight - 240, h0 - (e.clientY - y0)));
      S.drawerH = h;
      document.documentElement.style.setProperty('--drawer-h', h + 'px');
    });
    window.addEventListener('mouseup', () => {
      if (!drag) return;
      drag = false;
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
      try { localStorage.setItem('spectra.drawerH', String(Math.round(S.drawerH))); } catch (e) { /* 忽略 */ }
    });
  }

  // ------------------------------------------------------------------ 中间视图

  function renderView(snap) {
    const run = snap.run;
    const sig = [S.sel, S.objIdx, S.rowIdx, S.tab, S.csvPath, run ? run.elapsed_s : '',
      snap.busy].join('|');
    if (sig === S.viewSig) return;
    S.viewSig = sig;

    if (S.rowIdx != null && run && run.rows[S.rowIdx]) return renderRow(S.rowIdx, run);
    if (S.sel) return renderFile(S.sel);
    return renderEmpty();
  }

  function renderEmpty() {
    $('#view-head').innerHTML = `<div class="t"><b>预览</b><span>选左侧文件，或直接运行</span></div>`;
    $('#view').innerHTML = `
      <div class="empty">
        ${icon('image')}
        <b>这里显示谱图</b>
        <p>左侧点一个文件看原始数据（带 ±1σ 带）；运行后在底部「输出」里点结果行，看图、看峰表、看诊断。</p>
      </div>`;
  }

  function head(title, sub, chips) {
    $('#view-head').innerHTML = `
      <div class="t"><b>${esc(title)}</b><span>${esc(sub || '')}</span></div>
      <div class="chips">${chips || ''}</div>`;
  }

  async function renderFile(path) {
    const name = path.split(/[\\/]/).pop();
    head(name, path, `<span class="badge">原始数据</span>`);
    $('#view').innerHTML = `<div class="figure"><div class="loading">${icon('loader-circle')}读取中…</div></div>`;

    const stamp = ++S.viewSeq;
    let info;
    try {
      info = await api('/api/objects?' + q({ path }));
    } catch (e) {
      if (stamp !== S.viewSeq) return;
      $('#view').innerHTML = `<div class="empty">${icon('circle-alert')}<b>打不开这个文件</b><p>${esc(e.message)}</p></div>`;
      return;
    }
    if (stamp !== S.viewSeq) return;
    S.fileInfo = info;
    if (S.objIdx >= info.count) S.objIdx = 0;

    const chips = [];
    if (info.count) {
      const o = info.objects[S.objIdx];
      chips.push(`<span class="badge">${esc(o.fidelity)}</span>`);
      chips.push(`<span class="badge">σ ${esc(o.sigma_origin || '-')}</span>`);
      if (o.n) chips.push(`<span class="badge">${o.n} 点</span>`);
    }
    head(name, path, chips.join(''));

    if (info.error) {
      $('#view').innerHTML = `<div class="empty">${icon('circle-alert')}<b>解析失败</b><p>${esc(info.error)}</p></div>`;
      return;
    }
    if (!info.count) {
      $('#view').innerHTML = `<div class="empty">${icon('file-text')}<b>没有解析出谱</b><p>这个文件被登记为仅存档（F4）。补模板后可重新解析。</p></div>`;
      return;
    }

    const objChips = info.count > 1 ? `<div class="objs">${info.objects.map((o, i) =>
      `<button data-i="${i}" class="${i === S.objIdx ? 'on' : ''}" title="第 ${i + 1} 条谱">` +
      `${esc(o.label || ('列 ' + (i + 1)))}</button>`).join('')}</div>` : '';
    const o = info.objects[S.objIdx];
    const kv = `
      <dl class="kv">
        <div><dt>轴</dt><dd>${esc(o.axis || '?')}${o.axis_unit ? ' / ' + esc(o.axis_unit) : ''}</dd></div>
        <div><dt>范围</dt><dd>${fmtNum(o.xmin)} – ${fmtNum(o.xmax)}</dd></div>
        <div><dt>步长</dt><dd>${o.step != null ? fmtNum(o.step) + ' / 点' : '不等距'}</dd></div>
        <div><dt>点数</dt><dd>${o.n}</dd></div>
        <div><dt>保真度</dt><dd>${esc(o.fidelity)}（σ=${esc(o.sigma_origin || '-')}）</dd></div>
        <div><dt>诊断</dt><dd>${o.diagnostics.length ? o.diagnostics.map((d) => d.code).join('、') : '无'}</dd></div>
      </dl>`;
    const src = '/api/preview?' + q({ path, i: S.objIdx, style: $('#style').value, t: TOKEN });
    $('#view').innerHTML = objChips + `
      <div class="figure"><img src="${esc(src)}" alt="谱图预览"></div>
      ${kv}
      <div class="note">这是<b>原始数据</b>预览（未套配方，只画 ±1σ 带）；要得到处理后的图，勾选文件后点运行。</div>`;

    $$('#view .objs button').forEach((b) => {
      b.onclick = () => { S.objIdx = Number(b.dataset.i); S.viewSig = ''; renderView(S.snap); };
    });
    bindImgFallback();
  }

  function bindImgFallback() {
    $$('.figure img').forEach((img) => {
      img.addEventListener('error', () => {
        const box = img.closest('.figure');
        if (!box) return;
        box.innerHTML = `<div class="loading">${icon('circle-alert')}图没能生成（可能是缺 matplotlib，或数据不足）</div>`;
      });
    });
  }

  async function renderRow(i, run) {
    const meta = run.rows[i];
    if (!meta) return renderEmpty();
    const st = STATUS[meta.status] || ['', meta.status];
    head(meta.name + (meta.label ? ' · ' + meta.label : ''), meta.message || '',
      `<span class="badge ${st[0]}">${esc(st[1])}</span>` +
      (meta.fidelity ? `<span class="badge">${esc(meta.fidelity)}</span>` : '') +
      `<span class="badge plain" title="${esc(run.recipe)}">${esc(labelOf(run.recipe))}</span>`);

    const tabs = `<div class="seg">
        <button data-tab="plot" class="${S.tab === 'plot' ? 'on' : ''}">图</button>
        <button data-tab="table" class="${S.tab === 'table' ? 'on' : ''}">表</button>
        <button data-tab="diag" class="${S.tab === 'diag' ? 'on' : ''}">诊断</button>
      </div><div id="rowbody"></div>`;
    $('#view').innerHTML = tabs;
    $$('#view .seg button').forEach((b) => {
      b.onclick = () => {
        S.tab = b.dataset.tab;
        S.viewSig = '';
        if (S.tab === 'table') { S.csvPath = null; S.csv = null; }
        renderView(S.snap);
      };
    });
    $('#rowbody').innerHTML = `<div class="loading" style="padding:20px;color:var(--muted)">读取产物…</div>`;

    const stamp = ++S.viewSeq;
    const key = (run.elapsed_s || 0) + '#' + i;
    let row = (S.rowCache && S.rowCache.key === key) ? S.rowCache.row : null;
    if (!row) {
      try {
        row = await api('/api/row?' + q({ i }));
        S.rowCache = { key, row };
      } catch (e) {
        if (stamp === S.viewSeq) {
          $('#rowbody').innerHTML = `<div class="empty">${icon('circle-alert')}<b>读不到这一行</b><p>${esc(e.message)}</p></div>`;
        }
        return;
      }
    }
    if (stamp !== S.viewSeq) return;

    const outs = row.outputs || [];
    if (S.tab === 'plot') {
      $('#rowbody').innerHTML = meta.png
        ? `<div class="figure"><img src="${esc('/file?' + q({ p: meta.png, t: TOKEN }))}" alt="结果图"></div>`
        : `<div class="empty">${icon('image')}<b>这次没有出图</b><p>可能是运行参数关了出图，或产物已被移动。</p></div>`;
    } else if (S.tab === 'table') {
      $('#rowbody').innerHTML = `<div id="csvbox"><div class="loading">${icon('loader-circle')}读取表格…</div></div>`;
      loadTable(row);
    } else {
      $('#rowbody').innerHTML = `
        <div class="diag">
          <div class="item">
            <div class="top"><code>${esc(row.code || '—')}</code>
              <span class="badge ${st[0]}">${esc(row.status)}</span>
              ${row.dup_of ? `<span class="badge">与 ${esc(row.dup_of)} 同内容</span>` : ''}</div>
            <p>${esc(row.message || '没有附注（说明这个文件按配方正常跑完）')}</p>
          </div>
        </div>
        ${outs.length ? `<div class="files-out">${outs.map((o) => `
          <a href="${esc('/file?' + q({ p: o.path, t: TOKEN, dl: 1 }))}" download>
            ${icon(o.kind === 'image' ? 'image' : o.kind === 'csv' ? 'table-2' : 'file-text')}
            <span>${esc(o.name)}</span><span class="sz">${esc(o.kind)}</span></a>`).join('')}
        </div>` : ''}
        <div class="files-out" style="margin-top:14px">
          <button class="btn ghost sm" id="reveal" style="align-self:flex-start">
            ${icon('folder-open')}在文件夹中显示</button>
        </div>
        <div class="note">产物在 <code>${esc(run.out || '')}</code></div>`;
      const rev = $('#reveal');
      if (rev) {
        rev.onclick = async () => {
          const p = meta.png || (outs[0] && outs[0].path) || run.out;
          try { await post('/api/reveal', { p }); } catch (e) { toast(e.message, 'err'); }
        };
      }
    }
    bindImgFallback();
  }

  async function loadTable(row) {
    // 默认给"结论表"（峰表/拟合表），逐点曲线放最后：打开就想看结论
    const rank = (n) => n.endsWith('.peaks.csv') ? 0
      : /\.(fit|fits|identify|identification)\.csv$/.test(n) ? 1
      : n.endsWith('.curves.csv') ? 9 : 5;
    const csvs = (row.outputs || []).filter((o) => o.kind === 'csv')
      .sort((a, b) => rank(a.name) - rank(b.name));
    const box = $('#csvbox');
    if (!box) return;
    if (!csvs.length) {
      box.innerHTML = `<div class="empty">${icon('table-2')}<b>这次没有表</b><p>产物里没有 CSV。</p></div>`;
      return;
    }
    if (!S.csvPath || !csvs.some((c) => c.path === S.csvPath)) S.csvPath = csvs[0].path;
    const picker = csvs.length > 1 ? `<div class="objs">${csvs.map((c) =>
      `<button data-p="${encodeURIComponent(c.path)}" class="${c.path === S.csvPath ? 'on' : ''}">` +
      `${esc(c.name)}</button>`).join('')}</div>` : '';

    const stamp = ++S.viewSeq;
    try {
      const data = await api('/api/csv?' + q({ p: S.csvPath }));
      if (stamp !== S.viewSeq) return;
      const numeric = data.columns.map((_, ci) => {
        const vals = data.rows.slice(0, 12).map((r) => r[ci]).filter((v) => v !== '');
        return vals.length > 0 && vals.every((v) => isFinite(Number(v)));
      });
      const thead = `<tr>${data.columns.map((c, ci) =>
        `<th class="${numeric[ci] ? 'num' : ''}">${esc(c)}</th>`).join('')}</tr>`;
      const cell = (v, isNum) => {
        if (!isNum || v === '') return esc(v);
        const f = Number(v);
        if (!isFinite(f) || String(v).indexOf('e') >= 0) return esc(v);
        const dec = (String(v).split('.')[1] || '').length;
        // 只压掉浮点噪声（-46.859999999999985 → -46.86），不改有效位数
        return esc(dec > 6 ? String(Number(f.toFixed(6))) : v);
      };
      const tbody = data.rows.map((r) => `<tr>${r.map((v, ci) =>
        `<td class="${numeric[ci] ? 'num' : ''}">${cell(v, numeric[ci])}</td>`).join('')}</tr>`).join('');
      box.innerHTML = picker + `<div class="table-wrap"><table><thead>${thead}</thead>` +
        `<tbody>${tbody}</tbody></table></div>` +
        `<div class="note">共 ${data.total} 行${data.truncated ? `，只显示前 ${data.rows.length} 行` : ''}；` +
        `表头与数值原样来自产物 CSV。</div>`;
      $$('#csvbox .objs button').forEach((b) => {
        b.onclick = () => { S.csvPath = decodeURIComponent(b.dataset.p); loadTable(row); };
      });
    } catch (e) {
      if (stamp !== S.viewSeq) return;
      box.innerHTML = `<div class="empty">${icon('circle-alert')}<b>读表失败</b><p>${esc(e.message)}</p></div>`;
    }
  }

  // ------------------------------------------------------------------ 动作

  async function refresh() {
    try {
      const snap = await api('/api/state');
      document.body.classList.remove('down');
      render(snap);
      return snap;
    } catch (e) {
      document.body.classList.add('down');
      throw e;
    }
  }

  async function addPaths(list) {
    const paths = list.map((s) => s.trim()).filter(Boolean);
    if (!paths.length) return;
    try {
      const r = await post('/api/add', { paths });
      if (r.missing && r.missing.length) toast('有 ' + r.missing.length + ' 个路径不存在', 'err');
      else if (r.added && r.added.length) toast('已加入 ' + r.added.length + ' 个文件', 'ok');
      else if (r.skipped && r.skipped.length) toast('已经在清单里了');
      await refresh();
    } catch (e) { toast(e.message, 'err'); }
  }

  async function doRun() {
    const paths = Array.from(S.checked);
    if (!paths.length) return;
    try {
      await post('/api/run', {
        paths, recipe: $('#recipe').value, style: $('#style').value,
        workers: Number($('#workers').value),
      });
      S.rowIdx = null; S.tab = 'plot'; S.viewSig = '';
      await refresh();
    } catch (e) { toast(e.message, e.status === 409 ? '' : 'err'); }
  }

  // ------------------------------------------------------------------ 目录浏览

  // ------------------------------------------------------------------ 关于

  // 桌面版没有控制台，"程序为什么没起来/为什么闪退"的唯一线索是启动日志。
  // 把日志尾部放进关于面板，比让用户去 %LOCALAPPDATA% 翻目录现实得多。
  async function openAbout() {
    const box = $('#about-body');
    box.innerHTML = '<p class="hint">读取中…</p>';
    $('#about').hidden = false;
    try {
      const d = await api('/api/about');
      const kv = (k, v) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`;
      const tail = (d.log_tail || []).join('\n');
      box.innerHTML =
        '<dl class="kv">' +
        kv('版本', d.version) +
        kv('运行环境', `Python ${d.python} · ${d.os}`) +
        kv('数据目录', d.app_dir) +
        kv('启动日志', d.log) +
        kv('输出目录', d.outdir) +
        '</dl>' +
        '<div class="objs" style="margin-top:12px">' +
        '<button data-open="appdir">打开数据目录</button>' +
        '<button data-open="outdir">打开输出目录</button>' +
        '<button data-open="log">打开启动日志</button>' +
        '</div>' +
        '<h3>最近的启动记录</h3>' +
        `<pre>${esc(tail || '（还没有记录）')}</pre>`;
      $$('#about-body [data-open]').forEach((b) => {
        b.onclick = () => openTarget(b.dataset.open);
      });
    } catch (e) {
      box.innerHTML = `<p class="hint">读取失败：${esc(e.message)}</p>`;
    }
  }

  async function openBrowse(dir) {
    $('#modal').hidden = false;
    await loadBrowse(dir || null);
  }

  async function loadBrowse(dir) {
    const all = $('#showall').checked ? '1' : '0';
    try {
      const data = await api('/api/browse?' + (dir ? q({ dir }) + '&' : '') + 'all=' + all);
      S.browseDir = data.dir;
      $('#browse-hint').textContent = data.dirs.length + ' 个目录 · ' + data.files.length + ' 个文件';
      $('#crumb').innerHTML = crumbHtml(data);
      renderBrowser(data);
    } catch (e) {
      $('#browser').innerHTML = `<div class="empty">${icon('circle-alert')}<b>无法打开目录</b><p>${esc(e.message)}</p></div>`;
    }
  }

  function crumbHtml(data) {
    const norm = (s) => s.replace(/\\/g, '/').replace(/\/$/, '');
    const root = norm(data.root);
    const cur = norm(data.dir);
    const tail = cur.toLowerCase().startsWith(root.toLowerCase()) ? cur.slice(root.length) : '';
    const parts = tail.split('/').filter(Boolean);
    const items = [`<button data-dir="${encodeURIComponent(data.root)}">${esc(root.split('/').pop() || root)}</button>`];
    let acc = root;
    parts.forEach((p) => {
      acc += '/' + p;
      items.push('<span class="sep">/</span>');
      items.push(`<button data-dir="${encodeURIComponent(acc)}">${esc(p)}</button>`);
    });
    return items.join('');
  }

  function renderBrowser(data) {
    const rows = [];
    if (data.parent) {
      rows.push(`<div class="row" data-dir="${encodeURIComponent(data.parent)}">
        <span class="dot"></span><span class="name">..</span></div>`);
    }
    data.dirs.forEach((d) => rows.push(
      `<div class="row" data-dir="${encodeURIComponent(d.path)}" title="${esc(d.path)}">
        ${icon('folder-open')}<span class="name">${esc(d.name)}</span>
        <span class="meta">${d.n_files || ''}</span></div>`));
    data.files.forEach((f) => rows.push(
      `<div class="row" data-file="${encodeURIComponent(f.path)}" title="${esc(f.path)}">
        ${icon('file-text')}<span class="name">${esc(f.name)}</span>
        <span class="meta">${fmtSize(f.size)}</span></div>`));
    if (!rows.length) {
      rows.push(`<div class="empty" style="min-height:160px">${icon('folder-open')}<b>空目录</b></div>`);
    }
    patch($('#browser'), rows.join(''));
  }

  // ------------------------------------------------------------------ 系统对话框 / 退出

  // 选文件走系统对话框，而不是页内那个自己画的目录列表。
  //
  // 三种"没拿到路径"必须分开处理：取消是正常操作（什么都不做），不支持是
  // 平台限制（回退页内浏览），出错要说出来（提示 + 回退）。混成一句
  // "没选到文件"，用户就只能猜自己是不是点错了。
  async function pickFiles(kind) {
    let r;
    try {
      r = await post('/api/pick', {
        kind: kind === 'dir' ? 'dir' : 'file',
        multi: true,
        initial: (S.snap && S.snap.root) || S.browseDir || null,
      });
    } catch (e) {
      toast('系统对话框打不开：' + e.message, 'err');
      openBrowse(S.browseDir || null);
      return;
    }
    if (r.error) {
      toast(r.error, 'err');
      openBrowse(S.browseDir || null);
      return;
    }
    if (r.unsupported) {
      openBrowse(S.browseDir || null);
      return;
    }
    if (r.cancelled || !(r.paths || []).length) return;
    await addPaths(r.paths);
    if (kind === 'dir') toast('已加入该文件夹里的文件（子目录一并展开）', 'ok');
  }

  async function openTarget(what) {
    try {
      await post('/api/open', { what });
    } catch (e) {
      toast(e.message, 'err');
    }
  }

  async function quitApp() {
    if (S.snap && S.snap.busy
        && !confirm('任务正在运行，退出会中断它。仍然退出？')) return;
    try { await post('/api/quit'); } catch (e) { /* 服务已经停了也算成功 */ }
    showBye();
    setTimeout(() => { try { window.close(); } catch (e) { /* 不是脚本开的窗口 */ } }, 260);
  }

  function showBye() {
    // 服务停了以后页面只剩"连不上"，必须自己贴一张说明：
    // 否则用户看到的是转圈或白屏，会以为程序崩了。
    if ($('#bye')) return;
    const el = document.createElement('div');
    el.className = 'bye';
    el.id = 'bye';
    el.innerHTML = `${icon('circle-check')}<b>程序已退出</b><p>这个窗口可以直接关掉。</p>`;
    document.body.appendChild(el);
    if (S.timer) clearTimeout(S.timer);
  }

  const KEYS = [
    ['打开文件…', 'Alt+O'],
    ['打开文件夹…', 'Alt+Shift+O'],
    ['粘贴路径', 'Alt+P'],
    ['运行选中的文件', 'Ctrl+Enter'],
    ['显示 / 隐藏底部面板', 'Alt+J'],
    ['底部：输出 / 日志 / 问题', 'Alt+1 / Alt+2 / Alt+3'],
    ['本页', 'F1'],
    ['关闭弹窗', 'Esc'],
    ['退出程序', 'Alt+Q'],
  ];

  function showKeys() {
    $('#keys-body').innerHTML = '<table>' + KEYS.map(([k, v]) =>
      `<tr><td>${esc(k)}</td><td><kbd>${esc(v)}</kbd></td></tr>`).join('') + '</table>';
    $('#keys').hidden = false;
  }

  function closeModals() {
    ['#modal', '#about', '#keys'].forEach((s) => {
      const el = $(s);
      if (el) el.hidden = true;
    });
  }

  function closeMenus() {
    $$('.menu-item').forEach((m) => m.classList.remove('open'));
  }

  function showAdder() {
    $('#adder').hidden = false;
    const inp = $('#pathbox');
    inp.focus();
    inp.select();
  }

  // ------------------------------------------------------------------ 绑定

  // 菜单与快捷键的唯一动作表。新增菜单项只改这里 + index.html 的一行。
  const ACTIONS = {
    open: () => pickFiles('file'),
    opendir: () => pickFiles('dir'),
    paste: showAdder,
    browse: () => openBrowse(S.browseDir || null),
    clear: () => { const b = $('#clear'); if (b) b.click(); },
    outdir: () => openTarget('outdir'),
    quit: quitApp,
    theme: () => { const b = $('#theme'); if (b) b.click(); },
    drawer: () => toggleDrawer(),
    'tab-out': () => { openDrawer(); setPane('out'); },
    'tab-log': () => { openDrawer(); setPane('log'); },
    'tab-prob': () => { openDrawer(); setPane('prob'); },
    keys: showKeys,
    manual: () => openTarget('manual'),
    about: openAbout,
  };

  function bind() {
    paintIcons();

    $('#add').onclick = () => {
      const v = $('#pathbox').value;
      addPaths(v.split(/\r?\n/));
      $('#pathbox').value = '';
    };
    $('#pathbox').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); $('#add').click(); }
    });
    $('#run').onclick = doRun;
    $('#cancel').onclick = async () => {
      try { await post('/api/cancel'); await refresh(); } catch (e) { toast(e.message, 'err'); }
    };
    $('#clear').onclick = async () => {
      if (!S.snap || !S.snap.paths.length) return;
      if (!confirm('把文件清单清空？（不动磁盘上的文件，也不删已有产物）')) return;
      try { await post('/api/clear'); S.checked.clear(); S.known.clear(); S.sel = null; S.rowIdx = null; await refresh(); }
      catch (e) { toast(e.message, 'err'); }
    };
    $('#browse').onclick = () => openBrowse(S.browseDir || null);
    $('#open').onclick = () => pickFiles('file');
    $('#ver').onclick = openAbout;
    $('#about-close').onclick = closeModals;
    $('#keys-close').onclick = closeModals;
    $('#modal-close').onclick = closeModals;
    $$('[data-close]').forEach((el) => { el.onclick = closeModals; });
    $('#showall').onchange = () => loadBrowse(S.browseDir);

    $('#drawer-toggle').onclick = () => toggleDrawer();
    $$('.drawer-head .seg button').forEach((b) => {
      b.onclick = () => { openDrawer(); setPane(b.dataset.pane); };
    });
    bindGrip();

    $('#problems').onclick = (e) => {
      const pb = e.target.closest('.pb[data-i]');
      if (!pb) return;
      const it = S.issues[Number(pb.dataset.i)];
      if (!it) return;
      if (it.row != null) {
        S.rowIdx = it.row; S.tab = 'plot'; S.csvPath = null;
      } else if (it.path) {
        S.sel = it.path; S.rowIdx = null; S.objIdx = 0;
      } else {
        setPane('log');
        return;
      }
      S.viewSig = '';
      renderResult(S.snap);
      renderFiles(S.snap);
      renderView(S.snap);
    };

    $('#crumb').onclick = (e) => {
      const b = e.target.closest('button[data-dir]');
      if (b) loadBrowse(decodeURIComponent(b.dataset.dir));
    };
    $('#browser').onclick = async (e) => {
      const d = e.target.closest('[data-dir]');
      if (d) return loadBrowse(decodeURIComponent(d.dataset.dir));
      const f = e.target.closest('[data-file]');
      if (f) {
        const p = decodeURIComponent(f.dataset.file);
        await addPaths([p]);
        f.classList.add('on');
      }
    };

    $('#files').onclick = (e) => {
      const row = e.target.closest('.row[data-path]');
      if (!row || e.target.tagName === 'INPUT') return;
      S.sel = decodeURIComponent(row.dataset.path);
      S.rowIdx = null;
      S.objIdx = 0;
      S.viewSig = '';
      renderFiles(S.snap);
      renderView(S.snap);
    };

    $('#ledger').onclick = (e) => {
      const row = e.target.closest('.row[data-i]');
      if (!row) return;
      S.rowIdx = Number(row.dataset.i);
      S.tab = 'plot';
      S.csvPath = null;
      S.viewSig = '';
      renderResult(S.snap);
      renderView(S.snap);
    };

    $('#theme').onclick = () => {
      const cur = document.documentElement.dataset.theme || 'auto';
      applyTheme(THEMES[(THEMES.indexOf(cur) + 1) % THEMES.length]);
    };

    // 菜单：点击展开、点条目执行、点外面收起。
    // 键位统一放在 ACTIONS 里，快捷键表只描述它——两处各写一份必然分叉，
    // 而分叉的表现是"菜单里有、按了没反应"。
    $('#menu').addEventListener('click', (e) => {
      const btn = e.target.closest('.menu-btn');
      if (btn) {
        const item = btn.parentElement;
        const wasOpen = item.classList.contains('open');
        closeMenus();
        item.classList.toggle('open', !wasOpen);
        return;
      }
      const act = e.target.closest('[data-act]');
      if (!act) return;
      closeMenus();
      const fn = ACTIONS[act.dataset.act];
      if (fn) fn();
    });
    document.addEventListener('mousedown', (e) => {
      if (!e.target.closest('.menu')) closeMenus();
    });

    document.addEventListener('keydown', (e) => {
      const tag = (e.target.tagName || '').toLowerCase();
      const typing = (tag === 'input' || tag === 'textarea' || tag === 'select');
      const alt = e.altKey;
      const ctrl = e.ctrlKey || e.metaKey;
      const key = (e.key || '').toLowerCase();

      if (e.key === 'Escape') {
        closeMenus();
        closeModals();
        if (typing && !$('#adder').hidden) $('#adder').hidden = true;
        return;
      }
      if (e.key === 'F1') { e.preventDefault(); showKeys(); return; }
      if (ctrl && e.key === 'Enter') {
        e.preventDefault();
        if (!$('#run').disabled) doRun();
        return;
      }
      if (!alt) return;
      // Alt+字母：不绑 Ctrl+字母是有原因的——Ctrl+O/Ctrl+J/Ctrl+L 都被浏览器
      // 自己吃掉了（打开文件/下载/地址栏），页面拦不住，按下去要么没反应，
      // 要么把 CSV 拖进浏览器里显示。菜单上写着却按不出来，比不写更糟。
      if (key === 'o' && !e.shiftKey) { e.preventDefault(); pickFiles('file'); }
      else if (key === 'o') { e.preventDefault(); pickFiles('dir'); }
      else if (key === 'p') { e.preventDefault(); showAdder(); }
      else if (key === 'j') { e.preventDefault(); toggleDrawer(); }
      else if (key === 'q') { e.preventDefault(); quitApp(); }
      else if (key === '1') { e.preventDefault(); openDrawer(); setPane('out'); }
      else if (key === '2') { e.preventDefault(); openDrawer(); setPane('log'); }
      else if (key === '3') { e.preventDefault(); openDrawer(); setPane('prob'); }
    });

    matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
      applyTheme(document.documentElement.dataset.theme || 'auto');
    });
  }

  // ------------------------------------------------------------------ 启动

  applyTheme((() => {
    const forced = new URLSearchParams(location.search).get('theme');
    return THEMES.indexOf(forced) >= 0 ? forced : (localStorage.getItem('spectra.theme') || 'auto');
  })(), !new URLSearchParams(location.search).get('theme'));

  // 抽屉的折叠状态与高度按用户上次的选择恢复：每次启动都被重置的面板，
  // 用户会认为"记不住"，然后不再去调它。
  try {
    if (localStorage.getItem('spectra.drawer') === '0') {
      $('#drawer').classList.add('collapsed');
    }
    const dh = Number(localStorage.getItem('spectra.drawerH'));
    if (dh >= 96) document.documentElement.style.setProperty('--drawer-h', dh + 'px');
  } catch (e) { /* 隐私模式：忽略 */ }

  bind();
  // 深链：?pane=log / ?pane=prob 直接落到对应面板。和 ?tab= 同一套理由——
  // 无头截图与排障需要一个能直达某个状态的入口。
  setPane((PANES.indexOf(new URLSearchParams(location.search).get('pane')) >= 0)
    ? new URLSearchParams(location.search).get('pane') : 'out');

  // ?menu=file|view|help：进来就把那张菜单摊开。和 ?pane= 同一套理由——
  // 无头截图要能拍到菜单本身，否则"菜单里图标有没有对齐"只能靠肉眼去点。
  {
    const want = new URLSearchParams(location.search).get('menu');
    const hit = want && document.querySelector(`.menu-btn[data-menu="${want}"]`);
    if (hit) hit.parentElement.classList.add('open');
  }

  // 渲染抛异常必须说出来。以前它和"服务连不上"共用同一个 catch：界面停在
  // 上一次的样子、只有标题旁一个 6px 红点，看着像卡了，实际是某个 `$('#id')`
  // 拿到了 null（改版时删掉一个元素就会这样）。这类错误只发生一次、但会让
  // 整个界面永远停在旧数据上，属于"不报错但结果错"，必须可见。
  let renderErrShown = false;
  function reportRenderError(e) {
    if (!renderErrShown) {
      renderErrShown = true;
      toast('界面渲染出错：' + ((e && e.message) || e), 'err');
    }
    if (window.console) console.error('[render]', e);   // noqa: no-console
  }

  (async function loop() {
    try {
      const snap = await api('/api/state');
      document.body.classList.remove('down');
      try {
        render(snap);
      } catch (e) {
        reportRenderError(e);
      }
      S.timer = setTimeout(loop, snap.busy ? 700 : 2500);
    } catch (e) {
      document.body.classList.add('down');
      S.timer = setTimeout(loop, 1800);
    }
  })();
})();
