/* eeeyse 项目介绍（速读面板）：参照原 GitHub AI 日报的原位下拉面板。
   左栏：分类 + 名称（owner/ 灰、仓库名加粗）+ 一句话 + 做什么 + 亮点；没有速读卡时显示「速读待补」与原始描述。
   右栏：走势图 + 适合 / 门槛 + 指标格 + 专家历次评价 + 操作（看 README / 打开原文 / 项目主页 / 问专家）。
   README 与附件在面板底部整行展开。依赖 genui.js。 */
window.EeeyseBrief = (function () {
  'use strict';
  const UI = window.EeeyseUI, esc = UI.esc;
  const LANG = { Python: '#3572A5', TypeScript: '#3178c6', JavaScript: '#f1e05a', Go: '#00ADD8', Rust: '#dea584', 'C++': '#f34b7d',
    Java: '#b07219', 'Jupyter Notebook': '#DA5B0B', Shell: '#89e051', C: '#555555', HTML: '#e34c26', Markdown: '#6b7280', MDX: '#fcb32c',
    Swift: '#F05138', Kotlin: '#A97BFF', 'C#': '#178600', Vue: '#41b883', Dart: '#00B4AB', Ruby: '#701516' };
  const VERDICT = { '值得投入': 'v-go', '值得关注': 'v-watch', '观望': 'v-wait', '谨慎': 'v-care' };
  const fmt = n => n == null ? '—' : Number(n).toLocaleString('en-US', { maximumFractionDigits: 2 });
  const short = n => n == null ? '—' : Math.abs(n) >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : Math.abs(n) >= 1e4 ? (n / 1e3).toFixed(1) + 'k' : fmt(n);

  /* 走势图：points = [[label, value], ...]，至少 2 个点 */
  function spark(points, w, h, cls) {
    if (!points || points.length < 2) return '';
    w = w || 64; h = h || 20;
    const ys = points.map(p => Number(p[1])), lo = Math.min(...ys), hi = Math.max(...ys), rng = (hi - lo) || 1, n = ys.length - 1, pad = 2;
    const pts = ys.map((y, i) => [pad + (w - 2 * pad) * i / n, pad + (h - 2 * pad) * (1 - (y - lo) / rng)]);
    const line = pts.map(p => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ');
    const area = pts[0][0].toFixed(1) + ',' + h + ' ' + line + ' ' + pts[n][0].toFixed(1) + ',' + h;
    const title = `${points[0][0]} ${fmt(ys[0])} → ${points[n][0]} ${fmt(ys[n])}`;
    return `<svg class="${cls || 'bspark'}" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"><title>${esc(title)}</title>` +
      `<polygon points="${area}" class="sa"/><polyline points="${line}" class="sl"/><circle cx="${pts[n][0].toFixed(1)}" cy="${pts[n][1].toFixed(1)}" r="2" class="sd"/></svg>`;
  }
  /* owner/repo：owner 灰、仓库名加粗；不是 owner/repo 形式的原样显示 */
  function name(n) {
    const s = String(n || ''), i = s.indexOf('/');
    return i > 0 && i < s.length - 1 && !s.includes(' ') && !/^https?:/.test(s)
      ? `<span class="own">${esc(s.slice(0, i + 1))}</span><span class="rpn">${esc(s.slice(i + 1))}</span>` : `<span class="rpn">${esc(s)}</span>`;
  }
  const langDot = l => l ? `<span class="lgd"><i style="background:${LANG[l] || '#9ca3af'}"></i>${esc(l)}</span>` : '';
  const medal = rk => rk <= 3 ? ` m${rk}` : '';

  /* 面板。o = {title, url, homepage, catLabel, catCls, card:{tagline,what,highlights,why_matters,audience,caution}|null,
     desc, cardNote, series:[[label,v]], seriesLabel, metrics:[[label,value]], topics:[], reviews:[{day,verdict,confidence,change}],
     docs:[{label,html,note}], ask, openLabel} */
  function panel(o) {
    const c = o.card || {};
    const hl = (c.highlights || []).slice(0, 4).map(h => `<li>${esc(h)}</li>`).join('');
    const left = o.card
      ? `<p class="bf-t">${esc(c.tagline || '')}</p>${c.what ? `<p class="bf-w">${esc(c.what)}</p>` : ''}${hl ? `<ul class="bf-hl">${hl}</ul>` : ''}
         ${c.why_matters ? `<div class="bf-fit wide"><b>为什么重要</b><span>${esc(c.why_matters)}</span></div>` : ''}`
      : `<p class="bf-t">${esc(o.descLabel || '原始描述')}</p><p class="bf-w">${esc(o.desc || '—')}</p>
         <div class="bf-pend"><b>速读待补</b> · ${esc(o.pendingNote || '这个项目还没有写好速读（定位、亮点、适合谁、门槛），先展示原始描述与基础指标。')}</div>`;
    const fit = (k, v) => v ? `<div class="bf-fit"><b>${k}</b><span>${esc(v)}</span></div>` : '';
    const cells = (o.metrics || []).filter(m => m[1] != null && m[1] !== '').map(m => `<div class="bf-c"><b>${esc(m[0])}</b><span>${esc(m[1])}</span></div>`).join('');
    const rev = o.reviews && o.reviews.length ? `<div class="bf-rev"><b>专家历次评价</b>${o.reviews.map(v => `<div><span class="vchip ${VERDICT[v.verdict] || ''}">${esc(v.verdict)}</span>
        <span class="note">${esc(String(v.day).slice(5))} · 置信度${esc(v.confidence)}${v.change ? ' · ' + esc(v.change) : ''}</span></div>`).join('')}</div>` : '';
    const url = UI.safeUrl(o.url), home = UI.safeUrl(o.homepage);
    const docs = o.docs || [];
    const acts = docs.map((d, i) => `<button class="btn${i === 0 ? ' pri' : ''}" type="button" data-bf-doc="${i}">看 ${esc(d.label)}</button>`).join('') +
      (url ? `<a class="btn${docs.length ? '' : ' pri'}" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(o.openLabel || '打开原文')} ↗</a>` : '') +
      (home && home !== url ? `<a class="btn" href="${esc(home)}" target="_blank" rel="noopener noreferrer">项目主页 ↗</a>` : '') +
      (o.ask ? `<button class="btn" type="button" data-gu-say="${esc(o.ask)}">问专家</button>` : '') +
      (o.room && window.EeeyseRooms ? `<button class="btn" type="button" data-room-pin="${esc(o.room)}" data-room-title="${esc(o.title)}" title="新开一间研讨室，自动钉入这个条目">开研讨室讨论</button>` : '');
    return `<div class="bf-card"><div class="bf-body">
      <div class="bf-l"><div class="bf-h">${o.catLabel ? `<span class="cchip ${esc(o.catCls || 'c-agent')}">${esc(o.catLabel)}</span>` : ''}
          <span class="bf-n" title="${esc(o.title)}">${name(o.title)}</span>
          <button class="bf-x" type="button" data-bf-close aria-label="收起"><svg viewBox="0 0 24 24"><path d="M6 15l6-6 6 6"/></svg></button></div>
        ${left}
        ${o.cardNote ? `<div class="gu-call warn"><b>速读卡被审校撤回</b>${esc(o.cardNote)}</div>` : ''}
        ${o.topics && o.topics.length ? `<div class="gu-tg bf-tp">${o.topics.slice(0, 12).map(t => `<i>${esc(t)}</i>`).join('')}</div>` : ''}</div>
      <div class="bf-r">${spark(o.series, 300, 64, 'bspark bf-sp')}${o.series && o.series.length > 1 && o.seriesLabel ? `<div class="bf-sl">${esc(o.seriesLabel)}</div>` : ''}
        ${fit('适合', c.audience)}${fit('门槛', c.caution)}
        ${cells ? `<div class="bf-g">${cells}</div>` : ''}${rev}
        <div class="bf-a">${acts}</div></div>
    </div>${docs.map((d, i) => `<div class="bf-doc" data-bf-box="${i}" hidden><div class="bf-doc-h"><b>${esc(d.label)}</b><span>${esc(d.note || '')}</span></div><div class="md">${d.html}</div></div>`).join('')}</div>`;
  }

  /* 卡片（网格里的）原位展开：面板插在同一行最后一张卡之后、占满整行；同一时间只展开一个 */
  let cur = null;
  function collapseInline() {
    if (!cur) return;
    const c = cur; cur = null;
    c.el.classList.remove('on'); c.el.setAttribute('aria-expanded', 'false');
    c.box.remove();
    if (c.opts.onCollapse) c.opts.onCollapse();
  }
  function anchorOf(el) {
    const host = el.closest('[data-xp-anchor]');          // 类内增长小标签、焦点卡按钮：插在整组之后（和原日报一致）
    if (host) return host;
    const p = el.parentElement;
    if (p && getComputedStyle(p).display === 'grid') {
      let last = el;
      [...p.children].forEach(c => { if (!c.classList.contains('bf-inline') && Math.abs(c.offsetTop - el.offsetTop) < 4) last = c; });
      return last;
    }
    return el;
  }
  async function inline(el, load, opts) {
    opts = opts || {};
    if (cur && cur.el === el) return collapseInline();
    collapseInline();
    const box = document.createElement('div');
    box.className = 'bf-inline';
    box.innerHTML = '<div class="bf-card"><div class="bf-body"><span class="note">加载中…</span></div></div>';
    anchorOf(el).after(box);
    el.classList.add('on'); el.setAttribute('aria-expanded', 'true');
    cur = { el, box, opts };
    if (opts.onOpen) opts.onOpen();
    try {
      const html = await load();
      if (cur && cur.box === box) box.innerHTML = html;
    } catch (err) {
      if (cur && cur.box === box) box.innerHTML = `<div class="gu-call warn">${esc(err.message)}</div>`;
    }
    if (opts.scroll !== false) setTimeout(() => box.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 60);
  }

  /* 面板里的交互：看文档 / 收起。onClose(li) 由调用方处理收起行；原位展开的卡片面板在这里收起 */
  function handle(e, onClose) {
    if (e.__bf) return e.__bf === 'y';                 // 同一次点击只处理一次（页面上有多层代理）
    e.__bf = 'n';
    const doc = e.target.closest('[data-bf-doc]');
    if (doc) {
      const card = doc.closest('.bf-card'), box = card.querySelector(`[data-bf-box="${doc.dataset.bfDoc}"]`);
      card.querySelectorAll('[data-bf-box]').forEach(b => { if (b !== box) b.hidden = true; });
      card.querySelectorAll('[data-bf-doc]').forEach(b => { if (b !== doc) b.textContent = b.textContent.replace(/^收起/, '看'); });
      box.hidden = !box.hidden;
      doc.textContent = (box.hidden ? '看 ' : '收起 ') + doc.textContent.replace(/^(看|收起)\s*/, '');
      if (!box.hidden) setTimeout(() => box.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 40);
      e.__bf = 'y';
      return true;
    }
    if (e.target.closest('[data-bf-close]')) {
      e.__bf = 'y';
      if (e.target.closest('.bf-inline')) collapseInline(); else onClose && onClose(e.target.closest('.rdet'));
      return true;
    }
    return false;
  }
  return { spark, name, langDot, medal, panel, handle, inline, collapseInline, fmt, short };
})();
