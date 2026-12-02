/* eeeyse 领域热点（《领域热点-设计》）：每日简报、话题卡、来源与交付、提交线索；今日概览顶部的前 3 个话题。
   依赖 genui.js、brief.js。「问专家」按钮发到群聊（chat.js 处理 [data-gu-say]），「开研讨室」走研讨室接口。 */
window.EeeyseHot = (function () {
  'use strict';
  const UI = () => window.EeeyseUI, esc = s => window.EeeyseUI.esc(s);
  const VC = { primary: 'v-primary', relayed: 'v-relayed', disputed: 'v-disputed', corrected: 'v-corrected' };
  const LC = { new: 'l-new', rising: 'l-up', steady: 'l-flat', cooling: 'l-down', reversed: 'l-rev' };
  const TIER = { 1: '一手出处', 2: '专业媒体', 3: '社区讨论', 4: '榜单评测' };
  const KIND = { paper: '论文', official: '官方', media: '媒体', community: '社区', leaderboard: '榜单', repo: '代码仓库' };
  const S = { el: null, wid: '', api: null, toast: null, data: null, timer: null, open: new Set(), day: null };
  const base = () => `/api/w/${encodeURIComponent(S.wid)}/hot`;
  const t16 = s => String(s || '').slice(5, 16).replace('T', ' ');

  function badges(t) {
    return `<span class="vb ${VC[t.verify] || ''}" title="核实状态">${esc(t.verify_label)}</span><span class="lb ${LC[t.lifecycle] || ''}">${esc(t.lifecycle_label)}</span>`;
  }
  function sources(list) {
    const by = {};
    list.forEach(s => (by[s.tier] = by[s.tier] || []).push(s));
    return Object.keys(by).sort().map(k => `<div class="hs-g"><b>${TIER[k]}</b><ul>${by[k].map(s => {
      const u = UI().safeUrl(s.url);
      return `<li>${s.ref ? `<span class="hs-ref">${esc(s.ref)}</span>` : ''}<span class="hs-src">${esc(s.source)}${s.listed ? '' : ' <em>未列入清单</em>'}</span>
        ${u ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(s.title)} ↗</a>` : `<span>${esc(s.title)}</span>`}
        <span class="note">${esc(s.period)}${s.origin === 'user' ? ' · 用户线索' : s.origin === 'internal' ? ' · 来自日报' : ''}${s.metrics && s.metrics.delta != null ? ` · 增星 +${esc(s.metrics.delta)}` : ''}</span>
        ${s.summary ? `<p>${esc(s.summary)}</p>` : ''}</li>`;
    }).join('')}</ul></div>`).join('');
  }
  function topic(t) {
    const c = t.card, on = S.open.has(t.topic_id);
    const claim = c && c.claim ? `<dl class="gu-kv ht-claim">${[['stated', '流传的说法'], ['actual', '实际是什么'], ['who', '谁做的'], ['method', '方法'], ['missing', '还差什么']]
      .map(([k, l]) => `<div><dt>${l}</dt><dd>${esc(c.claim[k] || '—')}</dd></div>`).join('')}</dl>` : '';
    const cm = t.comment ? `<div class="ht-ex">${UI().av('expert', '专')}<div><b>专家点评</b><p><em>可信度</em>${esc(t.comment.credibility)}</p><p><em>意味着</em>${esc(t.comment.meaning)}</p><p><em>和你</em>${esc(t.comment.for_you)}</p></div></div>` : '';
    const rv = !t.review.ok ? `<div class="gu-call warn"><b>话题卡没有通过审校，已撤回</b>${(t.review.issues || []).map(esc).join('；') || '—'}。下面只列出来源。</div>` : '';
    return `<article class="ht${on ? ' on' : ''}" data-ht="${t.topic_id}">
      <div class="ht-h"><span class="ht-rank">${t.rank}</span>
        <div class="ht-m"><div class="ht-b">${badges(t)}<span class="note">${esc(t.reason)}</span></div>
          <h3>${esc(t.title)}</h3><p class="ht-one">${c ? esc(c.one_line) : '<span class="note">话题卡已撤回，展开查看来源</span>'}</p></div>
        <div class="ht-heat"><b>${esc(t.heat)}</b><small>热度</small>${window.EeeyseBrief ? window.EeeyseBrief.spark(t.series, 76, 22, 'bspark') : ''}</div></div>
      ${on ? `<div class="ht-d">${rv}${c ? `<div class="ht-g"><div><h4>发生了什么</h4><p>${esc(c.what_happened)}</p></div><div><h4>为什么重要</h4><p>${esc(c.why_matters)}</p></div></div>
          <h4>主张拆解</h4>${claim}` : ''}${cm}
        <h4>来源 <span class="note">${t.sources.length} 条，按层级分组</span></h4><div class="hs">${sources(t.sources)}</div>
        <div class="gu-acts"><button type="button" data-hot-room="${t.topic_id}">开研讨室深入研究</button>
          <button type="button" data-gu-say="${esc('@领域专家 关于热点「' + t.title + '」，结合我的画像说说它可信吗、和我有什么关系？')}">问专家</button></div></div>` : ''}
    </article>`;
  }
  function panel(d) {
    const req = d.request, b = d.brief;
    const srcRows = d.sources.map(s => `<tr><td><label><input type="checkbox" data-hot-src="${esc(s.id)}" ${s.enabled ? 'checked' : ''}> ${esc(s.name)}</label>${s.note ? `<div class="note">${esc(s.note)}</div>` : ''}</td>
        <td>${esc(s.tier_label)}</td><td>${esc(KIND[s.kind] || s.kind)}</td><td>${s.internal ? '<span class="note">eeeyse 内部</span>' : UI().safeUrl(s.home) ? `<a href="${esc(s.home)}" target="_blank" rel="noopener noreferrer">主页 ↗</a>` : '—'}</td></tr>`).join('');
    const reqHtml = req ? `<div class="kvl"><span>热点需求单</span><b>${esc(req.id)}</b><span class="note">${req.status === 'delivering' ? '已开始交付' : '已发出，等待数据获取一侧交付'} · ${req.sources} 个来源 · 更新于 ${esc(t16(req.updated_at))}</span></div>
        <div class="note">需求单文件（含令牌，仅本机可读）：<code>${esc(req.outbox_file)}</code></div>`
      : `<div class="note">还没有发出热点需求单。发出后，数据获取一侧按来源清单交付信号；eeeyse 自己不抓取。</div><button class="btn sm pri" type="button" data-hot-issue>发出热点需求单</button>`;
    const bat = d.batches.length ? `<ul class="hb">${d.batches.map(x => `<li><span class="wst ${x.status === 'accepted' ? 'st-active' : 'st-archived'}">${x.status === 'accepted' ? '已入库' : '拒收'}</span>
        <b>${esc(x.period)}</b> ${esc(x.signals)} 条 <span class="note">${esc(t16(x.received_at))}${x.errors.length ? ' · ' + esc(x.errors.join('；')) : ''}</span></li>`).join('')}</ul>` : '<div class="note">还没有收到信号批次。</div>';
    return `<details class="gsec hp" style="--span:12" ${b ? '' : 'open'}><summary><span class="ed-eb"><span>SOURCES</span></span><b>来源、交付与线索</b>
        <span class="note">${d.sources.filter(s => s.enabled).length} / ${d.sources.length} 个来源启用 · 今天收到 ${d.signals_today} 条信号</span></summary>
      <div class="hp-g"><div><h4>交付状态</h4>${reqHtml}<h4>最近批次</h4>${bat}
          <h4>提交线索</h4><form class="hp-tip" data-hot-tip><input class="inp" name="title" maxlength="300" placeholder="标题（必填）：例如「某团队称 AI 验证了某个证明」" required>
            <input class="inp" name="source" maxlength="80" placeholder="来源：在哪里看到的"><input class="inp" name="url" maxlength="1000" placeholder="链接（选填，eeeyse 不会打开它）">
            <textarea class="inp ta" name="text" maxlength="4000" placeholder="要点：原文怎么说的（数字照原文）"></textarea><button class="btn sm pri" type="submit">提交线索</button></form></div>
        <div><h4>来源清单 <span class="note">一手出处 3 · 专业媒体 2 · 榜单评测 1.5 · 社区讨论 1（权重）</span></h4>
          <div class="tblw"><table class="htbl"><thead><tr><th>来源</th><th>层级</th><th>类型</th><th>主页</th></tr></thead><tbody>${srcRows || '<tr><td colspan="4" class="note">还没有来源，在下面添加。</td></tr>'}</tbody></table></div>
          <form class="hp-add" data-hot-add><input class="inp" name="name" maxlength="80" placeholder="添加来源名称" required>
            <select class="inp" name="tier">${[1, 2, 3, 4].map(k => `<option value="${k}">${TIER[k]}</option>`).join('')}</select>
            <select class="inp" name="kind">${Object.entries(KIND).map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>
            <input class="inp" name="home" maxlength="300" placeholder="主页（选填）"><button class="btn sm" type="submit">添加</button></form></div></div></details>`;
  }
  function render() {
    const d = S.data, b = d.brief, el = S.el;
    const gen = d.generating ? `<div class="gen" role="status"><span class="ring"></span>正在生成热点：聚类信号 → 计算热度 → 写话题卡 → 审校核对 → 专家点评，约 1–4 分钟…</div>` : '';
    const chips = d.days.length > 1 ? `<div class="rdays">${d.days.slice(0, 14).map(x => `<button type="button" class="chipbtn${b && x === b.day ? ' on' : ''}" data-hot-day="${esc(x)}">${esc(x.slice(5))}</button>`).join('')}</div>` : '';
    const isToday = b && b.day === d.today;
    const head = `<section class="gsec hh" style="--span:12"><div class="hh-row"><div><div class="ed-eb"><span>HOT</span><i></i>${b ? esc(b.day) : esc(d.today)}<i></i>${b ? b.topics.length + ' 个话题' : '还没有简报'}${b ? `<i></i>${b.stats.signals} 条信号 · ${b.stats.sources} 个发布方` : ''}</div>
        <h2>${b && b.headline ? esc(b.headline) : b && b.topics.length ? '今日领域热点' : '领域热点'}</h2>
        <p class="note">话题按核实状态分组、组内按热度排序：有原始出处的在前，仅有转述的在后。热度由独立来源数、来源层级、增速和相关性计算。</p></div>
      <div class="row"><button class="btn sm pri" type="button" data-hot-gen ${d.generating ? 'disabled' : ''}>${isToday ? '重新生成今日热点' : '生成今日热点'}</button></div></div>${chips}${gen}
      ${b && b.meta && (b.meta.review_error || b.meta.expert_error) ? `<div class="gu-call warn"><b>部分步骤没有完成</b>${esc([b.meta.review_error, b.meta.expert_error].filter(Boolean).join('；'))}</div>` : ''}</section>`;
    const body = b && b.topics.length ? `<div class="hts">${b.topics.map(topic).join('')}</div>`
      : `<section class="gsec" style="--span:12"><div class="rm-empty"><b>${b ? '这一天没有可报道的热点' : '还没有热点简报'}</b>
          <p>${b && b.note ? esc(b.note) : '热点来自三个入口：数据获取一侧按需求单交付的信号、你提交的线索' + (d.is_main ? '、GitHub 日报的增长榜' : '') + '。有信号后点「生成今日热点」，或等每天 10 点后自动生成。'}</p></div></section>`;
    el.innerHTML = head + body + panel(d);
    clearTimeout(S.timer);
    if (d.generating) S.timer = setTimeout(load, 4000);
  }
  async function load(day) {
    if (day !== undefined) S.day = day;
    try { S.data = await S.api('GET', base() + (S.day ? '?day=' + encodeURIComponent(S.day) : '')); render(); }
    catch (e) { S.el.innerHTML = `<div class="gu-call warn"><b>读取热点失败</b>${esc(e.message)}</div>`; }
  }
  async function onClick(e) {
    const t = e.target;
    const tg = t.closest('[data-hot-gen]');
    if (tg) { tg.disabled = true; try { await S.api('POST', base() + '/generate'); S.day = null; S.toast('已开始生成热点'); } catch (err) { S.toast(err.message, true); } return load(); }
    const dy = t.closest('[data-hot-day]'); if (dy) return load(dy.dataset.hotDay);
    const is = t.closest('[data-hot-issue]'); if (is) { try { await S.api('POST', base() + '/request'); S.toast('已发出热点需求单'); } catch (err) { S.toast(err.message, true); } return load(); }
    const rm = t.closest('[data-hot-room]');
    if (rm) {
      rm.disabled = true;
      try { const r = await S.api('POST', base() + `/topics/${rm.dataset.hotRoom}/room` + (S.data.brief ? '?day=' + S.data.brief.day : '')); location.href = `/w/${encodeURIComponent(S.wid)}/r/${encodeURIComponent(r.id)}`; }
      catch (err) { rm.disabled = false; S.toast(err.message, true); }
      return;
    }
    const card = t.closest('[data-ht]');
    if (card && !t.closest('a,button,input,form,details')) { const id = +card.dataset.ht; S.open.has(id) ? S.open.delete(id) : S.open.add(id); render(); }
  }
  async function onChange(e) {
    const c = e.target.closest('[data-hot-src]'); if (!c) return;
    try { const r = await S.api('POST', base() + '/sources/' + encodeURIComponent(c.dataset.hotSrc), { enabled: c.checked }); S.data.sources = r.sources; S.toast(c.checked ? '已启用' : '已停用；需求单已更新'); }
    catch (err) { c.checked = !c.checked; S.toast(err.message, true); }
  }
  async function onSubmit(e) {
    const f = e.target;
    if (f.matches('[data-hot-tip]')) {
      e.preventDefault();
      try { await S.api('POST', base() + '/signals', { title: f.title.value.trim(), source: f.source.value.trim(), url: f.url.value.trim(), text: f.text.value.trim() }); S.toast('线索已提交，下次生成热点时会用到'); load(); }
      catch (err) { S.toast(err.message, true); }
    } else if (f.matches('[data-hot-add]')) {
      e.preventDefault();
      try { const r = await S.api('POST', base() + '/sources', { name: f.name.value.trim(), tier: +f.tier.value, kind: f.kind.value, home: f.home.value.trim() }); S.data.sources = r.sources; render(); S.toast('已添加来源'); }
      catch (err) { S.toast(err.message, true); }
    }
  }
  function mount(el, opts) {
    const first = S.el !== el;
    Object.assign(S, { el, wid: opts.wid, api: opts.api, toast: opts.toast });
    if (first) { el.addEventListener('click', onClick); el.addEventListener('change', onChange); el.addEventListener('submit', onSubmit); }
    if (!el.innerHTML) el.innerHTML = '<div class="note pad">加载中…</div>';
    return load();
  }
  /* 今日概览顶部：最近一期的前 3 个话题 */
  async function strip(el, opts) {
    try {
      const d = await opts.api('GET', `/api/w/${encodeURIComponent(opts.wid)}/hot`), b = d.brief;
      if (!b || !b.topics.length) { el.hidden = true; return; }
      el.innerHTML = `<div class="hst"><div class="hst-h"><span class="ed-eb"><span>HOT</span><i></i>${esc(b.day)}</span><b>今日热点</b><a href="#hot" data-tab-link="hot">看全部 ${b.topics.length} 个 →</a></div>
        <div class="hst-l">${b.topics.slice(0, 3).map(t => `<a class="hst-i" href="#hot" data-tab-link="hot"><div>${badges(t)}</div><b>${esc(t.title)}</b><span>${t.card ? esc(t.card.one_line) : ''}</span></a>`).join('')}</div></div>`;
      el.hidden = false;
    } catch (e) { el.hidden = true; }
  }
  return { mount, strip };
})();
