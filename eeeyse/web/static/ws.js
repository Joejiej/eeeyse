/* eeeyse 工作任务的共用界面片段：状态标签、团队条、建立进度、任务说明书。依赖 genui.js。 */
window.EeeyseWS = (function () {
  'use strict';
  const UI = window.EeeyseUI, esc = UI.esc;
  const status = w => `<span class="wst st-${esc(w.status)}">${esc(w.status_label)}</span>`;

  function team(t, opts) {
    const o = opts || {};
    const owner = (t.experts || []).find(e => e.owner) || (t.experts || [])[0];
    const staff = t.staff.map(s => UI.av(s.id, s.name)).join('');
    const ex = owner ? `<span class="wexp${owner.status === 'pending_hire' ? ' pending' : ''}" title="${esc(owner.domain)}">${UI.av('expert', '专')}<span><b>${esc(owner.name)}</b>${
      owner.status === 'pending_hire' ? '<small>待聘用</small>' : '<small>领域专家</small>'}</span></span>` : '<span class="note">还没有领域专家</span>';
    if (o.compact) return `<div class="wteam"><span class="wstaff" title="${esc(t.staff.map(s => s.name).join('、'))}">${staff}</span>${ex}</div>`;
    return `<div class="wteam big"><div class="wtg"><span class="wtl">主管带队</span><span class="wstaff">${staff}</span>
        <span class="note">${t.staff.map(s => esc(s.name)).join(' · ')}</span></div>
      <div class="wtg"><span class="wtl">主责专家</span>${ex}</div>
      <div class="wtg"><span class="wtl">共享支持</span><span class="note">${t.support.map(s => esc(s.name)).join(' · ')}</span></div></div>`;
  }

  function steps(w) {
    if (w.status === 'active' || w.step == null) return '';
    return `<ol class="wsteps">${w.steps.map((s, i) => `<li class="${i < w.step ? 'done' : i === w.step ? 'now' : ''}">
      <i>${i < w.step ? '✓' : i + 1}</i><span>${esc(s.label)}</span></li>`).join('')}</ol>`;
  }

  const chips = (list, cls) => (list && list.length) ? `<div class="gu-tg${cls ? ' ' + cls : ''}">${list.map(x => `<i>${esc(x)}</i>`).join('')}</div>` : '<span class="note">—</span>';

  /* 任务说明书。opts.expertChoice = {experts:[...], selected:{mode, expert_id}} 时，专家安排可以改选。 */
  function charter(ch, opts) {
    if (!ch) return '<div class="note">还没有任务说明书。</div>';
    const o = opts || {}, ex = ch.expert || {};
    let expertHtml = `<div class="chx"><span class="wst ${ex.mode === 'reuse' ? 'st-active' : 'st-charter'}">${ex.mode === 'reuse' ? '复用已有专家' : '新聘专家'}</span>
      <b>${esc(ex.title)}</b><div class="note">${esc(ex.domain)}</div>
      ${ex.why ? `<p>${esc(ex.why)}</p>` : ''}${ex.responsibilities && ex.responsibilities.length ? `<ul class="gu-l">${ex.responsibilities.map(r => `<li>${esc(r)}</li>`).join('')}</ul>` : ''}</div>`;
    if (o.expertChoice) {
      const sel = o.expertChoice.selected || { mode: ex.mode, expert_id: ex.expert_id };
      const opt = (val, title, sub, rec) => `<label class="chopt${(sel.mode + ':' + (sel.expert_id || '')) === val ? ' on' : ''}">
        <input type="radio" name="expert" value="${esc(val)}" ${(sel.mode + ':' + (sel.expert_id || '')) === val ? 'checked' : ''}>
        <span><b>${esc(title)}${rec ? '<em>主管推荐</em>' : ''}</b><small>${esc(sub)}</small></span></label>`;
      expertHtml += `<div class="chopts"><div class="note">专家安排可以改选：</div>
        ${o.expertChoice.experts.filter(e => e.status !== 'archived').map(e => opt('reuse:' + e.id, '复用：' + e.name,
          e.domain + (e.serves.length ? ' · 已服务 ' + e.serves.join('、') : ''), ex.mode === 'reuse' && ex.expert_id === e.id)).join('')}
        ${opt('hire:', '新聘：' + (ex.mode === 'hire' ? ex.title : '按说明书主题新聘一位专家'), '聘用讨论在下一阶段开放；确认后专家处于「待聘用」', ex.mode === 'hire')}</div>`;
    }
    const needs = ch.data_needs && ch.data_needs.length ? `<div class="gu-tw"><table><thead><tr><th>对象</th><th>需要的字段</th><th>频率</th><th>备注</th></tr></thead><tbody>
      ${ch.data_needs.map(d => `<tr><td>${esc(d.entity)}</td><td class="wrap">${esc((d.fields || []).join('、'))}</td><td>${esc(d.frequency)}</td><td class="wrap">${esc(d.notes || '')}</td></tr>`).join('')}</tbody></table></div>` : '';
    return `<div class="charter">
      <div class="chs wide"><div class="chl">定位</div><p class="chlead">${esc(ch.summary)}</p><p>${esc(ch.goal)}</p></div>
      <div class="chs"><div class="chl">用在哪里</div>${chips(ch.uses)}</div>
      <div class="chs"><div class="chl">日报</div><dl class="gu-kv"><div><dt>节奏</dt><dd>${esc(ch.report && ch.report.cadence)}</dd></div>
        <div><dt>深度</dt><dd>${esc(ch.report && ch.report.depth)}</dd></div></dl>${chips(ch.report && ch.report.sections)}</div>
      <div class="chs"><div class="chl">看</div>${chips(ch.scope_in)}</div>
      <div class="chs"><div class="chl">不看</div>${chips(ch.scope_out, 'neg')}</div>
      <div class="chs wide"><div class="chl">跟踪的对象</div><div class="chents">${(ch.entities || []).map(e => `<div><b>${esc(e.name)}</b><span>${esc(e.description)}</span></div>`).join('')}</div></div>
      <div class="chs wide"><div class="chl">数据需求声明 <span class="note">交给数据获取一侧按接口交付</span></div>${needs}</div>
      <div class="chs"><div class="chl">成功标准</div><ul class="chok">${(ch.success || []).map(s => `<li>${esc(s)}</li>`).join('')}</ul></div>
      <div class="chs"><div class="chl">专家安排</div>${expertHtml}</div>
      ${(ch.risks && ch.risks.length) ? `<div class="chs"><div class="chl">风险</div><div class="gu-call warn"><ul class="gu-l">${ch.risks.map(r => `<li>${esc(r)}</li>`).join('')}</ul></div></div>` : ''}
      ${(ch.open_questions && ch.open_questions.length) ? `<div class="chs"><div class="chl">主管想跟你确认</div><div class="gu-call info"><ul class="gu-l">${ch.open_questions.map(r => `<li>${esc(r)}</li>`).join('')}</ul></div></div>` : ''}
    </div>`;
  }

  function nextStep(w) {
    const owner = (w.team.experts || []).find(e => e.owner);
    const b = w.build && w.build.current;
    if (b && ['building', 'waiting_data', 'trial'].includes(w.status)) {
      const head = `${b.label}${{ blocked: '（已停下）', failed: '（失败，稍后自动重试）', running: '（进行中）', waiting: '（等待中）' }[b.status] || ''}`;
      return head + (b.detail ? '：' + b.detail : '');
    }
    switch (w.status) {
      case 'intake': return '需求已采集，等待主管撰写任务说明书。';
      case 'charter': return '主管已写好任务说明书，请确认或提出修改意见。';
      case 'building': return owner && owner.status === 'pending_hire'
        ? `团队已就位，正在等待聘用新专家「${owner.name}」。聘用讨论将在下一阶段开放；现在就可以在群聊里和团队讨论这个任务。`
        : '团队组建中。';
      case 'waiting_data': return '团队已就位。说明书里的数据需求声明已登记，等待数据获取一侧按接口交付首批数据；数据到达并通过校验后进入试跑。现在就可以在群聊里和团队讨论这个任务。';
      case 'trial': return '首批数据已到达，团队正在试跑。';
      case 'archived': return '这个任务已归档，可以随时恢复。';
      default: return '';
    }
  }
  return { status, team, steps, charter, nextStep };
})();
