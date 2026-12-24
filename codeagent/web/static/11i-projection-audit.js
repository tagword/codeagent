/** 对话快照（LLM 投影审计）保留策略面板。
 *  GET  /api/ui/projection-audit        → {enabled, keep, max_days, stats}
 *  POST /api/ui/projection-audit        → 保存 keep / max_days
 *  POST /api/ui/projection-audit/prune  → 立即清理（dry_run 可选）
 */
(function () {
  var saveBtn = document.getElementById('btnAuditSave');
  var pruneBtn = document.getElementById('btnAuditPrune');
  if (!saveBtn && !pruneBtn) return;

  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
    if (n < 1073741824) return (n / 1048576).toFixed(1) + ' MB';
    return (n / 1073741824).toFixed(2) + ' GB';
  }

  function setStatus(id, text, isErr) {
    var el = document.getElementById(id);
    if (!el) return;
    el.textContent = text || '';
    el.classList.toggle('is-err', !!isErr);
  }

  function renderStats(j) {
    var line = document.getElementById('auditStatsLine');
    if (!line) return;
    var st = j.stats || {};
    var parts = [];
    parts.push(j.enabled ? '快照开关：已开启' : '快照开关：未开启（不会写入新快照）');
    parts.push('现有 ' + (st.sessions || 0) + ' 个会话 / ' + (st.files || 0) + ' 份快照');
    parts.push('共 ' + fmtBytes(st.bytes));
    line.textContent = parts.join(' · ');
  }

  async function loadAuditConfig() {
    try {
      var r = await fetch('/api/ui/projection-audit');
      if (!r.ok) throw new Error(r.statusText);
      var j = await r.json();
      var inpKeep = document.getElementById('inpAuditKeep');
      var inpDays = document.getElementById('inpAuditMaxDays');
      if (inpKeep) inpKeep.value = (j.keep === undefined || j.keep === null) ? 60 : j.keep;
      if (inpDays) inpDays.value = (j.max_days === undefined || j.max_days === null) ? 30 : j.max_days;
      renderStats(j);
      setStatus('auditStatus', '');
    } catch (e) {
      setStatus('auditStatus', '加载失败：' + String(e), true);
    }
  }

  if (saveBtn) {
    saveBtn.addEventListener('click', async function () {
      setStatus('auditStatus', '保存中…');
      try {
        var keep = parseInt(document.getElementById('inpAuditKeep').value, 10);
        var days = parseInt(document.getElementById('inpAuditMaxDays').value, 10);
        if (isNaN(keep) || keep < 0) throw new Error('保留份数必须是非负整数');
        if (isNaN(days) || days < 0) throw new Error('保留天数必须是非负整数');
        var r = await fetch('/api/ui/projection-audit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ keep: keep, max_days: days }),
        });
        var j = await r.json().catch(function () { return {}; });
        if (!r.ok) throw new Error(j.detail || r.statusText);
        setStatus('auditStatus', j.hint || '已保存');
        await loadAuditConfig();
      } catch (e) {
        setStatus('auditStatus', '保存失败：' + String(e), true);
      }
    });
  }

  if (pruneBtn) {
    pruneBtn.addEventListener('click', async function () {
      setStatus('auditStatus', '清理中…');
      try {
        var r = await fetch('/api/ui/projection-audit/prune', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({}),
        });
        var j = await r.json().catch(function () { return {}; });
        if (!r.ok) throw new Error(j.detail || r.statusText);
        setStatus('auditStatus', '已清理 ' + (j.removed || 0) + ' 份，释放 ' + fmtBytes(j.freed_bytes || 0));
        await loadAuditConfig();
      } catch (e) {
        setStatus('auditStatus', '清理失败：' + String(e), true);
      }
    });
  }

  loadAuditConfig();
})();
