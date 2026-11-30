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
    renderView(snap);
  }

  function fillCatalogs(snap) {
    const rec = $('#recipe');
    const sty = $('#style');
    const rnames = snap.recipes.map((r) => r.name).join(',');
    if (rec.dataset.sig !== rnames) {
      const keep = rec.value;
      rec.innerHTML = snap.recipes.map((r) =>
        `<option value="${esc(r.name)}" title="${esc(r.description || r.steps.join(' → '))}">` +
        `${esc(r.name)}</option>`).join('');
      rec.dataset.sig = rnames;
      rec.value = snap.recipes.some((r) => r.name === keep) ? keep : (snap.defaults.recipe || 'standard_single');
    }
    const snames = snap.styles.map((s) => s.name).join(',');
    if (sty.dataset.sig !== snames) {
      const keep = sty.value;
      sty.innerHTML = snap.styles.map((s) =>
        `<option value="${esc(s.name)}" title="${esc(s.description || '')}">` +
        `${esc(s.name)}</option>`).join('');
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
        <p>把路径粘到上面的输入框，或点「浏览」进目录里挑。</p>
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
        <div class="empty" style="min-height:200px">
          ${icon('table-2')}
          <b>还没有结果</b>
          <p>勾选文件、选好配方，点右上角「运行」。</p>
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
    chips.push(`<span class="chip">${esc(run.recipe)} <b>${run.elapsed_s}s</b></span>`);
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
        <p>左侧点一个文件看原始数据（带 ±1σ 带）；运行后在右侧点结果行，看图、看峰表、看诊断。</p>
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
      `<span class="badge plain">${esc(run.recipe)}</span>`);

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
        '<h3>最近的启动记录</h3>' +
        `<pre>${esc(tail || '（还没有记录）')}</pre>`;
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

  // ------------------------------------------------------------------ 绑定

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
    $('#ver').onclick = openAbout;
    $('#about-close').onclick = () => { $('#about').hidden = true; };
    $('#modal-close').onclick = () => { $('#modal').hidden = true; };
    $$('[data-close]').forEach((el) => { el.onclick = () => { $('#modal').hidden = true; $('#about').hidden = true; }; });
    $('#showall').onchange = () => loadBrowse(S.browseDir);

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

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { $('#modal').hidden = true; $('#about').hidden = true; }
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); if (!$('#run').disabled) doRun(); }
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
  bind();

  (async function loop() {
    try {
      const snap = await api('/api/state');
      document.body.classList.remove('down');
      render(snap);
      S.timer = setTimeout(loop, snap.busy ? 700 : 2500);
    } catch (e) {
      document.body.classList.add('down');
      S.timer = setTimeout(loop, 1800);
    }
  })();
})();
