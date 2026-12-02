/* eeeyse 生成式 UI 渲染器：把 Agent 返回的结构化组件渲染成 HTML（群聊与首页共用）。
   组件已在服务端白名单清洗，这里仍全部转义、链接只允许 http(s)。 */
window.EeeyseUI = (function () {
  'use strict';
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const safeUrl = u => /^https?:\/\//i.test(String(u || '')) ? String(u) : '';
  const txt = s => esc(s).replace(/\n/g, '<br>');
  const tone = v => /^\s*\+/.test(String(v)) ? 'up' : /^\s*[-−]\d/.test(String(v)) ? 'down' : '';   // 带 + 的是增长，标绿
  const HUE = { concierge: 232, steward: 160, analyst: 200, editor: 28, expert: 280, reviewer: 350, operator: 100, architect: 48 };
  const av = (role, name, cls) => `<span class="gu-av${cls ? ' ' + cls : ''}" style="--h:${HUE[role] ?? 220}">${esc((name || role || '?').slice(0, 1))}</span>`;

  function card(c, i) {
    const u = safeUrl(c.url);
    const head = u ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(c.title)}<span class="gu-ext">↗</span></a>` : esc(c.title);
    // data-brief：任务页能对应到具体项目时，点卡片在原位展开速读面板（和原日报一样）
    return `<article class="gu-card" style="--i:${i}" data-brief="${esc(c.title)}" data-brief-url="${esc(u)}"><div class="gu-ct">${head}</div>
      ${c.subtitle ? `<div class="gu-cs">${esc(c.subtitle)}</div>` : ''}
      ${c.metrics && c.metrics.length ? `<div class="gu-cm">${c.metrics.map(m => `<span><b class="${tone(m.value)}">${esc(m.value)}</b>${esc(m.label)}</span>`).join('')}</div>` : ''}
      ${c.note ? `<div class="gu-cn">${txt(c.note)}</div>` : ''}
      ${c.tags && c.tags.length ? `<div class="gu-tg">${c.tags.map(t => `<i>${esc(t)}</i>`).join('')}</div>` : ''}</article>`;
  }
  function block(b) {
    const title = b.title && b.type !== 'callout' ? `<div class="gu-bt">${esc(b.title)}</div>` : '';
    switch (b.type) {
      case 'text': return `<p class="gu-p">${txt(b.text)}</p>`;
      case 'callout': return `<div class="gu-call ${esc(b.tone)}">${b.title ? `<b>${esc(b.title)}</b>` : ''}${txt(b.text)}</div>`;
      case 'stats': return title + `<div class="gu-stats">${b.items.map(s => `<div class="gu-st ${esc(s.tone || 'flat')}">
          <span class="gu-sl">${esc(s.label)}</span><b class="gu-sv">${esc(s.value)}</b>
          ${s.delta ? `<em class="gu-sd">${esc(s.delta)}</em>` : ''}${s.hint ? `<small class="gu-sh">${esc(s.hint)}</small>` : ''}</div>`).join('')}</div>`;
      case 'cards': return title + `<div class="gu-cards">${b.items.map(card).join('')}</div>`;
      case 'table': return title + `<div class="gu-tw"><table><thead><tr>${b.columns.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead>
        <tbody>${b.rows.map(r => `<tr>${r.map(c => `<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
      case 'tags': return title + `<div class="gu-tg">${b.items.map(t => `<i>${esc(t)}</i>`).join('')}</div>`;
      case 'kv': return title + `<dl class="gu-kv">${b.items.map(i => `<div><dt>${esc(i.label)}</dt><dd>${esc(i.value)}</dd></div>`).join('')}</dl>`;
      case 'list': { const t = b.ordered ? 'ol' : 'ul'; return title + `<${t} class="gu-l">${b.items.map(i => `<li>${esc(i)}</li>`).join('')}</${t}>`; }
      case 'actions': return `<div class="gu-acts">${b.items.map(a => `<button type="button" data-gu-say="${esc(a.prompt)}" title="${esc(a.prompt)}">${esc(a.label)}</button>`).join('')}</div>`;
      default: return '';
    }
  }
  const blocks = list => (list || []).map(block).join('');
  return { esc, safeUrl, txt, HUE, av, block, blocks };
})();
