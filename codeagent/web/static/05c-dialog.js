/* ================================================================
 * 05c-dialog.js
 *   - 会话侧栏启用（/api/ui/flags → sessions_ui）
 *   - 新建项目对话框入口（showNewProjectDialog）
 *   - 新建项目表单绑定（05d-project-create.js）
 *   - 远程克隆进度提示（05e-project-remote.js）
 * ================================================================ */

async function initWebUiSessionsPanels() {
  try {
    const r = await fetch('/api/ui/flags');
    const f = await r.json();
    if (!f.sessions_ui) return;
    webuiSessionsEnabled = true;
    // 注意：05b 里的 fs 是 initWebUiSessions 的**局部** const，这里不可见。
    // 直接引用会抛 ReferenceError，被外层 catch(_) 吞掉 → 后面的按钮绑定整段跳过
    // （历史 bug：新建项目按钮点了没反应）。必须自己取元素。
    var fsEl = document.getElementById('fieldsetChatSessions');
    if (fsEl) fsEl.style.display = 'block';
    // 同理：sidebar 也是 05b 的局部变量，这里必须自己取。
    var sidebar = document.getElementById('chatSidebar');
    if (sidebar) {
      var actMode = '';
      actMode = tryGetLS(STORAGE_KEYS.SESS_ACTIVITY_MODE, '');
      if (actMode === 'config' || actMode === 'tasks' || actMode === 'agent') {
        sidebar.style.display = 'none';
      } else if (actMode === 'files') {
        sidebar.style.display = 'none';
      } else {
        sidebar.style.display = 'flex';
      }
    }
        bindSessListOnce();
    const btnProj = document.getElementById('btnNewProject');
    if (btnProj && btnProj.dataset.bound !== '1') {
      btnProj.dataset.bound = '1';
      btnProj.addEventListener('click', () => {
        showNewProjectDialog();
      });
    }

    // ---- 新建项目对话框逻辑（含来源选择 + 远程配置） ---- //
    // 表单绑定在 05d-project-create.js，远程进度在 05e-project-remote.js
    function showNewProjectDialog() {
      var dialog = document.getElementById('newProjectDialog');
      var inpName = document.getElementById('inpNewProjectName');
      var inpPath = document.getElementById('inpNewProjectPath');
      var btnConfirm = document.getElementById('btnNewProjectConfirm');
      var btnCancel = document.getElementById('btnNewProjectCancel');
      var btnClose = document.getElementById('btnNewProjectDialogClose');
      if (!dialog || !inpName) return;
      // 05d 的 _bindNewProjectDialogForm 是顶层函数，看不到本函数内的局部
      // dialog / closeDialog / onSubmit，必须显式传入（历史 bug：漏传导致
      // ReferenceError 被 catch 吞掉，点确定无反应）。
      _bindNewProjectDialogForm(btnConfirm, btnCancel, btnClose, inpName, dialog, closeDialog, onSubmit);
      // 重置
      inpName.value = '';
      inpPath.value = '';
      document.querySelector('input[name="projectSource"][value="scratch"]').checked = true;
      document.getElementById('inpCloneUrl').value = '';
      document.getElementById('chkProjectRemoteEnable').checked = false;
      document.getElementById('projectRemoteForm').style.display = 'none';
      document.getElementById('inpProjectRemoteHost').value = '';
      document.getElementById('inpProjectRemoteHost').style.display = 'none';
      _updateProjectSourceFields('scratch');

      // 加载默认远程配置
      dialog.style.display = 'flex';
      setTimeout(function() { inpName.focus(); }, 100);

      function closeDialog() { dialog.style.display = 'none'; }

      function onSubmit() {
        var name = inpName.value.trim();
        if (!name) { inpName.focus(); return; }
        var path = inpPath.value.trim();

        // 收集来源信息
        var source = document.querySelector('input[name="projectSource"]:checked')?.value || 'scratch';
        var cloneUrl = source === 'clone' ? document.getElementById('inpCloneUrl').value.trim() : '';
        var template = source === 'template' ? document.getElementById('selProjectTemplate').value : '';

        // 收集远程信息
        var remoteInfo = null;
        if (source !== 'clone' && document.getElementById('chkProjectRemoteEnable').checked) {
          var provider = document.getElementById('selProjectRemoteProvider').value;
          remoteInfo = {
            provider: provider,
            host: document.getElementById('inpProjectRemoteHost').value.trim(),
            owner: document.getElementById('inpProjectRemoteOwner').value.trim(),
            repo: document.getElementById('inpProjectRemoteRepo').value.trim(),
            protocol: document.querySelector('input[name="projectRemoteProtocol"]:checked')?.value || 'ssh',
            autoPush: document.getElementById('chkProjectAutoPush').checked,
          };
          if (provider === 'custom') {
            if (!remoteInfo.host || !remoteInfo.owner || !remoteInfo.repo) remoteInfo = null;
          } else {
            if (!remoteInfo.owner || !remoteInfo.repo) remoteInfo = null;
          }
        }

        // 不关闭对话框，而是显示进度覆盖层
        _showProjectProgress(true, source, cloneUrl);
        doCreateProject(name, path, source, cloneUrl, template, remoteInfo);
      }

      // 来源切换
      document.querySelectorAll('input[name="projectSource"]').forEach(function(el) {
        el.addEventListener('change', function() {
          _updateProjectSourceFields(this.value);
        });
      });

      // 远程启用/禁用
      document.getElementById('chkProjectRemoteEnable').addEventListener('change', function() {
        document.getElementById('projectRemoteForm').style.display = this.checked ? 'block' : 'none';
      });

      // 方案选择器切换
      var selPreset = document.getElementById('selProjectPreset');
      if (selPreset) {
        selPreset.addEventListener('change', function() {
          var name = this.value;
          if (!name) return;
          fetch('/api/ui/git/defaults').then(function(r) { return r.json(); }).then(function(j) {
            var def = j.defaults || {};
            if (!def.presets && def.provider) {
              def.presets = [{ name: '默认', provider: def.provider, owner: def.owner || '', host: def.host || '', protocol: def.protocol || 'ssh', autoPush: !!def.autoPush }];
            }
            _applyPreset(name, def.presets || []);
          }).catch(function() {});
        });
      }

      // 远程输入实时预览
      ['selProjectRemoteProvider', 'inpProjectRemoteHost', 'inpProjectRemoteOwner', 'inpProjectRemoteRepo'].forEach(function(id) {
        var el = document.getElementById(id);
        if (el) el.addEventListener('change', _updateProjectRemotePreview);
      });
      document.querySelectorAll('input[name="projectRemoteProtocol"]').forEach(function(el) {
        if (el) el.addEventListener('change', _updateProjectRemotePreview);
      });
    }
  } catch (e) {
    // 不要静默吞掉：此处失败会导致「新建项目」按钮完全无响应，必须留痕。
    console.error('[initWebUiSessionsPanels] 初始化失败：', e);
  }
}

initWebUiSessionsPanels();
