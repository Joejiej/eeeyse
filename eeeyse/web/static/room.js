/* eeeyse 研讨室：材料 / 讨论 / 试验与报告。依赖 genui.js、brief.js。
   隔离：这里的回答、追问按钮都只在研讨室里；流出研讨室必须点「采纳」。 */
(function () {
  'use strict';
  const UI = window.EeeyseUI, esc = UI.esc;
  const TOKEN = (document.querySelector('meta[name="eeeyse-token"]') || {}).content || '';
  const m = location.pathname.match(/^\/w\/([^/]+)\/r\/([^/]+)/) || [];
  const WID = decodeURIComponent(m[1] || ''), RID = decodeURIComponent(m[2] || '');
  const $ = s => document.querySelector(s);
  const t16 = s => s ? String(s).slice(5, 16).replace('T', ' ') : '';
  let R = null, busy = false, openMat = null;

  function toast(msg, bad) { const e = $('#toast'); e.textContent = msg; e.className = 'toast on' + (bad ? ' bad' : ''); clearTimeout(toast.t); toast.t = setTimeout(() => e.className = 'toast', 3200); }
  async function api(method, path, body) {
    const r = await fetch(path, { method, headers: { 'Content-Type': 'application/json', 'X-Eeeyse-Token': TOKEN }, body: body === undefined ? undefined : JSON.stringify(body) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : '请求失败 ' + r.status);
    return d;
  }
  const P = p => `/api/rooms/${encodeURIComponent(RID)}${p || ''}`;

  // ---------------- 头部
  function head() {
    const ex = R.expert;
    document.title = 'eeeyse · ' + R.title;
    $('#head').innerHTML = `<nav class="crumbs"><a class="back" href="/w/${encodeURIComponent(WID)}#rooms"><svg viewBox="0 0 24 24"><path d="M15 18l-6-6 6-6"/></svg>返回研讨室列表</a>
        <span class="cpath"><a href="/">工作台</a><span>/</span><a href="/w/${encodeURIComponent(WID)}">${esc(R.workspace.title)}</a><span>/</span><span>研讨室</span></span></nav>
      <div class="rm-h"><div class="rm-hl"><div class="hh-top"><span class="wst ${R.status === 'open' ? 'st-active' : 'st-archived'}">${R.status === 'open' ? '进行中' : '已归档'}</span>
          <span class="rm-iso" title="这里的讨论、材料和试验不会进入任务群聊、日报和画像；点「采纳」才会流出">隔离环境</span>
          <span class="note">数据快照 ${esc(R.snapshot_day || '—')} · 开于 ${esc(t16(R.created_at))}</span></div>
        <h1>${esc(R.title)}</h1>
        ${R.question ? `<p class="lead"><b>问题：</b>${esc(R.question)}</p>` : '<p class="lead note">还没写明要回答的问题，可以先和专家聊聊把它说清楚。</p>'}
        ${R.success ? `<p class="note">怎样算完成：${esc(R.success)}</p>` : ''}</div>
        <div class="rm-hr">${ex ? `<span class="rvwho">${UI.av('expert', '专')}<span><b>${esc(ex.name)}</b><small>主责专家 · ${esc(ex.domain)}</small></span></span>` : ''}
          <button class="btn sm" type="button" data-act="archive">${R.status === 'open' ? '归档' : '恢复'}</button></div></div>`;
  }

  // ---------------- 左栏：材料
  function left() {
    const items = R.materials.map(mm => {
      if (mm.kind === 'item') {
        const d = mm.item.data, c = mm.item.card || {};
        return `<div class="mat${openMat === mm.id ? ' on' : ''}" data-mat="${mm.id}"><div class="mat-h"><span class="mat-k">M${mm.id}</span><b>${window.EeeyseBrief.name(d.title)}</b>
            <button type="button" class="mat-x" data-act="unpin" data-id="${mm.id}" title="移出研讨室">×</button></div>
          <div class="mat-s">${esc(d.category_label || '')} · ${esc(window.EeeyseBrief.short(d.metric))}${d.delta != null ? ` · <span class="up">${d.delta >= 0 ? '+' : ''}${esc(window.EeeyseBrief.fmt(d.delta))}</span>` : ''}</div>
          <div class="mat-t${mm.item.card ? '' : ' raw'}">${esc(c.tagline || d.summary || '')}</div>
          ${openMat === mm.id ? `<div class="mat-d">${c.what ? `<p>${esc(c.what)}</p>` : ''}${(c.highlights || []).length ? `<ul class="gu-l">${c.highlights.map(h => `<li>${esc(h)}</li>`).join('')}</ul>` : ''}
            ${c.caution ? `<div class="gu-call warn"><b>门槛</b>${esc(c.caution)}</div>` : ''}<p class="note">冻结于 ${esc(mm.item.snapshot_day)} 的快照</p>
            <div class="gu-acts"><button type="button" data-act="watch" data-ref="${esc(mm.ref)}">采纳：加入任务关注列表</button>${UI.safeUrl(d.url) ? `<a href="${esc(UI.safeUrl(d.url))}" target="_blank" rel="noopener noreferrer">原文 ↗</a>` : ''}</div></div>` : ''}</div>`;
      }
      return `<div class="mat${openMat === mm.id ? ' on' : ''}" data-mat="${mm.id}"><div class="mat-h"><span class="mat-k">M${mm.id}</span><b>${esc(mm.title)}</b>
          <button type="button" class="mat-x" data-act="unpin" data-id="${mm.id}" title="移出研讨室">×</button></div>
        <div class="mat-s">${mm.kind === 'note' ? '笔记' : '上传文件'} · ${esc(String(mm.content.length))} 字符</div>
        ${openMat === mm.id ? `<pre class="mat-pre">${esc(mm.content.slice(0, 6000))}${mm.content.length > 6000 ? '\n…' : ''}</pre>` : ''}</div>`;
    }).join('');
    $('#left').innerHTML = `<div class="rm-sec"><div class="rm-st">材料 <span class="note">${R.materials.length} 份 · 专家只读这些和快照</span></div>
        <div class="mats">${items || '<div class="note">还没有材料。从任务数据里钉入条目，或上传文本文件、写笔记。</div>'}</div></div>
      <div class="rm-sec"><div class="rm-st">从任务数据钉入</div>
        <input class="inp" id="msearch" placeholder="搜索项目、关键词（快照 ${esc(R.snapshot_day || '')}）" autocomplete="off"><div class="msr" id="msr"></div></div>
      <div class="rm-sec"><div class="rm-st">上传 / 笔记</div>
        <label class="btn sm upl">上传文本文件<input type="file" id="upload" accept=".md,.txt,.csv,.json,.tsv" hidden></label>
        <textarea class="inp ta sm" id="note" maxlength="20000" placeholder="写一条笔记，专家会读到"></textarea>
        <button class="btn sm" type="button" data-act="note">保存笔记</button></div>`;
  }

  // ---------------- 中栏：讨论
  function expCard(e) {
    const pl = e.plan;
    const tier = e.tier === 'A' ? '<span class="tier a">A 档 · 只读分析</span>' : '<span class="tier b">B 档 · 沙箱代码</span>';
    const st = { proposed: ['待你批准', 'st-charter'], running: ['运行中', 'st-waiting_data'], done: ['已完成', 'st-active'], failed: ['失败', 'st-archived'], rejected: ['已拒绝', 'st-archived'] }[e.status] || [e.status, ''];
    const body = pl.tier === 'A' ? `<dl class="gu-kv"><div><dt>工具</dt><dd><code>${esc(pl.tool)}</code></dd></div><div><dt>参数</dt><dd><code>${esc(JSON.stringify(pl.params || {}))}</code></dd></div></dl>`
      : `<details class="ex-code"${e.status === 'proposed' ? ' open' : ''}><summary>脚本（只用标准库，禁止联网）</summary><pre>${esc(e.code || '')}</pre></details>`;
    const act = e.status === 'proposed' ? `<div class="ex-act"><button class="btn sm pri" type="button" data-act="approve" data-id="${e.id}">批准并运行</button>
        <button class="btn sm" type="button" data-act="reject" data-id="${e.id}">拒绝</button>
        <input class="inp" data-fb="${e.id}" placeholder="或者写修改意见，交给专家改方案" maxlength="1000"><button class="btn sm" type="button" data-act="revise" data-id="${e.id}">提意见</button></div>` : '';
    const res = e.result && e.result.files && e.result.files.length ? `<div class="ex-files">产出：${e.result.files.map(f => `<a href="${P(`/experiments/${e.id}/files/${encodeURIComponent(f.name)}`)}">${esc(f.name)}</a> <span class="note">${f.size} B</span>`).join(' · ')}</div>` : '';
    return `<div class="ex-card" id="ex-${e.id}"><div class="ex-h"><b>试验 E${e.id}</b>${tier}<span class="wst ${st[1]}">${st[0]}</span><span class="note">预计 ${pl.est_seconds} 秒${pl.writes_files ? ' · 会写文件' : ''}</span></div>
      <div class="ex-t">${esc(e.title)}</div>${pl.hypothesis ? `<p class="ex-p"><b>验证：</b>${esc(pl.hypothesis)}</p>` : ''}
      ${pl.data && pl.data.length ? `<p class="ex-p"><b>数据：</b>${pl.data.map(esc).join('；')}</p>` : ''}
      ${pl.steps && pl.steps.length ? `<ol class="gu-l ex-s">${pl.steps.map(s => `<li>${esc(s)}</li>`).join('')}</ol>` : ''}${body}${res}${act}</div>`;
  }
  function msgHtml(mm) {
    if (mm.sender === 'user') return `<div class="cx-m me rm-m"><div class="cx-bub">${esc(mm.text).replace(/\n/g, '<br>')}</div><span class="cx-time">${esc(t16(mm.at))}</span></div>`;
    const exps = mm.sender === 'expert' ? R.experiments.filter(e => e.message_id === mm.id) : [];
    const who = mm.sender === 'expert' ? UI.av('expert', '专') : `<span class="gu-av" style="--h:150">验</span>`;
    const name = mm.sender === 'expert' ? (R.expert ? R.expert.name : '领域专家') : '试验结果';
    const adopt = mm.sender === 'expert' ? `<div class="rm-adopt"><button type="button" data-act="mem" data-id="${mm.id}" title="把这段结论存为专家记忆候选（第 3 阶段写入记忆）">采纳为专家记忆</button></div>` : '';
    return `<div class="cx-m ag rm-m${mm.sender === 'system' ? ' sys' : ''}" data-msg="${mm.id}">${who}<div class="cx-c">
      <div class="cx-n"><b>${esc(name)}</b><span class="cx-time">${esc(t16(mm.at))}${mm.meta && mm.meta.model ? ' · ' + esc(mm.meta.model) : ''}</span></div>
      <div class="cx-blocks gu">${UI.blocks(mm.blocks && mm.blocks.length ? mm.blocks : [{ type: 'text', text: mm.text }])}</div>
      ${exps.map(expCard).join('')}${adopt}</div></div>`;
  }
  function mid() {
    const log = $('#log'), near = log.scrollHeight - log.scrollTop - log.clientHeight < 120;
    log.innerHTML = R.messages.length ? R.messages.map(msgHtml).join('') + (busy ? typing(busy) : '')
      : `<div class="rm-empty"><b>研讨室已开好</b><p>和 ${esc(R.expert ? R.expert.name : '领域专家')} 讨论这个专项。专家只读开室快照（${esc(R.snapshot_day || '')}）、本研讨室的材料和试验结果；需要更多证据时会提出试验，你批准后才运行。</p>
          <div class="gu-acts">${[R.question ? '先说说你对这个问题的初步判断，以及还缺哪些证据。' : '帮我把这个研讨的问题说清楚：要回答什么、怎样算回答好了。',
            '钉入的这些项目，各自的优劣势和适用场景是什么？', '设计一个试验来验证你的判断。'].map(p => `<button type="button" data-gu-say="${esc(p)}">${esc(p)}</button>`).join('')}</div></div>` + (busy ? typing(busy) : '');
    if (near || busy) log.scrollTop = log.scrollHeight;
    const last = [...R.messages].reverse().find(x => x.sender === 'expert');
    const sg = $('#suggest');
    sg.hidden = !(last && last.meta && last.meta.suggest_report);
    sg.innerHTML = '专家认为讨论已经收敛，可以整理成报告。<button class="btn sm pri" type="button" data-act="report">生成报告</button>';
    $('#ta').disabled = R.status !== 'open';
  }
  const typing = what => `<div class="cx-m ag rm-m cx-wait">${UI.av('expert', '专')}<div class="cx-c"><div class="cx-typing"><i></i><i></i><i></i><span>${esc(what)}</span></div></div></div>`;

  // ---------------- 右栏：试验与报告
  function right() {
    const ex = R.experiments.slice().reverse().map(e => `<a class="rx-i" href="#ex-${e.id}"><b>E${e.id}</b><span>${esc(e.title)}</span>
        <em class="wst ${e.status === 'done' ? 'st-active' : e.status === 'proposed' ? 'st-charter' : e.status === 'running' ? 'st-waiting_data' : 'st-archived'}">${{ proposed: '待批准', running: '运行中', done: '完成', failed: '失败', rejected: '拒绝' }[e.status] || esc(e.status)}</em></a>`).join('');
    const reps = R.reports.map(r => `<button type="button" class="rx-i" data-act="view" data-id="${r.id}"><b>第 ${r.version} 版</b><span>${esc(r.content.title)}</span>
        <em class="wst ${r.status === 'final' ? 'st-active' : 'st-charter'}">${{ final: '定稿', reviewed: '已审校', draft: '草稿' }[r.status]}</em></button>`).join('');
    const ad = R.adoptions.map(a => `<div class="ad-i"><span class="wst ${a.status === 'applied' ? 'st-active' : 'st-waiting_data'}">${a.kind === 'memory' ? '记忆候选' : a.kind === 'watchlist' ? '关注列表' : esc(a.kind)}</span>
        <span>${esc(a.kind === 'memory' ? a.payload.text.slice(0, 80) : a.payload.title || a.payload.ref || '')}</span></div>`).join('');
    $('#right').innerHTML = `<div class="rm-sec"><div class="rm-st">试验 <span class="note">每个都要你批准</span></div>${ex || '<div class="note">还没有试验。专家觉得证据不够时会提出。</div>'}</div>
      <div class="rm-sec"><div class="rm-st">报告</div>${reps}
        <button class="btn sm pri" type="button" data-act="report" ${busy ? 'disabled' : ''}>${R.reports.length ? '生成新版本' : '生成报告'}</button>
        <p class="note">专家起草 → 审校核对 → 你定稿。发布到任务的规则待定。</p></div>
      <div class="rm-sec"><div class="rm-st">采纳记录 <span class="note">流出研讨室的内容</span></div>${ad || '<div class="note">还没有采纳。记忆候选会在专家记忆上线后写入。</div>'}</div>`;
  }

  // ---------------- 报告视图
  function viewReport(id) {
    const r = R.reports.find(x => x.id === id); if (!r) return;
    const c = r.content, bad = {};
    ((r.review || {}).verdicts || []).forEach(v => { if (!v.ok) bad[v.index] = v.issues; });
    $('#reportView').innerHTML = `<section class="gsec rm-rep" style="--span:12"><header class="rp-h"><div><div class="ed-eb"><span>REPORT</span><i></i>第 ${r.version} 版<i></i>${{ final: '定稿', reviewed: '已审校', draft: '草稿' }[r.status]}<i></i>快照 ${esc(R.snapshot_day || '')}</div>
        <h2>${esc(c.title)}</h2></div><div class="row">${r.status !== 'final' ? `<button class="btn sm pri" type="button" data-act="final" data-id="${r.id}">确认定稿</button>` : ''}
        <a class="btn sm" href="${P(`/reports/${r.id}.md`)}">导出 Markdown</a><button class="btn sm" type="button" disabled title="发布到任务的规则还在讨论">发布到任务（规则待定）</button>
        <button class="btn sm" type="button" data-act="closeview">收起</button></div></header>
      <div class="rp-b"><p class="rp-sum">${esc(c.summary)}</p>
        <div class="rp-g"><div><h3>问题</h3><p>${esc(c.question)}</p></div><div><h3>背景</h3><p>${esc(c.background)}</p></div><div><h3>方法</h3><p>${esc(c.method)}</p></div></div>
        ${c.experiments && c.experiments.length ? `<h3>试验</h3><ul class="gu-l">${c.experiments.map(x => `<li><b>E${x.id} ${esc(x.title)}</b>：${esc(x.finding)}</li>`).join('')}</ul>` : ''}
        <h3>发现</h3><ol class="rp-f">${c.findings.map((f, i) => `<li class="${bad[i] ? 'bad' : ''}"><div><b>${esc(f.claim)}</b><span class="effort">置信度 ${esc(f.confidence)}</span></div>
          <div class="evs">${f.evidence.map(e => `<i>${esc(e)}</i>`).join('')}</div>${bad[i] ? `<div class="gu-call warn"><b>审校意见</b>${bad[i].map(esc).join('；')}</div>` : ''}
          <div class="rm-adopt"><button type="button" data-act="memf" data-rep="${r.id}" data-i="${i}">采纳为专家记忆</button></div></li>`).join('')}</ol>
        <h3>结论</h3><p>${esc(c.conclusion)}</p>
        <div class="rp-g"><div><h3>局限</h3><ul class="gu-l">${c.limitations.map(x => `<li>${esc(x)}</li>`).join('')}</ul></div><div><h3>下一步</h3><ul class="gu-l">${c.next_steps.map(x => `<li>${esc(x)}</li>`).join('')}</ul></div></div>
        ${r.review ? `<div class="gu-call info"><b>审校总评</b>${esc(r.review.overall || '')}</div>` : ''}</div></section>`;
    $('#reportView').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function render() { head(); left(); mid(); right(); }
  async function load() {
    try { R = await api('GET', P()); render(); }
    catch (e) { $('#head').innerHTML = `<div class="gu-call warn"><b>打不开这个研讨室</b>${esc(e.message)}</div>`; }
  }

  // ---------------- 动作
  async function send(text) {
    text = (text || '').trim(); if (!text || busy) return;
    busy = '专家正在思考…';
    try {
      const d = await api('POST', P('/messages'), { text });
      R.messages.push(d.message); $('#ta').value = ''; mid(); right();
      await api('POST', P('/reply'));
    } catch (e) { toast(e.message, true); }
    busy = false; await load();
  }
  async function long(what, fn) {
    if (busy) return toast('专家正在忙，请稍候', true);
    busy = what; mid(); right();
    let out = null;
    try { out = await fn(); } catch (e) { toast(e.message, true); }
    busy = false; await load();
    return out;
  }
  let searchT = null;
  document.addEventListener('input', e => {
    if (e.target.id !== 'msearch') return;
    clearTimeout(searchT);
    searchT = setTimeout(async () => {
      const q = e.target.value.trim();
      if (!q) { $('#msr').innerHTML = ''; return; }
      try {
        const d = await api('GET', P('/search?q=' + encodeURIComponent(q)));
        $('#msr').innerHTML = d.items.map(it => `<div class="msr-i"><div><b>${window.EeeyseBrief.name(it.title)}</b><span class="note">${esc(it.category || '')} · ${esc(it.summary)}</span></div>
          <button class="btn sm" type="button" data-act="pin" data-ref="${esc(it.key)}">钉入</button></div>`).join('') || '<div class="note">没找到</div>';
      } catch (err) { toast(err.message, true); }
    }, 250);
  });
  document.addEventListener('change', async e => {
    if (e.target.id !== 'upload' || !e.target.files.length) return;
    const f = e.target.files[0];
    if (f.size > 1_000_000) return toast('文件超过 1 MB', true);
    try { R = await api('POST', P('/materials'), { kind: 'upload', title: f.name, content: await f.text() }); render(); toast('已上传：' + f.name); }
    catch (err) { toast(err.message, true); }
    e.target.value = '';
  });
  document.addEventListener('click', async e => {
    const say = e.target.closest('[data-gu-say]');
    if (say) { e.preventDefault(); return send(say.dataset.guSay); }       // 研讨室里的追问只发到研讨室
    const mat = e.target.closest('[data-mat]');
    const b = e.target.closest('[data-act]');
    if (!b) { if (mat && !e.target.closest('a,button,pre')) { openMat = openMat === +mat.dataset.mat ? null : +mat.dataset.mat; left(); } return; }
    const act = b.dataset.act, id = +b.dataset.id;
    try {
      if (b.disabled) return;
      if (act === 'pin') { R = await api('POST', P('/materials'), { kind: 'item', ref: b.dataset.ref }); render(); toast('已钉入研讨室'); }
      else if (act === 'unpin') { if (!confirm('把这份材料移出研讨室？')) return; R = await api('DELETE', P('/materials/' + id)); render(); }
      else if (act === 'note') { const v = $('#note').value.trim(); if (!v) return toast('笔记是空的', true); R = await api('POST', P('/materials'), { kind: 'note', title: v.split('\n')[0].slice(0, 40), content: v }); render(); }
      else if (act === 'approve') await long('试验运行中，结束后专家会解读结果…', () => api('POST', P(`/experiments/${id}/decide`), { approve: true }));
      else if (act === 'reject') await long('处理中…', () => api('POST', P(`/experiments/${id}/decide`), { approve: false }));
      else if (act === 'revise') {
        const fb = (document.querySelector(`[data-fb="${id}"]`) || {}).value || '';
        if (!fb.trim()) return toast('先写修改意见', true);
        await long('专家正在按你的意见修改方案…', () => api('POST', P(`/experiments/${id}/decide`), { approve: false, feedback: fb }));
      }
      else if (act === 'report') { const r = await long('专家正在起草报告，之后审校会核对，约 2–4 分钟…', () => api('POST', P('/reports'))); if (r) viewReport(r.id); }
      else if (act === 'view') viewReport(id);
      else if (act === 'closeview') $('#reportView').innerHTML = '';
      else if (act === 'final') { await api('POST', P(`/reports/${id}/finalize`)); await load(); viewReport(id); toast('已定稿'); }
      else if (act === 'mem') { const mm = R.messages.find(x => x.id === id); R = await api('POST', P('/adopt'), { kind: 'memory', text: mm.text.slice(0, 1000), source: { message_id: id } }); render(); toast('已存为专家记忆候选'); }
      else if (act === 'memf') { const r = R.reports.find(x => x.id === +b.dataset.rep), f = r.content.findings[+b.dataset.i];
        R = await api('POST', P('/adopt'), { kind: 'memory', text: f.claim + '（依据：' + f.evidence.join('；') + '）', source: { report_id: r.id, version: r.version, finding: +b.dataset.i } }); right(); toast('已存为专家记忆候选'); }
      else if (act === 'watch') { R = await api('POST', P('/adopt'), { kind: 'watchlist', ref: b.dataset.ref }); render(); toast('已加入任务关注列表'); }
      else if (act === 'archive') { R = await api('POST', P('/archive'), { archived: R.status === 'open' }); render(); }
    } catch (err) { toast(err.message, true); }
  });
  $('#composer').addEventListener('submit', e => { e.preventDefault(); send($('#ta').value); });
  $('#ta').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send($('#ta').value); } });
  $('#theme').addEventListener('click', () => { const r = document.documentElement, n = r.dataset.theme === 'dark' ? 'light' : 'dark'; r.dataset.theme = n; try { localStorage.setItem('gh-daily-theme', n); } catch (e) {} });
  load();
})();
