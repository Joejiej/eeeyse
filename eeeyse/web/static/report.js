/* eeeyse 任务成果：日报 / 周报 / 月报（版式参照原 GitHub AI 日报）、专家日评、项目详情。依赖 genui.js、brief.js。
   日报：编号头部 + 关键数字 + 翻页 → 焦点卡 + 今日增长卡片墙 → 专家日评 → 三类分榜（星数比例条 + 类内增长）
        → 全领域总榜 + 构成 → 今日观察 → 口径与方法。
   页面上每个项目（焦点卡、卡片、榜单行、类内增长）点开都在原位下拉同一个速读面板，同一时间只展开一个。 */
window.EeeyseReport = (function () {
  'use strict';
  const UI = window.EeeyseUI, esc = UI.esc;
  const fmt = n => n == null ? '—' : Number(n).toLocaleString('en-US');
  const md = s => s ? s.slice(5, 10) : '';
  const CATC = { model: 'c-model', agent: 'c-agent', semi: 'c-semi' };
  const CAT_NOTE = { model: '模型本体、训练与推理基础设施；多模态、语音、图像/视频生成都在内。', agent: '框架、运行时、MCP、技能、RAG、编码/浏览器操作、评测。',
                     semi: 'AI 是增强项：工作流平台、内容工具、低代码、课程与清单。' };
  /* 增长榜口径标签（同原日报）：真实差值按实际间隔标注，漏跑按整天标注 */
  function growthLabel(d) {
    if (d.growth_mode !== 'snapshot_delta') return '日均增星';
    const h = d.prev_hours;
    if (!h || (h >= 20 && h <= 28)) return '24h 增星';
    if (h > 36) return Math.max(1, Math.round(h / 24)) * 24 + 'h 增星';
    return Math.round(h) + 'h 增星';
  }
  const VERDICT = { '值得投入': 'v-go', '值得关注': 'v-watch', '观望': 'v-wait', '谨慎': 'v-care' };
  const WD = '一二三四五六日';
  const BR = () => window.EeeyseBrief;
  const CTX = { d: {}, p: {} };                    // 日报 / 周期各一张：项目名 → 渲染它的上下文（详情的指标格用）；每次渲染重置
  const ICON = {
    up: '<svg viewBox="0 0 24 24"><path d="M4 16l5-5 4 4 7-7"/><path d="M15 8h5v5"/></svg>',
    grid: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/></svg>',
    trophy: '<svg viewBox="0 0 24 24"><path d="M8 4h8v5a4 4 0 0 1-8 0z"/><path d="M8 6H5a3 3 0 0 0 3 4M16 6h3a3 3 0 0 1-3 4M12 13v4M8 20h8"/></svg>',
    pie: '<svg viewBox="0 0 24 24"><path d="M12 3v9h9"/><circle cx="12" cy="12" r="9"/></svg>',
    eye: '<svg viewBox="0 0 24 24"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
    spark: '<svg viewBox="0 0 24 24"><path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/></svg>',
    cal: '<svg viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/></svg>',
    info: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/></svg>',
  };

  // ---------------- 基础片段
  function reg(o, r) {
    const scope = o.period ? 'p' : 'd', prev = CTX[scope][r.full_name];
    if (!prev || (o.kind !== 'top' && prev.o.kind === 'top')) CTX[scope][r.full_name] = { r, o };
    return scope;
  }
  function q(r, cards) {
    const c = (cards[r.full_name] || {}).card || {};
    return [r.full_name, c.tagline, c.what, r.description, r.language, (r.topics || []).join(' ')].filter(Boolean).join(' ').toLowerCase();
  }
  function moveBadge(m) {
    if (m === undefined || m === null || m === 0) return '';
    if (m === 'new') return '<span class="mv new">新进</span>';
    return m > 0 ? `<span class="mv up" title="名次上升 ${m}">▲${m}</span>` : `<span class="mv down" title="名次下降 ${-m}">▼${-m}</span>`;
  }
  const catChip = (k, L) => `<span class="cchip ${CATC[k] || ''}">${esc(L[k] || k)}</span>`;
  const attrs = (r, o, cards) => `data-repo="${esc(r.full_name)}" data-scope="${reg(o, r)}" data-q="${esc(q(r, cards))}" aria-expanded="false"`;
  function sec(title, cap, body, span, opts) {
    const o = opts || {};
    return `<section class="gsec dm${o.cls ? ' ' + o.cls : ''}" style="--span:${span}">
      <header class="dmh">${o.icon ? `<span class="dmi">${ICON[o.icon]}</span>` : ''}<div class="dmt"><h2>${title}</h2>${cap ? `<p>${cap}</p>` : ''}</div>
        ${o.count ? `<span class="dmc">${o.count}</span>` : ''}</header>${body}</section>`;
  }
  const delta = (v, unit) => v == null ? '' : `<span class="dlc">+${fmt(v)}${unit ? `<small>/${esc(unit)}</small>` : ''}</span>`;

  // ---------------- 卡片墙（增长榜、新星榜）
  function tile(r, o, cards, L) {
    const B = BR(), info = cards[r.full_name] || {}, c = info.card || {};
    const extra = [];
    if (!info.card) extra.push('<span class="chip-p" title="还没有按 README 写的速读，先显示 GitHub 原始描述">速读待补</span>');
    if (o.moves) extra.push(moveBadge(r.move));
    const sk = (o.streak || {})[r.full_name] || 0;
    if (sk >= 2) extra.push(`<span class="rk2" title="期内 ${sk} 次进入当日增长前 10">日榜×${sk}</span>`);
    if (o.showAge && r.age_days) extra.push(`<span class="chip-g">上线 ${Math.round(r.age_days)} 天</span>`);
    const dv = o.deltaKey === 'stars_per_day' ? r.stars_per_day : r.delta;
    return `<button type="button" class="tile${info.card ? '' : ' raw'}" ${attrs(r, o, cards)}>
      <span class="tl-a"><span class="rkb${B.medal(r.rank)}">${String(r.rank).padStart(2, '0')}</span><span class="tl-n">${B.name(r.full_name)}</span>${delta(dv, o.unit)}</span>
      <span class="tl-t">${esc(c.tagline || r.description || '')}</span>
      <span class="tl-b">${catChip(r.category, L)}${B.langDot(r.language)}${extra.join('')}
        <span class="tl-r"><span class="tl-s">${B.spark((o.series || {})[r.full_name], 80, 24)}</span><span class="st">${B.short(r.stars)}<small>★</small></span><span class="cvx" aria-hidden="true"></span></span></span>
    </button>`;
  }
  function tiles(rows, o, cards, L, title, cap, span, icon, empty) {
    const body = rows && rows.length ? `<div class="tiles">${rows.map(r => tile(r, o, cards, L)).join('')}</div>` : `<div class="blank">${esc(empty || '暂无数据')}</div>`;
    return sec(title, cap, body, span, { icon: icon || 'up', count: rows && rows.length ? String(rows.length) : '' });
  }

  // ---------------- 紧凑榜单行（总榜、分类榜）：底部细条按 Star 归一
  function rr(r, o, cards, L, max, hideCat) {
    const B = BR(), info = cards[r.full_name] || {};
    const w = 100 * Math.sqrt(Math.max(r.stars, 0)) / Math.sqrt(Math.max(max || 1, 1));
    return `<button type="button" class="brow" ${attrs(r, o, cards)} style="--w:${w.toFixed(1)}">
      <span class="rkb${B.medal(r.rank)}">${r.rank}</span>
      <span class="brow-n">${hideCat ? '' : `<span class="dotc" style="background:var(--${esc(r.category || 'semi')})"></span>`}${B.name(r.full_name)}${info.card ? '' : '<i class="pdot" title="速读待补"></i>'}</span>
      ${o.moves ? moveBadge(r.move) : ''}${r.delta != null && o.showDelta ? delta(r.delta, o.unit) : ''}
      <span class="st">${B.short(r.stars)}</span><span class="cvx" aria-hidden="true"></span></button>`;
  }
  function boardMod(rows, o, cards, L, title, cap, span) {
    const max = Math.max(1, ...rows.map(x => x.stars));
    return sec(title, cap, `<div class="board big">${rows.map(r => rr(r, o, cards, L, max)).join('')}</div>`, span, { icon: 'trophy', count: String(rows.length) });
  }

  // ---------------- 焦点卡
  function spot(r, o, cards, L, label, big, unit, foot) {
    const B = BR(), info = cards[r.full_name] || {}, c = info.card || {};
    reg(o, r);
    const hl = (c.highlights || []).slice(0, 3).map(h => `<li>${esc(h)}</li>`).join('');
    const fit = (k, v) => v ? `<div><b>${k}</b><span>${esc(v)}</span></div>` : '';
    return `<section class="gsec dm spot" style="--span:4">
      <div class="sp-k">${esc(label)}</div>
      <div class="sp-n">${B.name(r.full_name)}</div>
      <div class="sp-t${info.card ? '' : ' raw'}">${esc(c.tagline || r.description || '')}</div>
      <div class="sp-v"><b>${esc(big)}</b><span>${esc(unit)}</span></div>
      ${B.spark((o.series || {})[r.full_name], 320, 70, 'bspark sp-big')}
      <div class="sp-f">${esc(foot)}</div>
      ${hl ? `<ul class="sp-hl">${hl}</ul>` : ''}
      ${info.card ? (c.audience || c.caution ? `<div class="sp-fit">${fit('适合', c.audience)}${fit('门槛', c.caution)}</div>` : '')
        : '<div class="bf-pend"><b>速读待补</b> · 还没有按 README 写好的定位、亮点、适合谁与门槛，上面是仓库自带的描述。</div>'}
      <div class="sp-m">${catChip(r.category, L)}${B.langDot(r.language)}<span class="st">${B.short(r.stars)} ★</span></div>
      <div class="sp-a" data-xp-anchor><button class="btn pri" type="button" ${attrs(r, o, cards)}>看速读</button>
        <a class="btn" href="${esc(UI.safeUrl(r.url))}" target="_blank" rel="noopener noreferrer">GitHub ↗</a></div></section>`;
  }

  // ---------------- 三类分榜
  function trio(cats, o, cards, L, cap, growLabel) {
    const cols = ['model', 'agent', 'semi'].filter(k => cats[k]).map(k => {
      const c = cats[k], rows = c.top || [], max = Math.max(1, ...rows.map(x => x.stars));
      const grow = (c.growth || []).slice(0, 3);
      const go = Object.assign({}, o, { kind: 'catgrowth' });
      const chips = grow.map(g => `<button type="button" class="gchip" ${attrs(g, go, cards)}>${esc(g.full_name.split('/')[1])}<b>+${fmt(g.delta)}</b></button>`).join('');
      return `<div class="tc tc-${k}"><div class="tc-h"><span class="vdot" style="background:var(--${k})"></span><b>${esc(L[k])}</b><em>${c.count} 个候选${c.delta_sum ? ` · +${fmt(c.delta_sum)}` : ''}</em></div>
        <p class="tc-d">${esc(CAT_NOTE[k])}</p>
        <div class="board">${rows.map(r => rr(r, o, cards, L, max, true)).join('')}</div>
        ${chips ? `<div class="tc-f" data-xp-anchor><span>${esc(growLabel)}</span>${chips}</div>` : ''}</div>`;
    }).join('');
    return sec('分类榜', cap, `<div class="trio">${cols}</div>`, 12, { icon: 'grid' });
  }

  // ---------------- 构成、观察、口径
  function mix(values, title, unit, signed, L) {
    const ks = ['model', 'agent', 'semi'], total = ks.reduce((a, k) => a + Math.max(0, values[k] || 0), 0) || 1;
    return `<div class="mix"><div class="mix-h">${esc(title)}${unit ? `<span>${esc(unit)}</span>` : ''}</div>
      <div class="mbar">${ks.map(k => `<i style="width:${(100 * Math.max(0, values[k] || 0) / total).toFixed(2)}%;background:var(--${k})" title="${esc(L[k])} ${fmt(values[k] || 0)}"></i>`).join('')}</div>
      <div class="legend">${ks.map(k => `<span><i style="background:var(--${k})"></i>${esc(L[k])}<b>${signed && values[k] > 0 ? '+' : ''}${fmt(values[k] || 0)}</b><em>${Math.round(100 * Math.max(0, values[k] || 0) / total)}%</em></span>`).join('')}</div></div>`;
  }
  function langBars(langs, total) {
    if (!langs || !langs.length) return '';
    const top = langs.slice(0, 6), mx = Math.max(1, ...top.map(x => x[1]));
    const dot = l => (BR().langDot(l).match(/background:([^"]+)"/) || [])[1] || '#9ca3af';
    return `<div class="mix"><div class="mix-h">语言分布<span>候选池前 6</span></div>${top.map(([l, c]) => `<div class="lb">
      <span class="lb-n"><i style="background:${dot(l)}"></i>${esc(l)}</span><span class="lb-t"><i style="width:${Math.round(100 * c / mx)}%;background:${dot(l)}"></i></span>
      <span class="lb-v">${c}<em>${Math.round(100 * c / Math.max(total, 1))}%</em></span></div>`).join('')}</div>`;
  }
  const obs = (items, title, span) => sec(title, '', `<div class="obs">${items.map(o => `<div class="ob"><b>${esc(o.label)}</b><p>${esc(o.text)}</p></div>`).join('')}</div>`, span, { icon: 'eye' });
  const method = (items, sub) => `<details class="gsec dm method" style="--span:12"><summary class="dmh"><span class="dmi">${ICON.info}</span>
      <div class="dmt"><h2>口径与方法</h2><p>${esc(sub)}</p></div><span class="dmc tog"></span></summary>
      <div class="mt-g">${items.map(m => `<div class="mt-i"><b>${esc(m.label)}</b><p>${esc(m.text)}</p></div>`).join('')}</div></details>`;
  const kpi = (label, value, hint, up) => `<div class="kpi${up ? ' up' : ''}"><span>${esc(label)}</span><b>${value}</b><small>${esc(hint || '')}</small></div>`;
  function edition(eyebrow, title, sub, kpis, note, pager) {
    return `<div class="ed-h"><div class="ed-l"><div class="ed-eb">${eyebrow}</div><h2 class="ed-t">${esc(title)}</h2><p class="ed-s">${sub}</p></div>
      ${pager || ''}</div><div class="kpis">${kpis.join('')}</div>${note ? `<div class="ed-note${note.warn ? ' warn' : ''}">${note.html}</div>` : ''}`;
  }

  // ---------------- 专家日评
  function review(st, names) {
    const nm = k => (names && names[k]) || k;
    const ex = st.expert;
    const who = ex ? `${UI.av('expert', '专')}<span><b>${esc(ex.name)}</b><small>${esc(ex.domain)}</small></span>` : '';
    const cur = st.current, fresh = cur && !st.stale;
    let body;
    if (st.generating || st._busy) body = `<div class="drafting"><span class="ring"></span><div><b>专家正在写今天的日评</b><span class="note">从今天的增长榜、总榜和分类增长里挑 3–5 个项目，结合速读卡和你的画像给出判断，约 1–3 分钟。</span></div></div>`;
    else if (!cur) body = `<div class="gu-call info"><b>今天还没有专家日评</b>${st.has_model ? '点「让专家写日评」，专家会挑出今天最值得你关注的 3–5 个项目。' : '先在设置里为「领域专家」角色配置模型。'}</div>`;
    else {
      const r = cur.review;
      body = `${!fresh ? `<div class="gu-call warn">这是 ${esc(cur.day)} 的日评，今天（${esc(st.day)}）的还没写。</div>` : ''}
        <p class="rvh">${esc(r.headline)}</p>
        <div class="rvp">${r.projects.map(p => `<article class="rvc" data-brief="${esc(p.project)}" tabindex="0">
          <header><span class="vchip ${VERDICT[p.verdict] || ''}">${esc(p.verdict)}</span><b title="${esc(p.project)}">${esc(nm(p.project))}</b>
            <span class="note">置信度${esc(p.confidence)} · ${esc(p.change)}</span></header>
          <dl><div><dt>前景</dt><dd>${esc(p.prospects)}</dd></div><div><dt>缺陷与风险</dt><dd>${esc(p.flaws)}</dd></div><div><dt>给谁用</dt><dd>${esc(p.fit)}</dd></div></dl>
          <div class="evs">${p.evidence.map(e => `<i>${esc(e)}</i>`).join('')}</div></article>`).join('')}</div>
        <div class="rvg">
          ${r.combos.length ? `<div class="rvb"><div class="rdl">联合效果</div>${r.combos.map(c => `<div class="rvi"><b>${c.projects.map(x => esc(nm(x))).join(' + ')}</b><p>${esc(c.combo)}</p>
              <p><span class="lbl">能做到</span>${esc(c.enables)}</p><p class="note">${esc(c.caveats)}</p><div class="evs">${c.evidence.map(e => `<i>${esc(e)}</i>`).join('')}</div></div>`).join('')}</div>` : ''}
          ${r.insights.length ? `<div class="rvb"><div class="rdl">常识与启发</div>${r.insights.map(i => `<div class="rvi"><b>${esc(i.title)}</b><p class="rvq">${esc(i.insight)}</p><p>${esc(i.explain)}</p>
              <div class="evs">${i.evidence.map(e => `<i>${esc(e)}</i>`).join('')}</div></div>`).join('')}</div>` : ''}
          ${r.for_you.length ? `<div class="rvb you"><div class="rdl">对你</div>${r.for_you.map(f => `<div class="rvi"><b>${esc(f.suggestion)}</b><span class="effort e-${esc(f.effort)}">投入 ${esc(f.effort)}</span>
              <p>${esc(f.why_you)}</p><div class="evs">${f.evidence.map(e => `<i>${esc(e)}</i>`).join('')}</div></div>`).join('')}</div>` : ''}
        </div>`;
    }
    const meta = cur ? `<span class="note">${esc(md(cur.day))} · ${esc((cur.at || '').slice(11, 16))} · ${esc(cur.meta.model || '')}</span>` : '';
    return `<section class="gsec rsec review" style="--span:12">
      <header class="gsec-h rvhd"><span class="rvwho">${who}</span><h2>专家日评</h2>${meta}
        <button class="btn regen sm${st.generating || st._busy ? ' spin' : ''}" type="button" data-review="gen" ${st.generating || st._busy ? 'disabled' : ''}>
          <svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/></svg>${fresh ? '重写' : '让专家写日评'}</button></header>${body}</section>`;
  }

  // ---------------- 项目详情（原位展开；版式参照原日报的速读面板）
  function detail(d, scope) {
    const B = BR(), L = d.latest || {}, x = CTX[scope || 'd'][d.name] || {}, r = x.r || {}, o = x.o || {};
    const m = [['STARS', B.short(L.stars != null ? L.stars : r.stars)]];
    if (o.kind === 'growth' || o.kind === 'catgrowth') {
      m.push([o.period ? '本期增星' : '今日增星', `+${fmt(r.delta)}` + (r.growth_pct != null ? ` · +${r.growth_pct}%` : '')]);
      if (r.per_day != null) m.push(['日均', '+' + fmt(r.per_day)]);
    } else if (o.kind === 'new') {
      m.push(['日均增星', '+' + fmt(r.stars_per_day)]);
      if (r.age_days) m.push(['上线', Math.round(r.age_days) + ' 天']);
    } else if (L.delta != null) {
      m.push(['较上一快照', `${L.delta >= 0 ? '+' : ''}${fmt(L.delta)}` + (L.growth_pct != null ? ` · ${L.growth_pct >= 0 ? '+' : ''}${L.growth_pct}%` : '')]);
    }
    if (o.moves && r.move != null && r.move !== 0) m.push(['名次', r.move === 'new' ? '新进' : r.move > 0 ? '▲' + r.move : '▼' + (-r.move)]);
    if (o.streak && o.streak[d.name] >= 2) m.push(['日榜', '×' + o.streak[d.name]]);
    m.push(['语言', d.language], ['许可证', d.license], ['创建', (d.created_at || '').slice(0, 10)],
           ['最近推送', (L.pushed_at || '').slice(0, 10)], ['FORKS', L.forks != null ? B.short(L.forks) : null]);
    const s = (d.series || []).map(p => [p.day, p.stars]);
    return B.panel({
      title: d.name, url: d.url, homepage: d.homepage, openLabel: '在 GitHub 打开',
      catLabel: d.category_label, catCls: CATC[d.category] || '', card: d.card, desc: d.description, descLabel: 'GitHub 原始描述',
      pendingNote: '这个项目还没有按 README 写好的速读（定位、亮点、适合谁、门槛），先展示仓库自带的描述与基础指标。',
      series: s, seriesLabel: s.length > 1 ? `星数 · ${s[0][0].slice(5)} → ${s[s.length - 1][0].slice(5)}` : '',
      metrics: m, topics: d.topics, reviews: d.reviews,
      docs: d.readme ? [{ label: 'README', html: d.readme.html, note: `本地保存的 README 摘录 · ${fmt(d.readme.chars)} 字符 · 只读渲染 · 完整内容见 GitHub` }] : [],
      ask: '@领域专家 你怎么看 ' + d.name + '？结合我的画像说说值不值得花时间。',
      room: d.name,
    });
  }
  // ---------------- 日报
  function daily(d, reviewSt) {
    CTX.d = {};
    const L = d.category_labels, cards = d.cards, real = d.growth_mode === 'snapshot_delta';
    const gl = growthLabel(d), unit = real ? gl.replace(' 增星', '') : '天';
    const o = { kind: 'growth', series: d.series, moves: d.has_moves, unit };
    const bo = { kind: 'top', series: d.series, moves: d.has_moves, showDelta: real, unit: real ? unit : '' };
    const g = d.growth, wd = WD[(new Date(d.date + 'T12:00:00').getDay() + 6) % 7];
    const maxD = g.length ? Math.max(...g.map(r => (real ? r.delta : r.stars_per_day) || 0)) : 0;
    const pager = `<div class="pager">${d.prev_day ? `<button type="button" data-day="${esc(d.prev_day)}">‹ ${esc(md(d.prev_day))}</button>` : '<span class="off">‹ 前一天</span>'}
      <span class="cur">${esc(md(d.date))}</span>${d.next_day ? `<button type="button" data-day="${esc(d.next_day)}">${esc(md(d.next_day))} ›</button>` : '<span class="off">后一天 ›</span>'}</div>`;
    const head = edition(`<span class="live">DAILY</span><i></i>${esc(d.date)}<i></i>周${wd}<i></i>第 ${d.issue} 期`, 'AI / LLM / Agent 日报',
      `从 <b>${fmt(d.universe_size)}</b> 个 AI 相关仓库里挑出今天值得看的：涨得最快的、总量最大的，按三类分开看。`,
      [kpi('候选仓库', fmt(d.universe_size), 'AI / LLM / Agent'), kpi(real ? '最大增星' : '日均最大增星', '+' + fmt(maxD), gl, true),
       kpi('项目速读', String(d.briefs), '点任意项目即看'), kpi('数据天数', String(d.issue), `自 ${d.data_start} 起`)],
      real ? { html: `增长 = 上一份快照到今天的真实增星（对比 ${esc(d.baseline_at)}，间隔 ${d.prev_hours} 小时）。更长周期看 <a href="#weekly"><b>周报</b></a> / <a href="#monthly"><b>月报</b></a>。` }
           : { warn: true, html: `基线首日：还没有历史快照，增长暂按「近 ${d.window_days} 天新建项目的日均增星」排序，<b>下一次运行起切换为真实增量</b>。` },
      pager);
    const mods = [];
    if (g.length) {
      const r0 = g[0];
      mods.push(real ? spot(r0, o, cards, L, '今日涨得最快', '+' + fmt(r0.delta), `${gl} · 总 ${fmt(r0.stars)} ★`, `对比 ${d.baseline_at || ''}`)
        : spot(r0, Object.assign({}, o, { kind: 'new' }), cards, L, '近期最快新项目', '+' + fmt(r0.stars_per_day), '★ / 天（日均）', `上线 ${Math.round(r0.age_days || 0)} 天 · 总 ${fmt(r0.stars)} ★`));
    }
    mods.push(tiles(g, real ? o : Object.assign({}, o, { kind: 'new', deltaKey: 'stars_per_day', showAge: true }), cards, L, '今日增长 TOP 10',
      (real ? `对比 ${esc(d.baseline_at)} · ` : '') + '点卡片看速读', 8));
    mods.push(review(reviewSt));
    mods.push(trio(d.categories, bo, cards, L, '按主业务分三类，各取 Star 前 10' + (d.has_moves ? ' · ▲▼ 为相对上一份快照的名次变化' : ''), '类内增长'));
    mods.push(boardMod(d.top, bo, cards, L, '全领域总榜', '不分类按总 Star 排序' + (d.has_moves ? ' · 带名次升降' : ' · 明天起显示名次升降'), 6));
    const pool = {}; Object.entries(d.categories).forEach(([k, c]) => pool[k] = c.count);
    mods.push(sec('构成', `${fmt(d.universe_size)} 个候选仓库的分类与语言`,
      mix(pool, '候选池构成', '按仓库数', false, L) + (d.cat_delta ? mix(d.cat_delta, '今日增星构成', '按增星', true, L) : '') + langBars(d.languages, d.pool), 6, { icon: 'pie' }));
    mods.push(obs(d.observations, '今日观察', 12));
    mods.push(method(d.method, '数据怎么来、增量怎么算、有哪些局限'));
    return head + `<div class="bento">${mods.join('')}</div>`;
  }

  // ---------------- 周报 / 月报
  function period(p, index, kind) {
    CTX.p = {};
    const L = p.category_labels, cards = p.cards, items = index[kind] || [], ok = p.status === 'ok';
    const T = kind === 'week' ? '本周' : '本月', U = kind === 'week' ? '周' : '月';
    const o = { kind: 'growth', series: p.series, streak: p.streak, period: true };
    const no = { kind: 'new', series: p.series, period: true, deltaKey: 'stars_per_day', unit: '天', showAge: true };
    const bo = { kind: 'top', series: p.series, moves: ok, period: true, showDelta: ok };
    const g = p.growth, nw = p.newcomers;
    const chips = `<div class="pchips">${items.slice().reverse().map(it => `<button type="button" class="chipbtn${it.key === p.key ? ' on' : ''}" data-period="${esc(it.key)}">
        ${esc(it.label)}${it.current ? ` · 本${U}截至今日` : it.default ? ` · 上${U}` : ''}${it.status === 'no_data' ? ' · 无数据' : ''}</button>`).join('')}</div>`;
    const state = p.final ? (ok ? '已定稿' : '已结束') : '<span class="live">进行中</span>';
    let note;
    if (p.status === 'no_data') note = { warn: true, html: `${T}没有快照，<b>算不出增星</b>：每日快照从 ${esc(md(p.data_start))} 才开始。下面用期后 ${esc(md(p.date))} 的快照做参考${p.first_full ? `；第一份带完整增长榜的是 <b>${esc(p.first_full)}</b>` : ''}。` };
    else if (p.status === 'accumulating') note = { warn: true, html: `${T}只有 ${p.days_covered} 份快照，增长榜要等下一次每日运行。` };
    else note = { html: `${p.final ? '本期已结束' : `截至 ${esc(md(p.date))}`} · 对比 ${esc(p.baseline_at)}${p.partial ? '（期初前没有快照，用期内第一份代替）' : ''} · 间隔 ${(p.span_hours / 24).toFixed(1)} 天` };
    const head = edition(`<span class="${kind === 'week' ? 'eb-w' : 'eb-m'}">${kind === 'week' ? 'WEEKLY' : 'MONTHLY'}</span><i></i>${esc(p.label)}<i></i>${esc(md(p.start))} ~ ${esc(md(p.end))}<i></i>${state}`,
      `AI / LLM / Agent ${U}报`, `${T}在 <b>${fmt(p.universe_size)}</b> 个 AI 相关仓库里涨得最快的、新冒出来的，以及格局变化。`,
      [kpi(`${T}累计增星`, ok ? '+' + fmt(p.total_delta) : '—', ok ? '候选池合计' : '无快照覆盖', ok),
       kpi('最大增星', ok && g.length ? '+' + fmt(g[0].delta) : '—', ok && g.length ? g[0].full_name : (p.first_full ? '第一份完整：' + p.first_full : ''), ok),
       kpi(`${T}新星`, String(p.newcomers_total), '期内新建并进入候选池'),
       kpi('快照覆盖', `${p.days_covered}<small> / ${p.days_total}</small>`, p.missing_days.length ? `缺 ${p.missing_days.length} 天` : (p.final ? '已结束' : '进行中'))],
      note, chips);
    const cal = `<div class="cal${kind === 'week' ? ' wk' : ''}">${'一二三四五六日'.split('').map(x => `<span class="ch">${x}</span>`).join('')}${'<span class="cd pad"></span>'.repeat((new Date(p.calendar[0][0] + 'T12:00:00').getDay() + 6) % 7)}${p.calendar.map(([dd, st]) =>
      `<span class="cd ${esc(st)}" title="${esc(dd)} · ${st.includes('snap') ? '有快照' : st.includes('pre') ? '数据开始前' : st.includes('future') ? '未到' : '漏跑'}${st.includes('base') ? ' · 基线' : ''}">${Number(dd.slice(8))}</span>`).join('')}</div>
      <div class="cl-l"><span><i class="cd snap"></i>有快照</span><span><i class="cd miss"></i>漏跑</span><span><i class="cd pre"></i>数据开始前</span><span><i class="cd future"></i>未到</span></div>`;
    const stats = `<dl class="ovs"><div><dt>覆盖</dt><dd>${p.days_covered} / ${p.days_total} 天</dd></div><div><dt>基线</dt><dd>${p.baseline_date ? esc(md(p.baseline_date)) : '—'}</dd></div>
      <div><dt>期末快照</dt><dd>${esc(md(p.date))}${p.proxy ? ` <small>(+${p.proxy_gap} 天)</small>` : ''}</dd></div><div><dt>候选池</dt><dd>${fmt(p.universe_size)}</dd></div></dl>`;
    const overview = span => sec('周期概览', `${esc(p.start)} ~ ${esc(p.end)}`, cal + stats, span, { icon: 'cal' });
    const newMod = tiles(nw, no, cards, L, `${T}新星`, `期内创建 · 共 ${p.newcomers_total} 个进入候选池 · 按 Star 排序`, 8, 'spark', `${T}没有新建项目进入候选池。`);
    const pool = {}; Object.entries(p.categories).forEach(([k, c]) => pool[k] = c.count);
    const comp = sec('构成', `${fmt(p.universe_size)} 个候选仓库` + (ok ? '' : ` · 数据为 ${esc(md(p.date))} 快照`),
      (ok ? mix(Object.fromEntries(Object.entries(p.categories).map(([k, c]) => [k, c.delta_sum])), `${T}增星构成`, '按增星', true, L) : '') +
      mix(pool, '候选池构成', '按仓库数', false, L) + langBars(p.languages, p.universe_size), 6, { icon: 'pie' });
    const tri = trio(p.categories, bo, cards, L, '按主业务分三类，各取 Star 前 10' + (ok ? ` · ▲▼ 相对 ${esc(md(p.baseline_date))}` : ''), `${T}类内增长`);
    const top = boardMod(p.top, bo, cards, L, '全领域总榜', '按期末总 Star 排序' + (ok ? ` · ▲▼ 相对 ${esc(md(p.baseline_date))}` : ''), 6);
    const mods = [];
    if (ok && g.length) {
      const r0 = g[0];
      mods.push(spot(r0, o, cards, L, `${T}涨得最快`, '+' + fmt(r0.delta), `${T}增星 · 总 ${fmt(r0.stars)} ★`, `日均 +${fmt(r0.per_day || 0)} · 增幅 ${(r0.growth_pct || 0).toFixed(1)}%`));
      mods.push(tiles(g, o, cards, L, `${T}增长 TOP 10`, `对比 ${esc(p.baseline_at)} · 间隔 ${(p.span_hours / 24).toFixed(1)} 天 · 点卡片看速读`, 8));
      mods.push(newMod, overview(4), tri, top, comp, obs(p.observations, `${T}观察`, 12));
    } else {
      if (nw.length) {
        const r0 = nw[0];
        mods.push(spot(r0, no, cards, L, `${T}最受关注的新项目`, fmt(r0.stars), `★ · 截至 ${md(p.date)}`, `创建于 ${(r0.created_at || '').slice(0, 10)} · 日均 +${fmt(r0.stars_per_day)}`));
        mods.push(newMod, tri, top, comp, overview(12));
      } else mods.push(overview(4), newMod, tri, top, comp);
      mods.push(obs(p.observations, `${T}观察`, 12));
    }
    mods.push(method(p.method, '周期怎么划、基线怎么取、增长怎么算'));
    return head + `<div class="bento">${mods.join('')}</div>`;
  }

  // ---------------- 事件：页面上任何项目（卡片、焦点卡、榜单行、类内增长）点开都在原位下拉速读面板
  function bind(root, wid, tab) {
    const cache = {};
    async function open(el, scroll) {
      const name = el.dataset.repo;
      BR().inline(el, async () => {
        if (!cache[name]) { const r = await fetch(`/api/w/${encodeURIComponent(wid)}/repo?name=${encodeURIComponent(name)}`); if (!r.ok) throw new Error('读取失败 ' + r.status); cache[name] = await r.json(); }
        return detail(cache[name], el.dataset.scope);
      }, { scroll, onOpen: () => history.replaceState(null, '', '#' + tab + ':p=' + encodeURIComponent(name)),
           onCollapse: () => history.replaceState(null, '', '#' + tab) });
    }
    root.addEventListener('click', e => {
      if (BR().handle(e)) return;
      if (e.target.closest('.bf-inline')) return;
      const el = e.target.closest('[data-repo]');
      if (el && root.contains(el)) { e.preventDefault(); open(el); }
    });
    return { open };
  }
  return { daily, period, review, bind, detail };
})();
