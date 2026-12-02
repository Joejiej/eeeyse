/* eeeyse 自动构建的任务：构建进度、需求单与交付方式、批次、试跑检查、专家聘用讨论；通用成果（信息流 / 排行）。
   依赖 genui.js、report.js（专家日评渲染）。 */
window.EeeyseBuild = (function () {
  'use strict';
  const UI = window.EeeyseUI, esc = UI.esc;
  const t = s => s ? String(s).slice(0, 16).replace('T', ' ') : '—';
  const ST = { done: ['完成', 'ok'], running: ['进行中', 'run'], waiting: ['等待中', 'wait'], pending: ['未开始', ''],
               failed: ['失败，稍后自动重试', 'bad'], blocked: ['已停下', 'bad'] };
  const TYPE = { string: '文本', text: '长文本', int: '整数', float: '数值', url: '链接', datetime: '时间', 'string[]': '文本列表' };
  const sec = (title, sub, body, span, extra) => `<section class="gsec rsec" style="--span:${span || 12}">
    <header class="gsec-h"><h2>${title}</h2>${sub ? `<span class="note">${sub}</span>` : ''}${extra || ''}</header>${body}</section>`;

  // ---------------- 构建
  function steps(b) {
    const blocked = b.steps.some(s => s.status === 'blocked' || s.status === 'failed');
    return `<ol class="bsteps">${b.steps.map((s, i) => { const [label, cls] = ST[s.status] || [s.status, ''];
      return `<li class="bs ${cls}"><i>${s.status === 'done' ? '✓' : s.status === 'running' ? '<span class="ring"></span>' : i + 1}</i>
        <div><b>${esc(s.label)}</b><span class="bst">${esc(label)}${s.attempts > 1 ? ` · 第 ${s.attempts} 次` : ''} · ${esc(t(s.updated_at).slice(5))}</span>
        ${s.detail ? `<p>${esc(s.detail)}</p>` : ''}</div></li>`; }).join('')}</ol>
      ${blocked ? `<div class="gu-acts"><button type="button" data-build="retry">重试停下的步骤</button></div>` : ''}`;
  }
  function moduleDef(m) {
    if (!m) return '<div class="note">架构师还没有给出模块定义。</div>';
    const s = m.spec, e = s.entity;
    return `<div class="bmod"><div class="bmh"><span class="wst ${s.kind === 'ranked' ? 'st-active' : 'st-charter'}">${s.kind === 'ranked' ? '排行型' : '信息流型'}</span>
        <b>${esc(s.name)}</b><span class="note">跟踪对象：${esc(e.name)} · 主键 <code>${esc(e.key)}</code> · v${m.version}</span></div>
      <p class="note">${esc(s.rationale)}</p>
      <div class="gu-tw"><table><thead><tr><th>字段</th><th>类型</th><th>必填</th><th>说明</th></tr></thead><tbody>
        ${s.fields.map(f => `<tr><td><code>${esc(f.name)}</code>${f.name === e.key ? ' <em class="kchip">主键</em>' : ''}</td><td>${esc(TYPE[f.type] || f.type)}</td>
          <td>${f.required ? '是' : ''}</td><td class="wrap">${esc(f.desc)}</td></tr>`).join('')}</tbody></table></div>
      <dl class="gu-kv">
        ${s.metrics.length ? `<div><dt>指标</dt><dd>${s.metrics.map(x => esc(x.label + '（' + x.name + '）')).join('、')}</dd></div>` : ''}
        <div><dt>分类</dt><dd>${s.categories.map(c => esc(c.label)).join('、')}</dd></div>
        ${s.attachments.length ? `<div><dt>附件</dt><dd>${s.attachments.map(a => esc(`${a.label}（${a.name}，≤${a.max_kb} KB）`)).join('、')}</dd></div>` : ''}
        <div><dt>校验</dt><dd>每批至少 ${s.checks.min_items} 条；比上一批下降不超过 ${s.checks.max_drop_pct}%</dd></div>
        <div><dt>节奏</dt><dd>${esc({ daily: '每天', weekdays: '工作日', weekly: '每周' }[s.cadence.freq] || s.cadence.freq)} ${esc(s.cadence.at)}</dd></div>
        <div><dt>速读卡</dt><dd>${s.cards.fields.map(esc).join('、')}</dd></div>
      </dl></div>`;
  }
  function request(r) {
    if (!r) return '<div class="note">需求单还没有发出。</div>';
    const d = r.spec.delivery;
    const stl = { issued: '已发出，等待接单', accepted: '已接单', delivering: '交付中', unable: '对方回复无法满足', cancelled: '已作废' }[r.status] || r.status;
    return `<div class="breq"><div class="bmh"><b>${esc(r.id)}</b><span class="wst ${r.status === 'unable' ? 'st-archived' : r.status === 'delivering' ? 'st-active' : 'st-waiting_data'}">${esc(stl)}</span>
        <span class="note">发出于 ${esc(t(r.issued_at))}${r.note ? ' · 对方说明：' + esc(r.note) : ''}</span></div>
      <p class="note">需求单只描述需要什么数据；数据从哪里来、怎么取，由数据获取一侧负责。对方任选一种方式交付，批次格式都是 <code>eeeyse.batch/1</code>。</p>
      <dl class="gu-kv">
        <div><dt>需求单文件</dt><dd><code>${esc(r.outbox_file || '')}</code>（含令牌，仅本机用户可读）</dd></div>
        <div><dt>推送</dt><dd><code>${esc(d.push.method)} ${esc(d.push.url)}</code>，令牌放在 <code>${esc(d.push.header)}</code></dd></div>
        <div><dt>文件</dt><dd><code>${esc(d.file.dir)}</code>：${d.file.files.map(esc).join('、')}</dd></div>
        <div><dt>回报状态</dt><dd><code>${esc(d.status.method)} ${esc(d.status.url)}</code></dd></div>
        ${r.spec.hints.user_sources.length ? `<div><dt>你提供的来源</dt><dd>${r.spec.hints.user_sources.map(esc).join('、')}</dd></div>` : ''}
      </dl></div>`;
  }
  function batches(list) {
    if (!list.length) return '<div class="note">还没有收到数据批次。</div>';
    return `<div class="gu-tw"><table><thead><tr><th>批次</th><th>数据日期</th><th>方式</th><th>状态</th><th>条目</th><th>说明</th></tr></thead><tbody>
      ${list.map(b => `<tr><td><code>${esc(b.id)}</code></td><td>${esc(b.period)}</td><td>${b.via === 'push' ? '推送' : '文件'}</td>
        <td><span class="wst ${b.status === 'accepted' ? 'st-active' : 'st-archived'}">${b.status === 'accepted' ? '已收下' : '已拒收'}</span></td>
        <td>${b.items}</td><td class="wrap">${esc([...b.errors, ...b.warnings].slice(0, 3).join('；'))}</td></tr>`).join('')}</tbody></table></div>`;
  }
  function runs(list) {
    if (!list.length) return '<div class="note">还没有运行过。首批数据到达后会自动试跑。</div>';
    return list.map(r => `<div class="brun"><div class="bmh"><b>${r.kind === 'trial' ? '试跑' : '每日运行'} · ${esc(r.period)}</b>
        <span class="wst ${r.status === 'done' ? 'st-active' : r.status === 'running' ? 'st-waiting_data' : 'st-archived'}">${{ done: '完成', running: '运行中', failed: '有步骤失败' }[r.status] || esc(r.status)}</span>
        <span class="note">${esc(t(r.started_at))}</span></div>
      <div class="gu-tg">${Object.entries(r.steps).map(([k, v]) => `<i class="${v.ok ? 'okc' : 'badc'}" title="${esc(v.error || v.detail || '')}">${esc({ data: '数据', classify: '分类', cards: '速读卡', review: '审校', expert: '专家日评', home: '今日概览' }[k] || k)} ${v.ok ? '✓' : '✕'}</i>`).join('')}</div>
      ${r.checks ? `<ul class="chk">${r.checks.map(c => `<li class="${c.ok ? 'ok' : 'bad'}"><b>${esc(c.name)}</b><span>${esc(c.detail)}</span></li>`).join('')}</ul>` : ''}</div>`).join('');
  }
  function expert(x) {
    if (!x) return '';
    const disc = x.discussion && x.discussion.length ? `<details class="bdisc"><summary>查看聘用讨论（${x.discussion.length} 轮）</summary>
      ${x.discussion.map(d => `<div class="bdm ${d.who}">${UI.av(d.who, d.who === 'expert' ? '专' : '主管')}<div><b>${esc(d.stage)}</b>${disc1(d.content)}</div></div>`).join('')}
      ${x.decisions.length ? `<div class="gu-call info"><b>主管的定稿说明</b><ul class="gu-l">${x.decisions.map(s => `<li>${esc(s)}</li>`).join('')}</ul></div>` : ''}</details>` : '';
    return `<div class="bexp"><div class="bmh">${UI.av('expert', '专')}<b>${esc(x.name)}</b><span class="wst ${x.status === 'active' ? 'st-active' : 'st-waiting_data'}">${x.status === 'active' ? '在岗' : '待聘用'}</span>
        <span class="note">${esc(x.domain)}</span></div>
      ${x.skills.length ? `<div class="gu-tg">${x.skills.map(s => `<i title="${esc(s.desc)}">${esc(s.name)}</i>`).join('')}</div>` : ''}${disc}</div>`;
  }
  function disc1(c) {
    if (!c || typeof c !== 'object') return `<p>${esc(c)}</p>`;
    const rows = [];
    for (const [k, v] of Object.entries(c.job || c)) {
      const label = { title: '岗位', domain: '领域', responsibilities: '职责', typical_questions: '典型问题', out_of_scope: '不负责', style: '写作风格',
        understanding: '理解', boundary_questions: '边界疑问', additions: '建议补充', first_focus: '先看什么', decisions: '定稿说明' }[k] || k;
      rows.push(`<div><dt>${esc(label)}</dt><dd>${Array.isArray(v) ? v.map(esc).join('；') : esc(v)}</dd></div>`);
    }
    return `<dl class="gu-kv">${rows.join('')}</dl>`;
  }
  function build(b) {
    return `<div class="bento">
      ${sec('构建进度', '确认说明书后自动推进；卡住时会写明原因', steps(b), 12)}
      ${sec('团队与专家', '', expert(b.expert), 6)}
      ${sec('试跑与运行', '试跑通过自动检查后上线', runs(b.runs), 6)}
      ${sec('模块定义', '由架构师根据说明书生成，并通过校验器', moduleDef(b.module), 12)}
      ${sec('需求单与数据交付', '交给数据获取一侧', request(b.request), 12)}
      ${sec('收到的数据批次', '', batches(b.batches), 12)}
    </div>`;
  }

  // ---------------- 通用成果
  const fmt = n => n == null ? '—' : Number(n).toLocaleString('en-US', { maximumFractionDigits: 2 });
  let FEED = null;                                 // 当前成果页的数据（详情用：主指标、指标名）
  function row(it, f, rank) {
    const BR = window.EeeyseBrief, pm = f.primary && it.metrics[f.primary];
    const right = pm ? `<span class="dlc">${pm.delta != null ? (pm.delta >= 0 ? '+' : '') + fmt(pm.delta) : fmt(pm.value)}</span><span class="rp">${pm.delta != null ? BR.short(pm.value) : ''}</span>`
      : `<span class="rp">${esc((it.time || '').slice(0, 10))}</span>${it.relevance != null ? `<span class="rp">相关 ${Math.round(it.relevance * 100)}%</span>` : ''}`;
    return `<li class="rrow" data-item="${esc(it.key)}" tabindex="0" role="button" aria-expanded="false">
      <span class="rkb${rank ? BR.medal(rank) : ''}">${rank || (it.new ? '<em class="newdot" title="本期新增"></em>' : '·')}</span>
      <span class="rm"><b>${BR.name(it.title)}${it.card ? '' : '<i class="pdot" title="速读待补"></i>'}</b><small class="${it.card ? '' : 'raw'}">${esc((it.card && it.card.tagline) || it.summary || '')}</small></span>
      <span class="rmeta"><span class="cchip c-agent">${esc(it.category_label)}</span>${it.new && rank ? '<span class="mv new">本期新增</span>' : ''}</span>
      <span class="rsp">${BR.spark(it.spark, 64, 20)}</span>
      <span class="rr">${right}</span><span class="rx" aria-hidden="true">›</span></li>`;
  }
  function itemDetail(d) {
    const BR = window.EeeyseBrief, f = FEED || {}, mlabel = {};
    (f.metrics || []).forEach(m => mlabel[m.name] = m.label);
    const primary = f.primary && d.series[f.primary] ? f.primary : Object.keys(d.series)[0];
    const m = [];
    Object.entries(d.series).forEach(([name, s]) => {
      const v = s[s.length - 1][1], pv = s.length > 1 ? s[s.length - 2][1] : null;
      m.push([mlabel[name] || name, BR.short(v)]);
      if (pv != null && name === primary) m.push([(mlabel[name] || name) + '变化', `${v - pv >= 0 ? '+' : ''}${fmt(v - pv)}` + (pv ? ` · ${((v - pv) / pv * 100 >= 0 ? '+' : '')}${((v - pv) / pv * 100).toFixed(1)}%` : '')]);
    });
    if (d.time) m.push(['时间', String(d.time).slice(0, 10)]);
    m.push(['首次出现', d.first_seen]);
    if (d.relevance != null) m.push(['与你相关', Math.round(d.relevance * 100) + '%']);
    const skip = new Set(['title', 'url', 'summary', ...Object.keys(d.series)]);
    Object.entries(d.fields).forEach(([k, v]) => {
      if (v == null || v === '' || skip.has(k) || v === d.title || v === d.url || v === d.summary) return;
      const t = Array.isArray(v) ? v.join('、') : String(v);
      if (t.length <= 40 && m.length < 12) m.push([k, /^\d{4}-\d{2}-\d{2}T/.test(t) ? t.slice(0, 10) : t]);
    });
    const s = primary ? d.series[primary] : [];
    return BR.panel({
      title: d.title, url: d.url, openLabel: '打开原文', catLabel: d.category ? (f.categories || []).concat([{ id: 'other', label: '其他' }]).find(c => c.id === d.category)?.label || d.category : '',
      card: d.card_status === 'approved' ? d.card : null, desc: d.summary, descLabel: '原始摘要',
      pendingNote: d.card_status === 'withdrawn' ? '这条的速读卡没有通过审校，先展示原始摘要与基础信息。' : '只为每期重点条目写速读卡；这条先展示原始摘要与基础信息。',
      cardNote: d.card_status === 'withdrawn' ? ((d.card_review || {}).issues || []).join('；') : '',
      series: s, seriesLabel: s && s.length > 1 ? `${mlabel[primary] || primary} · ${s[0][0].slice(5)} → ${s[s.length - 1][0].slice(5)}` : '',
      metrics: m, docs: d.attachments.map(a => ({ label: a.label, html: a.html, note: `${fmt(a.chars)} 字符${a.truncated ? ' · 超出上限已截断' : ''} · 只读渲染` })),
      ask: '@领域专家 你怎么看「' + d.title + '」？结合我的画像说说值不值得花时间。',
      room: d.key || d.title,
    });
  }
  function feed(f, reviewSt) {
    FEED = f;
    const chips = f.periods.length > 1 ? `<div class="rdays">${f.periods.slice().reverse().slice(0, 14).map(p => `<button type="button" class="chipbtn${p === f.period ? ' on' : ''}" data-fperiod="${esc(p)}">${esc(p)}</button>`).join('')}</div>` : '';
    const names = {}; f.items.forEach(i => names[i.key] = i.title);
    const stats = UI.blocks([{ type: 'stats', items: [
      { label: '本期', value: f.period.slice(5), hint: f.prev ? '上期 ' + f.prev : '第一期' },
      { label: f.entity, value: String(f.items.length), hint: '新增 ' + f.items.filter(i => i.new).length },
      { label: '速读卡', value: String(f.cards), hint: '审校通过' },
      { label: '分类', value: String(f.categories.length) }] }]);
    const tl = f.timeline.length > 1 ? `<div class="rdl">近 ${f.timeline.length} 期条目数</div><div class="tl">${f.timeline.map(x => `<i style="--h:${Math.max(8, 100 * x.items / Math.max(...f.timeline.map(y => y.items)))}%" title="${esc(x.period)} · ${x.items} 条"><span>${esc(x.period.slice(5))}</span></i>`).join('')}</div>` : '';
    const focus = `<ol class="rlist">${f.focus.map((i, n) => row(i, f, n + 1)).join('')}</ol>`;
    const groups = f.categories.map(c => sec(`<span class="cchip c-agent">${esc(c.label)}</span>`, `${c.count} 条`,
      `<ol class="rlist">${f.items.filter(i => i.category === c.id).sort((a, b) => (b.relevance || 0) - (a.relevance || 0)).map(i => row(i, f)).join('')}</ol>`, 6)).join('');
    const uncls = f.items.filter(i => !i.category);
    return `<div class="rtop"><div><div class="rdl">${esc(f.name)} · ${esc(f.period)}</div><p class="note">${f.kind === 'ranked' ? '排行型：按主指标的变化排序' : '信息流型：本期新条目按与你的相关性排序'}</p></div>${chips}</div>
      <div class="bento">${window.EeeyseReport.review(reviewSt, names)}
        ${sec('本期概况', '', stats + tl, 12)}
        ${sec(f.kind === 'ranked' ? '变化最大' : '本期重点', '点开看速读卡、字段与附件', focus, 12)}
        ${groups}${uncls.length ? sec('未分类', `${uncls.length} 条`, `<ol class="rlist">${uncls.map(i => row(i, f)).join('')}</ol>`, 6) : ''}</div>`;
  }
  function bind(root, wid) {
    const cache = {};
    const close = li => { if (!li) return; li.setAttribute('aria-expanded', 'false'); const n = li.nextElementSibling; if (n && n.classList.contains('rdet')) n.remove(); };
    async function toggle(li) {
      if (li.getAttribute('aria-expanded') === 'true') return close(li);
      root.querySelectorAll('.rrow[aria-expanded="true"]').forEach(close);
      li.setAttribute('aria-expanded', 'true');
      const box = document.createElement('li'); box.className = 'rdet'; box.innerHTML = '<div class="bf-card"><div class="bf-body"><span class="note">加载中…</span></div></div>'; li.after(box);
      const key = li.dataset.item;
      try {
        if (!cache[key]) { const r = await fetch(`/api/w/${encodeURIComponent(wid)}/item?key=${encodeURIComponent(key)}`); if (!r.ok) throw new Error('读取失败 ' + r.status); cache[key] = await r.json(); }
        box.innerHTML = itemDetail(cache[key]);
        setTimeout(() => box.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 60);
      } catch (e) { box.innerHTML = `<div class="gu-call warn">${esc(e.message)}</div>`; }
    }
    root.addEventListener('click', e => {
      if (window.EeeyseBrief.handle(e, det => det && close(det.previousElementSibling))) return;
      const li = e.target.closest('.rrow[data-item]'); if (li && root.contains(li)) toggle(li);
    });
    root.addEventListener('keydown', e => { const li = e.target.closest && e.target.closest('.rrow[data-item]'); if (li && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); toggle(li); } });
  }
  return { build, feed, bind, itemDetail, setFeed: f => { FEED = f; } };
})();
