/* eeeyse 团队群聊浮窗：醒目的可拖动「问团队」按钮 + 可移动、可调整大小的群聊窗口。
   依赖 genui.js（组件渲染）；页面需提供 <meta name="eeeyse-token">；位置、大小、开关状态存在 localStorage。
   对外：window.eeeyseChat.open() / .ask(text)；页面任意位置的 [data-gu-say] 按钮都会打开群聊并发送。 */
(function () {
  'use strict';
  if (window.eeeyseChat) return;
  const UI = window.EeeyseUI, esc = UI.esc, av = UI.av;
  const TOKEN = (document.querySelector('meta[name="eeeyse-token"]') || {}).content || '';
  const KEY = 'eeeyse-chat-ui';
  const MIN_W = 320, MIN_H = 360, GAP = 12;
  const MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  const SHORTCUT = MAC ? '⌘J' : 'Ctrl+J';
  let ROLES = [], MAX_M = 3, unread = 0, busy = false, WSL = [];
  // 群聊跟随工作任务：任务页用该任务；其他页面用最近访问的任务
  const PAGE_WS = document.body.dataset.workspace || decodeURIComponent((location.pathname.match(/^\/w\/([^/]+)/) || [])[1] || '');
  let WSID = PAGE_WS || (() => { try { return localStorage.getItem('eeeyse-last-ws') || 'github-ai'; } catch (e) { return 'github-ai'; } })();
  const wq = () => 'w=' + encodeURIComponent(WSID);

  // ---------------------------------------------------------------- 状态持久化
  function load() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } }
  const S = Object.assign({ open: false, min: false, w: 440, h: 600, x: null, y: null, kr: 24, kb: 24, seen: false }, load());
  delete S.kx; delete S.ky;                      // 旧版按左上角记位置，换成按右下角的距离
  const K = { x: 0, y: 0 };                      // 按钮当前的左上角坐标（由右下角距离算出）
  function save() { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (e) {} }
  const vw = () => document.documentElement.clientWidth, vh = () => window.innerHeight;
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

  // ---------------------------------------------------------------- DOM
  const knob = document.createElement('button');
  knob.className = 'cx-knob' + (S.seen ? '' : ' fresh'); knob.type = 'button';
  knob.setAttribute('aria-label', '打开团队群聊'); knob.setAttribute('aria-keyshortcuts', MAC ? 'Meta+J' : 'Control+J');
  knob.title = `团队群聊（${SHORTCUT}，可拖动到任意位置）`;
  knob.innerHTML = `<span class="cx-kico"><svg viewBox="0 0 24 24"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v7a2.5 2.5 0 0 1-2.5 2.5H10l-4.5 4v-4A2.5 2.5 0 0 1 4 12.5z"/><path d="M8.5 8h7M8.5 11h4"/></svg></span>
    <span class="cx-klabel"><b>问团队</b><small>${SHORTCUT}</small></span>
    <span class="cx-kav">${av('concierge', '主管')}${av('expert', '专家')}</span>
    <span class="cx-badge" hidden></span>`;
  const hint = document.createElement('div');
  hint.className = 'cx-hint'; hint.hidden = true;
  hint.innerHTML = `<b>有问题随时问团队</b>主管默认回答，@领域专家 请专家回答，也能请专家开研讨室。<span>${SHORTCUT} 打开 · 按钮可拖动</span>`;
  const win = document.createElement('section');
  win.className = 'cx-win'; win.setAttribute('role', 'dialog'); win.setAttribute('aria-label', '团队群聊'); win.hidden = true;
  win.innerHTML = `
    <header class="cx-h" title="拖动移动窗口，双击最小化">
      <span class="cx-hav">${av('concierge', '主管')}${av('expert', '专家')}</span>
      <span class="cx-ht"><span class="cx-tt"><b>团队群聊</b><select class="cx-ws" aria-label="切换工作任务" title="切换到其他工作任务的团队"></select></span>
        <span class="cx-sub"><span class="cx-dot"></span><span class="cx-st">@ 指定谁回答，默认主管</span></span></span>
      <span class="cx-tools">
        <button type="button" data-cx="clear" title="清空聊天记录" aria-label="清空聊天记录"><svg viewBox="0 0 24 24"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg></button>
        <button type="button" data-cx="min" title="最小化 / 展开" aria-label="最小化"><svg viewBox="0 0 24 24"><path d="M6 12h12"/></svg></button>
        <button type="button" data-cx="close" title="关闭（Esc）" aria-label="关闭"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
      </span>
    </header>
    <div class="cx-body">
      <div class="cx-log" aria-live="polite"></div>
      <div class="cx-who"></div>
      <form class="cx-in">
        <textarea rows="2" maxlength="4000" placeholder="问团队任何事，例如：今天增长最快的三个项目是什么？（Enter 发送，Shift+Enter 换行）"></textarea>
        <button class="cx-send" type="submit" aria-label="发送"><svg viewBox="0 0 24 24"><path d="M5 12l14-7-5 14-2.5-5.5z"/></svg></button>
      </form>
    </div>
    <span class="cx-rs" title="拖动调整大小" aria-hidden="true"></span>`;
  document.body.append(knob, hint, win);
  const log = win.querySelector('.cx-log'), ta = win.querySelector('textarea'), who = win.querySelector('.cx-who');

  // ---------------------------------------------------------------- 位置与大小
  function placeKnob() {
    const kw = knob.offsetWidth || 160, kh = knob.offsetHeight || 56;
    // 用 right / bottom 定位：窗口缩放、出现滚动条时按钮都贴着右下角；只在显示时夹在可视区内，不改记住的值
    knob.style.right = clamp(S.kr ?? 24, 6, Math.max(6, vw() - kw - 6)) + 'px';
    knob.style.bottom = clamp(S.kb ?? 24, 6, Math.max(6, vh() - kh - 6)) + 'px';
    const r = knob.getBoundingClientRect(); K.x = r.left; K.y = r.top;
    if (!hint.hidden) placeHint();
  }
  function placeHint() {
    const hw = hint.offsetWidth, hh = hint.offsetHeight, kw = knob.offsetWidth;
    hint.style.left = clamp(K.x + kw - hw, 8, vw() - hw - 8) + 'px';
    hint.style.top = (K.y > hh + 24 ? K.y - hh - 12 : K.y + knob.offsetHeight + 12) + 'px';
  }
  function placeWin() {
    const narrow = vw() < 560;
    const w = narrow ? vw() - 2 * 8 : clamp(S.w, MIN_W, vw() - 2 * 8);
    const h = clamp(S.h, MIN_H, vh() - 2 * 8);
    if (S.x == null) {           // 第一次打开：贴着按钮，向左上展开
      S.x = K.x + (knob.offsetWidth || 160) - w; S.y = K.y - h - GAP;
    }
    S.x = narrow ? 8 : clamp(S.x, 8, vw() - w - 8);
    S.y = clamp(S.y, 8, vh() - (S.min ? 58 : h) - 8);
    Object.assign(win.style, { left: S.x + 'px', top: S.y + 'px', width: w + 'px', height: S.min ? 'auto' : h + 'px' });
    win.classList.toggle('min', !!S.min);
  }
  function setOpen(open) {
    S.open = open; win.hidden = !open; knob.classList.toggle('on', open);
    knob.setAttribute('aria-label', open ? '收起团队群聊' : '打开团队群聊');
    if (open) {
      if (!S.seen) { S.seen = true; knob.classList.remove('fresh'); }
      hint.hidden = true; placeWin(); unread = 0; badge(); scrollEnd();
      if (!S.min) setTimeout(() => ta.focus(), 30);
    }
    save();
  }
  function badge() { const b = knob.querySelector('.cx-badge'); b.hidden = !unread; b.textContent = unread > 9 ? '9+' : unread; knob.classList.toggle('has-unread', !!unread); }

  function drag(el, onStart, onMove, onEnd) {
    el.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.target.closest('button:not(.cx-knob),textarea,a,input,select')) return;
      e.preventDefault();
      const sx = e.clientX, sy = e.clientY, base = onStart(); let moved = false;
      el.setPointerCapture(e.pointerId);
      const mv = ev => { const dx = ev.clientX - sx, dy = ev.clientY - sy;
        if (!moved && Math.abs(dx) + Math.abs(dy) < 4) return; moved = true; document.body.classList.add('cx-dragging'); onMove(base, dx, dy); };
      const up = ev => { el.removeEventListener('pointermove', mv); el.removeEventListener('pointerup', up); el.removeEventListener('pointercancel', up);
        document.body.classList.remove('cx-dragging'); onEnd(moved, ev); save(); };
      el.addEventListener('pointermove', mv); el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up);
    });
  }
  drag(knob, () => { const r = knob.getBoundingClientRect(); return { x: r.left, y: r.top }; }, (b, dx, dy) => {
    const kw = knob.offsetWidth, kh = knob.offsetHeight;
    S.kr = clamp(vw() - kw - (b.x + dx), 6, vw() - kw - 6); S.kb = clamp(vh() - kh - (b.y + dy), 6, vh() - kh - 6); placeKnob(); },
    moved => { if (moved) { knob._dragged = true; setTimeout(() => { knob._dragged = false; }, 0); } });   // 拖动结束时紧随的 click 不算点击
  knob.addEventListener('click', () => { if (!knob._dragged) setOpen(!S.open); });   // 键盘、读屏也走 click
  drag(win.querySelector('.cx-h'), () => ({ x: S.x, y: S.y }), (b, dx, dy) => { S.x = b.x + dx; S.y = b.y + dy; placeWin(); }, () => {});
  drag(win.querySelector('.cx-rs'), () => ({ w: win.offsetWidth, h: win.offsetHeight }),
    (b, dx, dy) => { S.w = clamp(b.w + dx, MIN_W, vw() - S.x - 8); S.h = clamp(b.h + dy, MIN_H, vh() - S.y - 8); placeWin(); }, () => {});
  window.addEventListener('resize', () => { placeKnob(); if (S.open) placeWin(); });
  win.addEventListener('keydown', e => { if (e.key === 'Escape') { setOpen(false); knob.focus(); } });
  document.addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'j') { e.preventDefault(); setOpen(!S.open); if (!S.open) knob.focus(); }
  });

  // ---------------------------------------------------------------- 消息渲染
  const hhmm = at => (at || '').slice(11, 16);
  function msgHtml(m) {
    if (m.sender === 'user') {
      const body = esc(m.text).replace(/[@＠]([一-龥A-Za-z]+)/g, '<span class="cx-at">@$1</span>').replace(/\n/g, '<br>');
      return `<div class="cx-m me" data-id="${m.id}"><div class="cx-bub">${body}</div><span class="cx-time">${hhmm(m.at)}</span></div>`;
    }
    const meta = m.meta || {};
    const info = [meta.model, meta.latency_ms ? (meta.latency_ms / 1000).toFixed(1) + 's' : '', meta.fallback ? '备用模型' : ''].filter(Boolean).join(' · ');
    return `<div class="cx-m ag" data-id="${m.id}">${av(m.sender, m.name)}<div class="cx-c">
      <div class="cx-n"><b>${esc(m.name)}</b><span class="cx-time" title="${esc(info)}">${hhmm(m.at)}${info ? ' · ' + esc(info) : ''}</span></div>
      <div class="cx-blocks gu">${UI.blocks(m.blocks && m.blocks.length ? m.blocks : [{ type: 'text', text: m.text }])}</div>${roomCard(m)}</div></div>`;
  }
  // 专家在群聊里提议的研讨室：用户点「开研讨室」才创建，之后变成「进入研讨室」
  const roomUrl = (w, rid) => `/w/${encodeURIComponent(w)}/r/${encodeURIComponent(rid)}`;
  function roomCard(m) {
    const p = (m.meta || {}).room; if (!p) return '';
    const done = (m.meta || {}).room_id;
    return `<div class="cx-room"><div class="cx-room-h"><span class="cx-room-k">研讨室提议</span><b>${esc(p.title)}</b></div>
      ${p.question ? `<p>${esc(p.question)}</p>` : ''}${(p.pins || []).length ? `<div class="gu-tg">${p.pins.map(x => `<i>${esc(x)}</i>`).join('')}</div>` : ''}
      <div class="cx-room-a">${done ? `<a class="btn sm pri" href="${roomUrl(WSID, done)}">进入研讨室 →</a>`
        : `<button class="btn sm pri" type="button" data-cx-room="${m.id}">开研讨室</button><span class="note">隔离环境：带上议题、钉入条目和这段群聊摘录</span>`}</div></div>`;
  }
  function scrollEnd() { log.scrollTop = log.scrollHeight; }
  function append(html) { const near = log.scrollHeight - log.scrollTop - log.clientHeight < 80; log.insertAdjacentHTML('beforeend', html); if (near || busy) scrollEnd(); }
  const wsName = () => (WSL.find(w => w.id === WSID) || {}).title || '';
  function empty() {
    const w = WSL.find(x => x.id === WSID), hasData = !!(w && w.data);
    const tips = hasData ? ['今天增长最快的三个项目是什么？', '@领域专家 根据我的画像，今天最值得我花时间看的项目是哪个？', '@领域专家 开个研讨室，帮我比较今天涨得最快的两个项目']
      : ['介绍一下这个任务的团队分工和接下来的安排', '@领域专家 这个领域最近有哪些值得关注的方向？', '数据到达之前，我们可以先做哪些准备？'];
    log.innerHTML = `<div class="cx-empty"><div class="cx-hav big">${av('concierge', '主管')}${av('expert', '专家')}</div>
      <b>和「${esc(wsName() || '这个任务')}」的主管、领域专家对话</b><p>不 @ 时由主管回答；输入 <span class="cx-at">@领域专家</span> 请专家回答，也可以请专家开研讨室深入讨论。数据、分析、编辑、审校在幕后工作，成果体现在日报和速读里。回答会按内容生成卡片、表格、要点和追问按钮。</p>
      <div class="gu-acts">${tips
        .map(p => `<button type="button" data-gu-say="${esc(p)}">${esc(p)}</button>`).join('')}</div></div>`;
  }

  // ---------------------------------------------------------------- 接口
  async function api(method, path, body) {
    const r = await fetch(path, { method, headers: { 'Content-Type': 'application/json', 'X-Eeeyse-Token': TOKEN }, body: body === undefined ? undefined : JSON.stringify(body) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : '请求失败 ' + r.status);
    return d;
  }
  async function refresh() {
    try {
      if (!WSL.length) await loadWorkspaces();
      const d = await api('GET', '/api/chat?limit=80&' + wq());
      ROLES = d.roles || []; MAX_M = d.max_mentions || 3;
      win.querySelector('.cx-st').textContent = '主管 · 领域专家 · 默认主管回答';
      who.innerHTML = ROLES.map(r => `<button type="button" data-cx-at="${esc(r.name)}" title="${esc(r.desc)}">${av(r.id, r.name)}${esc(r.name)}</button>`).join('');
      if (d.messages.length) { log.innerHTML = d.messages.map(msgHtml).join(''); scrollEnd(); } else empty();
    } catch (e) { log.innerHTML = `<div class="gu-call warn">读取群聊失败：${esc(e.message)}</div>`; }
  }
  function pending(role) {
    const r = ROLES.find(x => x.id === role) || { id: role, name: role };
    const id = 'cx-p-' + role + '-' + Date.now();
    append(`<div class="cx-m ag cx-wait" id="${id}">${av(r.id, r.name)}<div class="cx-c"><div class="cx-n"><b>${esc(r.name)}</b></div>
      <div class="cx-typing"><i></i><i></i><i></i><span>正在思考…</span></div></div></div>`);
    return document.getElementById(id);
  }
  async function answer(role, messageId) {
    const el = pending(role);
    try {
      const d = await api('POST', '/api/chat/reply', { role, message_id: messageId });
      if (d.ok) { el.outerHTML = msgHtml(d.message); if (!S.open || S.min) { unread++; badge(); } }
      else el.querySelector('.cx-c').innerHTML = `<div class="cx-n"><b>${esc(d.name || role)}</b></div>
        <div class="gu-call warn"><b>没有回答成功</b>${esc(d.error)}
        <div class="gu-acts">${d.need_settings ? '<a href="/settings">去设置模型</a>' : ''}<button type="button" data-cx-retry="${esc(role)}" data-mid="${messageId}">重试</button></div></div>`;
    } catch (e) {
      el.querySelector('.cx-c').innerHTML = `<div class="gu-call warn"><b>请求失败</b>${esc(e.message)}
        <div class="gu-acts"><button type="button" data-cx-retry="${esc(role)}" data-mid="${messageId}">重试</button></div></div>`;
    }
    el.classList.remove('cx-wait'); scrollEnd();
  }
  async function send(text) {
    text = (text || '').trim(); if (!text || busy) return;
    if (!TOKEN) return append('<div class="gu-call warn">这个页面没有会话令牌，请刷新后再试。</div>');
    busy = true; win.classList.add('busy');
    try {
      const d = await api('POST', '/api/chat/messages', { text, w: WSID });
      if (log.querySelector('.cx-empty')) log.innerHTML = '';
      append(msgHtml(d.message)); ta.value = '';
      if (d.dropped && d.dropped.length) append(`<div class="cx-sys">一次最多 @${MAX_M} 位，后面的 ${d.dropped.length} 位这次不回答。</div>`);
      for (const role of d.responders) await answer(role, d.message.id);     // 依次回答：后面的人能看到前面的回答
    } catch (e) { append(`<div class="gu-call warn">${esc(e.message)}</div>`); }
    busy = false; win.classList.remove('busy'); ta.focus();
  }

  // ---------------------------------------------------------------- 交互
  win.querySelector('form').addEventListener('submit', e => { e.preventDefault(); send(ta.value); });
  ta.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(ta.value); } });
  win.addEventListener('click', async e => {
    const t = e.target.closest('button'); if (!t || !win.contains(t)) return;
    if (t.dataset.guSay) return send(t.dataset.guSay);
    if (t.dataset.cxAt) { const s = '@' + t.dataset.cxAt + ' '; if (!ta.value.includes(s.trim())) ta.value = s + ta.value.replace(/^\s+/, ''); ta.focus(); return; }
    if (t.dataset.cxRoom) {
      t.disabled = true; t.textContent = '正在开…';
      try { const d = await api('POST', `/api/chat/messages/${t.dataset.cxRoom}/room`); location.href = roomUrl(WSID, d.room.id); }
      catch (err) { t.disabled = false; t.textContent = '开研讨室'; append(`<div class="gu-call warn">${esc(err.message)}</div>`); }
      return;
    }
    if (t.dataset.cxRetry) { const m = t.closest('.cx-m'); if (m) m.remove(); busy = true; await answer(t.dataset.cxRetry, +t.dataset.mid); busy = false; return; }
    const act = t.dataset.cx;
    if (act === 'close') setOpen(false);
    else if (act === 'min') { S.min = !S.min; placeWin(); save(); if (!S.min) { unread = 0; badge(); scrollEnd(); } }
    else if (act === 'clear') {
      if (!confirm('清空全部群聊记录？此操作不可撤销。')) return;
      try { await api('DELETE', '/api/chat?' + wq()); empty(); } catch (err) { append(`<div class="gu-call warn">${esc(err.message)}</div>`); }
    }
  });
  win.querySelector('.cx-h').addEventListener('dblclick', e => { if (!e.target.closest('button')) { S.min = !S.min; placeWin(); save(); } });
  // 页面其他位置（如生成式首页）的追问按钮：打开群聊并发送
  document.addEventListener('click', e => {
    const t = e.target.closest('[data-gu-say]'); if (!t || win.contains(t)) return;
    e.preventDefault(); api_ask(t.dataset.guSay);
  });
  function api_ask(text) { if (S.min) { S.min = false; } setOpen(true); send(text); }

  async function loadWorkspaces() {
    try {
      const d = await api('GET', '/api/workspaces');
      WSL = d.workspaces.filter(w => w.status !== 'intake' && w.status !== 'charter');
      if (PAGE_WS && !WSL.some(w => w.id === PAGE_WS)) {          // 当前页是归档 / 草稿任务：也放进来
        try { WSL.push(await api('GET', '/api/workspaces/' + encodeURIComponent(PAGE_WS))); } catch (e) {}
      }
      if (!WSL.some(w => w.id === WSID) && WSL.length) WSID = WSL[0].id;
    } catch (e) { WSL = []; }
    const sel = win.querySelector('.cx-ws');
    sel.innerHTML = WSL.map(w => `<option value="${esc(w.id)}" ${w.id === WSID ? 'selected' : ''}>${esc(w.title)}</option>`).join('');
    sel.hidden = !WSL.length;
  }
  win.querySelector('.cx-ws').addEventListener('change', e => {
    if (busy) { e.target.value = WSID; return; }
    WSID = e.target.value; try { localStorage.setItem('eeeyse-last-ws', WSID); } catch (err) {}
    log.innerHTML = ''; refresh();
  });

  window.eeeyseChat = { open: () => setOpen(true), ask: api_ask };
  placeKnob(); refresh();
  if (S.open) setOpen(true);
  else if (!S.seen) setTimeout(() => { if (S.open || S.seen) return; hint.hidden = false; placeHint(); setTimeout(() => { hint.hidden = true; }, 9000); }, 1200);
  hint.addEventListener('click', () => setOpen(true));
})();
