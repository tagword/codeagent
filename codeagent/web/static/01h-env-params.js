/* 01h-env-params.js — 配置页「全部参数」区块。
 * 数据来自 GET /api/ui/env/params（注册表 codeagent/core/env_params.py 驱动），
 * 分为「终端用户参数」(group=user) 与「系统与调试参数」(group=system)。
 * 整个模块默认隐藏：只有 config/env 里 CODEAGENT_ENV_PARAMS_SHOW_ALL=1 时后端才放行
 * GET/POST /api/ui/env/params（否则 404），前端拿到 404 就保持 fieldset hidden 且不打扰用户。
 * 可见时默认只显示终端用户参数；打开右上角「显示全部参数」开关后才显示系统与调试参数（状态记 localStorage）。
 * 每组内部再按注册表的 category 分小节（details 折叠）：user 组默认展开，system 组默认折叠，搜索命中时自动展开。
 * 只提交改动过的字段；secret 返回 MASK，未改动时原样回传会被后端忽略。 */
(function initEnvParams() {
  var MASK = '******';
  var SHOWALL_KEY = 'ca.envParams.showAll';
  var state = { params: [], originals: {}, loaded: false, showAll: false };

  function el(id) { return document.getElementById(id); }

  function hideModule() {
    var fs = el('fieldsetEnvParams');
    if (fs) fs.hidden = true;
  }

  function readShowAll() {
    try { return localStorage.getItem(SHOWALL_KEY) === '1'; } catch (_) { return false; }
  }

  function writeShowAll(v) {
    try { localStorage.setItem(SHOWALL_KEY, v ? '1' : '0'); } catch (_) {}
  }

  function syncShowAll() {
    var t = el('chkEnvParamsShowAll');
    if (t) {
      t.classList.toggle('on', state.showAll);
      t.setAttribute('aria-checked', state.showAll ? 'true' : 'false');
    }
    var g = el('envParamsSystemGroup');
    if (g) g.style.display = state.showAll ? '' : 'none';
  }

  function setStatus(text, isErr) {
    var s = el('envParamsStatus');
    if (!s) return;
    s.textContent = text || '';
    s.classList.toggle('is-err', !!isErr);
  }

  function inputFor(p) {
    var wrap = document.createElement('div');
    wrap.className = 'env-param-row';
    wrap.dataset.key = p.key;
    wrap.dataset.search = (p.key + ' ' + (p.label || '') + ' ' + (p.desc || '')).toLowerCase();

    var label = document.createElement('label');
    label.className = 'form-label env-param-row__label';
    label.htmlFor = 'envParam_' + p.key;
    label.textContent = p.label || p.key;
    label.title = p.key;
    wrap.appendChild(label);

    var ctrl;
    if (p.type === 'bool') {
      ctrl = document.createElement('input');
      ctrl.type = 'checkbox';
      ctrl.checked = String(p.value) === '1';
      ctrl.className = 'env-param-row__check';
    } else {
      ctrl = document.createElement('input');
      ctrl.type = p.type === 'int' ? 'number' : (p.type === 'secret' ? 'password' : 'text');
      if (p.type === 'int') ctrl.step = '1';
      ctrl.value = p.value == null ? '' : String(p.value);
      ctrl.className = 'form-input-sm env-param-row__input';
      ctrl.placeholder = p.default ? '默认 ' + p.default : '默认空';
    }
    ctrl.id = 'envParam_' + p.key;
    ctrl.dataset.key = p.key;
    ctrl.dataset.type = p.type;
    wrap.appendChild(ctrl);

    var hint = document.createElement('span');
    hint.className = 'env-param-row__hint';
    var meta = [p.key];
    if (p.default) meta.push('默认：' + p.default);
    if (p.restart) meta.push('需重启');
    hint.textContent = meta.join(' · ') + (p.desc ? ' — ' + p.desc : '');
    wrap.appendChild(hint);
    return wrap;
  }

  function categoryBlock(cat, params, openByDefault) {
    var sec = document.createElement('details');
    sec.className = 'env-params-cat';
    sec.dataset.category = cat.id || '';
    sec.open = !!openByDefault;
    var sum = document.createElement('summary');
    sum.className = 'env-params-cat__title';
    sum.textContent = (cat.label || cat.id) + ' · ' + params.length + ' 项';
    sec.appendChild(sum);
    if (cat.desc) {
      var d = document.createElement('p');
      d.className = 'env-params-cat__desc';
      d.textContent = cat.desc;
      sec.appendChild(d);
    }
    params.forEach(function (p) { sec.appendChild(inputFor(p)); });
    return sec;
  }

  function render(listEl, params, cats, openByDefault) {
    if (!listEl) return;
    listEl.innerHTML = '';
    var byCat = {};
    params.forEach(function (p) {
      var cid = p.category || 'other';
      (byCat[cid] = byCat[cid] || []).push(p);
    });
    var known = {};
    (cats || []).forEach(function (c) {
      if (!byCat[c.id]) return;
      known[c.id] = true;
      listEl.appendChild(categoryBlock(c, byCat[c.id], openByDefault));
    });
    Object.keys(byCat).forEach(function (cid) {
      if (known[cid]) return;  // 注册表没登记的分类：兜底渲染
      listEl.appendChild(categoryBlock({ id: cid, label: cid, desc: '' }, byCat[cid], openByDefault));
    });
  }

  function renderStatus() {
    if (!state.loaded) return;
    var users = state.params.filter(function (p) { return p.group !== 'system'; }).length;
    var systems = state.params.length - users;
    var txt = '共 ' + state.params.length + ' 项 · 当前显示终端用户 ' + users + ' 项';
    if (state.showAll) txt += ' + 系统与调试 ' + systems + ' 项';
    else if (systems) txt += '（已隐藏系统与调试 ' + systems + ' 项，打开「显示全部参数」查看）';
    setStatus(txt, false);
  }

  function applyFilter() {
    var q = (el('inpEnvParamsSearch') && el('inpEnvParamsSearch').value || '').trim().toLowerCase();
    var rows = document.querySelectorAll('#envParamsBody .env-param-row');
    var visible = 0;
    rows.forEach(function (row) {
      var inSystemGroup = !!row.closest('#envParamsSystemGroup');
      var groupHidden = inSystemGroup && !state.showAll;
      var hit = !groupHidden && (!q || row.dataset.search.indexOf(q) >= 0);
      row.style.display = hit ? '' : 'none';
      if (hit) visible++;
    });
    document.querySelectorAll('#envParamsBody .env-params-cat').forEach(function (cat) {
      var any = false;
      cat.querySelectorAll('.env-param-row').forEach(function (r) {
        if (r.style.display !== 'none') any = true;
      });
      cat.style.display = any ? '' : 'none';
      if (q && any) cat.open = true;  // 搜索命中时自动展开分类
    });
    if (q && state.loaded) {
      setStatus(visible ? '匹配 ' + visible + ' 项' : '没有匹配的参数', false);
    } else if (state.loaded) {
      renderStatus();
    }
  }

  function currentValue(ctrl) {
    return ctrl.type === 'checkbox' ? (ctrl.checked ? '1' : '0') : String(ctrl.value == null ? '' : ctrl.value);
  }

  async function load() {
    setStatus('加载中…', false);
    var body = el('envParamsBody');
    var actions = el('envParamsActions');
    try {
      var r = await fetch('/api/ui/env/params');
      if (r.status === 404) { hideModule(); return; }  // 模块未开启：静默隐藏
      if (!r.ok) throw new Error(r.statusText || ('HTTP ' + r.status));
      var fs = el('fieldsetEnvParams');
      if (fs) fs.hidden = false;
      var j = await r.json();
      var params = Array.isArray(j.params) ? j.params : [];
      state.params = params;
      state.originals = {};
      params.forEach(function (p) { state.originals[p.key] = p.value == null ? '' : String(p.value); });
      var users = params.filter(function (p) { return p.group !== 'system'; });
      var systems = params.filter(function (p) { return p.group === 'system'; });
      var groups = {};
      (j.groups || []).forEach(function (g) { groups[g.id] = g; });
      if (el('envParamsUserDesc')) el('envParamsUserDesc').textContent = (groups.user && groups.user.desc) || '';
      if (el('envParamsSystemDesc')) el('envParamsSystemDesc').textContent = (groups.system && groups.system.desc) || '';
      var cats = Array.isArray(j.categories) ? j.categories : [];
      render(el('envParamsUserList'), users,
        cats.filter(function (c) { return c.group !== 'system'; }), true);
      render(el('envParamsSystemList'), systems,
        cats.filter(function (c) { return c.group === 'system'; }), false);
      state.loaded = true;
      syncShowAll();
      if (body) body.style.display = '';
      if (actions) actions.hidden = false;
      if (!params.length) {
        setStatus('参数注册表为空（codeagent/core/env_params.py 未定义任何参数）', true);
      } else {
        body.style.display = '';
        actions.hidden = false;
        renderStatus();
        applyFilter();
      }
    } catch (e) {
      state.loaded = false;
      if (body) body.style.display = 'none';
      if (actions) actions.hidden = true;
      setStatus('加载失败：' + String(e) + '（点「重新加载」重试）', true);
    }
  }

  async function save() {
    var status = el('envParamsSaveStatus');
    if (status) { status.textContent = '保存中…'; status.classList.remove('is-err'); }
    var payload = {};
    var count = 0;
    document.querySelectorAll('#envParamsBody input[data-key]').forEach(function (ctrl) {
      var key = ctrl.dataset.key;
      var val = currentValue(ctrl);
      if (val === state.originals[key]) return;
      if (ctrl.dataset.type === 'secret' && val === MASK) return;
      payload[key] = val;
      count++;
    });
    if (!count) {
      if (status) status.textContent = '没有改动';
      return;
    }
    try {
      var r = await fetch('/api/ui/env/params', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ values: payload }),
      });
      if (r.status === 404) { hideModule(); return; }
      var j = await r.json().catch(function () { return {}; });
      if (!r.ok) throw new Error(j.detail || r.statusText);
      if (status) status.textContent = j.hint || ('已保存 ' + count + ' 项');
      if (status) status.classList.remove('is-err');
      await load();
    } catch (e) {
      if (status) {
        status.classList.add('is-err');
        status.textContent = '保存失败：' + String(e);
      }
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    if (!el('fieldsetEnvParams')) return;
    state.showAll = readShowAll();
    syncShowAll();
    load();
    var search = el('inpEnvParamsSearch');
    if (search) search.addEventListener('input', applyFilter);
    var showAllBtn = el('btnEnvParamsShowAll');
    if (showAllBtn) {
      var flipShowAll = function () {
        state.showAll = !state.showAll;
        writeShowAll(state.showAll);
        syncShowAll();
        applyFilter();
      };
      showAllBtn.addEventListener('click', flipShowAll);
      showAllBtn.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); flipShowAll(); }
      });
    }
    var reloadBtn = el('btnEnvParamsReload');
    if (reloadBtn) reloadBtn.addEventListener('click', load);
    var saveBtn = el('btnEnvParamsSave');
    if (saveBtn) saveBtn.addEventListener('click', save);
  });
})();
