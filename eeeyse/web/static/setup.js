// 配置引导：面对用户的角色（主管、领域专家）还没有可用模型时，在页面顶部提示去设置页。
// 用法：页面里放 <div id="setup-banner"></div>，再引入本脚本。
(function () {
  const box = document.getElementById('setup-banner');
  if (!box) return;
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  fetch('/api/setup').then(r => r.ok ? r.json() : null).then(d => {
    if (!d || d.ready) return;
    const first = !d.providers_with_key;
    box.innerHTML = `<div class="gu-call info setup-call">
      <b>${first ? '先配置模型，才能开始使用' : '还有角色没有可用的模型'}</b>
      ${first ? '在设置页选择一个模型服务商、填入 API key，再给「主管」和「领域专家」选模型。Key 只存在本机的系统密钥库里。'
              : esc(d.missing_core_roles.join('、')) + ' 还没有可用的模型，群聊暂时无法对话。'}
      <div class="row" style="margin-top:8px"><a class="btn pri" href="/settings">去设置</a></div>
    </div>`;
  }).catch(() => {});
})();
