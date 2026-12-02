function renderTags(t, opts = {}) {
  const e = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  if (!t || !t.count) return `<div class="ptags-empty"><span>还没有画像。回答一组固定问题（约 2 分钟），编辑和专家就会按你的情况来写。</span><a class="btn pri" href="/profile">开始建立画像</a></div>`;
  return '<div class="ptags">' + t.groups.map(g => `<div class="ptg"><b>${e(g.label)}</b><div class="tl">${g.tags.map(x =>
    `<span class="ptag g-${g.group}" title="${e(x.title)}${x.layer === 'task' ? '（任务画像）' : ''}">${e(x.text)}${x.layer === 'task' && g.group !== 'task' ? '<i>本模块</i>' : ''}</span>`).join('')}</div></div>`).join('') + '</div>'
    + (opts.footer ? `<div class="row" style="margin-top:12px"><a class="btn sm" href="/profile">编辑画像</a>${t.task_ready ? '' : '<span class="note">还没填本模块的任务画像</span>'}</div>` : '');
}
