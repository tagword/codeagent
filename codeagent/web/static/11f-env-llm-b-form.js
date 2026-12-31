/* ================================================================
 * 11f-env-llm-b-form.js
 *   LLM Preset 编辑表单：
 *     - 标签/segment 构造
 *     - 整张表单 HTML（presetFormHtml）
 *     - 表单 ↔ 状态的双向同步（syncPresetConnectionVisibility /
 *       refreshPresetCopyFromOptions / applyConnectionFromPreset /
 *       refreshPresetModelOptions / syncPresetFormFromProvider）
 *     - 收集器（collectPresetPayload）
 *     - 事件绑定（wirePresetForm / wirePresetSaveAndTest）
 *
 *   依赖 11f-env-llm-a-state.js（按字母序保证加载）。
 *   上游依赖：00-utils.js (escAttr)。
 * ================================================================ */

function setSelectValue(sel, value) {
  if (!sel || value == null || value === '') return;
  sel.value = value;
  if (sel.value !== value) {
    for (let i = 0; i < sel.options.length; i++) {
      if (sel.options[i].value === value) {
        sel.selectedIndex = i;
        break;
      }
    }
  }
}

function presetAutoId(provider, model) {
  const raw = ((provider || 'custom').trim() || 'custom') + '_' + ((model || '').trim() || 'default');
  return raw
    .replace(/[^a-zA-Z0-9\u4e00-\u9fff_-]+/g, '_')
    .replace(/_+/g, '_')
    .replace(/^_|_$/g, '')
    .toLowerCase() || 'preset';
}

function presetCardTitle(p) {
  if (!p) return '未命名';
  const prov = providerLabel(p);
  const model = (p.model_label || p.model || '').trim();
  return model ? prov + ' · ' + model : prov;
}

function presetProviderOptionsHtml(selectedId, includeCustom) {
  let opts = '';
  llmProviderCatalog.forEach(function(prov) {
    if (prov.id === 'custom' && !includeCustom) return;
    const sel = prov.id === selectedId ? ' selected' : '';
    opts += '<option value="' + escAttr(prov.id) + '">' + escAttr(prov.label || prov.id) + '</option>';
  });
  return opts;
}

/** 能力多选 chips（一个模型一份配置，可同时勾 对话 + 识图 + …）。 */
function presetCapabilityChipsHtml(selectedCaps) {
  var caps = Array.isArray(selectedCaps) && selectedCaps.length ? selectedCaps : ['chat'];
  var html = '<div class="preset-cap-chips" role="group" aria-label="能力">';
  PRESET_USE_TYPE_ORDER.forEach(function(ut) {
    var label = PRESET_USE_TYPE_LABELS[ut] || ut;
    var on = caps.indexOf(ut) >= 0 ? ' is-active' : '';
    var use = PRESET_CAPABILITY_USES[ut] ? ' title="' + escAttr(PRESET_CAPABILITY_USES[ut]) + '"' : '';
    html += '<button type="button" class="preset-cap-chip' + on + '" data-cap="' + escAttr(ut) + '"' + use + '>' + escAttr(label) + '</button>';
  });
  html += '</div>';
  return html;
}

function getSelectedCapabilities(editWrap) {
  if (!editWrap) return ['chat'];
  var caps = [];
  editWrap.querySelectorAll('.preset-cap-chip.is-active').forEach(function(btn) {
    var c = btn.getAttribute('data-cap');
    if (c && caps.indexOf(c) < 0) caps.push(c);
  });
  return caps.length ? caps : ['chat'];
}

function setSelectedCapabilities(editWrap, caps) {
  if (!editWrap) return;
  var list = Array.isArray(caps) && caps.length ? caps : ['chat'];
  editWrap.querySelectorAll('.preset-cap-chip').forEach(function(btn) {
    btn.classList.toggle('is-active', list.indexOf(btn.getAttribute('data-cap')) >= 0);
  });
}

function presetFormHtml(p) {
  p = p || {};
  const provider = resolvePresetProviderId(p);
  const manualConn = providerNeedsManualConnection(provider);
  const authNone = !p.auth_scheme || p.auth_scheme === 'None' || p.auth_scheme === '';
  return (
    '<label class="form-label">能力（可多选）</label>' +
    presetCapabilityChipsHtml(presetCapabilities(p)) +
    '<label class="form-label">服务商</label>' +
    '<select class="preset-fld-provider md-select" style="max-width:100%;">' +
    presetProviderOptionsHtml(provider, true) +
    '</select>' +
    '<div class="preset-catalog-fields"' + (manualConn ? ' style="display:none;"' : '') + '>' +
    '  <label class="form-label">模型</label>' +
    '  <select class="preset-fld-model-id md-select" style="max-width:100%;"></select>' +
    '  <p class="form-hint preset-model-cap-hint" style="margin:var(--sp-1) 0 0;"></p>' +
    '  <div class="preset-manual-model-row" style="display:none;">' +
    '    <label class="form-label">模型名称（手动）</label>' +
    '    <input class="preset-fld-model-manual" type="text" placeholder="模型 id，如 qwen2.5:7b"/>' +
    '  </div>' +
    '</div>' +
    '<div class="preset-connection-fields"' + (manualConn ? '' : ' style="display:none;"') + '>' +
    '  <label class="form-label">Base URL</label>' +
    '  <input class="preset-fld-base" type="text" placeholder="http://127.0.0.1:11434/v1" value="' + escAttr(p.base_url || '') + '"/>' +
    '  <label class="form-label">模型名称</label>' +
    '  <input class="preset-fld-model" type="text" placeholder="服务端 model id" value="' + escAttr(p.model || '') + '"/>' +
    '  <label class="form-label">认证</label>' +
    '  <select class="preset-fld-scheme md-select" style="max-width:100%;">' +
    '    <option' + (!authNone ? ' selected' : '') + '>Bearer</option>' +
    '    <option' + (authNone ? ' selected' : '') + '>None</option>' +
    '  </select>' +
    '</div>' +
    '<label class="form-label">API Key</label>' +
    '<input class="preset-fld-key" type="password" placeholder="本地部署可留空" value="' + escAttr(p.api_key || '') + '"/>' +
    '<label class="form-label">最大输出 tokens</label>' +
    '<input class="preset-fld-max-tokens" type="number" min="256" max="65536" step="512" style="width:100%;" value="' + (p.max_tokens || 8192) + '"/>' +
    '<div class="preset-copy-row">' +
    '  <label class="form-label">复制连接</label>' +
    '  <select class="preset-fld-copy-from md-select" style="max-width:100%;"><option value="">从已有预设复制 Base URL / Key…</option></select>' +
    '</div>' +
    '<p class="form-hint preset-capability-hint" style="margin:var(--sp-2) 0 0;"></p>' +
    '<div class="row-actions" style="margin-top: var(--sp-3);">' +
    '  <button type="button" class="btn btn--primary btn--sm preset-save-btn">保存</button>' +
    '  <button type="button" class="btn btn--ghost btn--sm preset-test-btn">测试连接</button>' +
    '  <button type="button" class="btn btn--subtle btn--sm preset-cancel-btn">取消</button>' +
    '</div>'
  );
}

function syncPresetConnectionVisibility(editWrap) {
  if (!editWrap) return;
  const prov = (editWrap.querySelector('.preset-fld-provider') || {}).value || 'deepseek';
  const manual = providerNeedsManualConnection(prov);
  const catalog = editWrap.querySelector('.preset-catalog-fields');
  const connection = editWrap.querySelector('.preset-connection-fields');
  if (catalog) catalog.style.display = manual ? 'none' : '';
  if (connection) connection.style.display = manual ? 'block' : 'none';
  if (manual && prov !== 'custom') {
    const spec = getProviderEntry(prov);
    const baseInp = editWrap.querySelector('.preset-fld-base');
    if (baseInp && !baseInp.value.trim() && spec && spec.default_base_url) {
      baseInp.value = spec.default_base_url;
    }
  }
}

function refreshPresetCopyFromOptions(editWrap) {
  const sel = editWrap && editWrap.querySelector('.preset-fld-copy-from');
  if (!sel) return;
  const curId = editWrap.getAttribute('data-preset-id') || '';
  const presets = window._llmPresetsCache || [];
  sel.innerHTML = '<option value="">从已有预设复制 Base URL / Key…</option>';
  presets.forEach(function(p) {
    if (!p || !p.id || p.id === curId) return;
    const opt = document.createElement('option');
    opt.value = p.id;
    opt.textContent = presetCardTitle(p) + ' · ' + presetUseTypeLabel(p);
    sel.appendChild(opt);
  });
}

function applyConnectionFromPreset(editWrap, source) {
  if (!editWrap || !source) return;
  const provSel = editWrap.querySelector('.preset-fld-provider');
  if (provSel) {
    setSelectValue(provSel, resolvePresetProviderId(source));
  }
  const baseInp = editWrap.querySelector('.preset-fld-base');
  const modelInp = editWrap.querySelector('.preset-fld-model');
  const keyInp = editWrap.querySelector('.preset-fld-key');
  const schemeSel = editWrap.querySelector('.preset-fld-scheme');
  if (baseInp) baseInp.value = source.base_url || '';
  if (modelInp && !modelInp.value.trim()) modelInp.value = source.model || '';
  if (keyInp && !keyInp.value.trim()) keyInp.value = source.api_key || '';
  if (schemeSel) {
    const none = !source.auth_scheme || source.auth_scheme === 'None';
    schemeSel.value = none ? 'None' : 'Bearer';
  }
  syncPresetConnectionVisibility(editWrap);
  syncPresetFormFromProvider(editWrap, {
    providerId: resolvePresetProviderId(source),
    modelId: source.model || '',
  });
  updatePresetCapabilityHint(editWrap);
}

function refreshPresetModelOptions(editWrap, providerId, selectedModelId) {
  const sel = editWrap.querySelector('.preset-fld-model-id');
  const manualRow = editWrap.querySelector('.preset-manual-model-row');
  const manualInp = editWrap.querySelector('.preset-fld-model-manual');
  if (!sel) return;
  // 能力多选后模型下拉不再按用途过滤：列该供应商全部模型
  const rows = listProviderModelsAll(providerId);
  sel.innerHTML = '';
  if (!rows.length) {
    sel.style.display = 'none';
    if (manualRow) manualRow.style.display = 'block';
    if (manualInp && selectedModelId) manualInp.value = selectedModelId;
    return;
  }
  sel.style.display = '';
  if (manualRow) manualRow.style.display = 'none';
  rows.forEach(function(row) {
    const opt = document.createElement('option');
    opt.value = row.id;
    opt.textContent = row.label;
    opt.setAttribute('data-use-type', row.useType);
    if (row.id === selectedModelId) opt.selected = true;
    sel.appendChild(opt);
  });
  if (!sel.value && sel.options.length) sel.selectedIndex = 0;
  updatePresetModelCapHint(editWrap);
}

function syncPresetFormFromProvider(editWrap, initial) {
  initial = initial || {};
  const provSel = editWrap.querySelector('.preset-fld-provider');
  const pid = initial.providerId || (provSel && provSel.value) || 'deepseek';
  if (Array.isArray(initial.capabilities)) setSelectedCapabilities(editWrap, initial.capabilities);
  if (provSel) setSelectValue(provSel, pid);
  syncPresetConnectionVisibility(editWrap);
  refreshPresetModelOptions(editWrap, pid, initial.modelId || '');
  const modelSel = editWrap.querySelector('.preset-fld-model-id');
  if (modelSel && initial.modelId) setSelectValue(modelSel, initial.modelId);
  updatePresetCapabilityHint(editWrap);
}

/** 该模型在供应商目录里属于哪些能力 bucket（仅作「建议能力」提示，不强制）。 */
function catalogCapabilitiesForModel(providerId, modelId) {
  var out = [];
  if (!providerId || !modelId) return out;
  PRESET_USE_TYPE_ORDER.forEach(function(ut) {
    var rows = listProviderModelsGrouped(providerId, ut);
    if (rows.some(function(r) { return r.id === modelId; })) out.push(ut);
  });
  return out;
}

function updatePresetModelCapHint(editWrap) {
  var hint = editWrap && editWrap.querySelector('.preset-model-cap-hint');
  if (!hint) return;
  var prov = (editWrap.querySelector('.preset-fld-provider') || {}).value || '';
  var model = getFormModelName(editWrap) || '';
  var suggested = catalogCapabilitiesForModel(prov, model);
  if (!suggested.length) { hint.textContent = ''; return; }
  var labels = suggested.map(function(c) { return PRESET_USE_TYPE_LABELS[c] || c; }).join('、');
  var selected = getSelectedCapabilities(editWrap);
  var missing = suggested.filter(function(c) { return selected.indexOf(c) < 0; });
  var txt = '该模型在目录中标注：' + labels;
  if (missing.length) {
    txt += '（尚未勾选：' + missing.map(function(c) { return PRESET_USE_TYPE_LABELS[c] || c; }).join('、') + '）';
  }
  hint.textContent = txt;
}

function getFormModelName(editWrap) {
  const prov = (editWrap.querySelector('.preset-fld-provider') || {}).value || 'deepseek';
  if (providerNeedsManualConnection(prov)) {
    return (editWrap.querySelector('.preset-fld-model') || {}).value.trim();
  }
  const modelSel = editWrap.querySelector('.preset-fld-model-id');
  const manual = (editWrap.querySelector('.preset-fld-model-manual') || {}).value.trim();
  if (modelSel && modelSel.style.display !== 'none') return modelSel.value;
  return manual;
}

function formUsesManualConnection(editWrap) {
  const prov = (editWrap.querySelector('.preset-fld-provider') || {}).value || 'deepseek';
  if (providerNeedsManualConnection(prov)) return true;
  const rows = listProviderModelsAll(prov);
  return rows.length === 0;
}

function updatePresetCapabilityHint(editWrap) {
  const hint = editWrap && editWrap.querySelector('.preset-capability-hint');
  if (!hint) return;
  const prov = (editWrap.querySelector('.preset-fld-provider') || {}).value || 'deepseek';
  const caps = getSelectedCapabilities(editWrap);
  const parts = caps.map(function(ut) {
    var label = PRESET_USE_TYPE_LABELS[ut] || ut;
    var use = PRESET_CAPABILITY_USES[ut] || '';
    return label + (use ? '（' + use + '）' : '');
  });
  var lines = ['已选能力：' + parts.join('、')];
  // 每个能力的消费方提示（来自 state 的 PRESET_CAPABILITY_USES）
  caps.forEach(function(ut) {
    var t = (typeof presetCapabilityHint === 'function') ? presetCapabilityHint(prov, ut) : '';
    if (t) lines.push('· ' + t);
  });
  hint.textContent = lines.join('\n');
}

function collectPresetPayload(editWrap, presetId) {
  const provider = (editWrap.querySelector('.preset-fld-provider') || {}).value.trim();
  const key = (editWrap.querySelector('.preset-fld-key') || {}).value.trim();
  const capabilities = getSelectedCapabilities(editWrap);
  // 主用途（兼容字段）：优先非 chat 的能力，否则 chat —— 与后端 _apply_preset_capabilities 对齐
  const useType = capabilities.find(function(c) { return c !== 'chat'; }) || 'chat';
  let maxTokens = parseInt((editWrap.querySelector('.preset-fld-max-tokens') || {}).value, 10);
  if (isNaN(maxTokens) || maxTokens < 256) maxTokens = 8192;
  if (maxTokens > 65536) maxTokens = 65536;
  const manualConn = formUsesManualConnection(editWrap);
  const schemeSel = editWrap.querySelector('.preset-fld-scheme');
  const scheme = schemeSel ? schemeSel.value : 'Bearer';

  if (manualConn) {
    const model = (editWrap.querySelector('.preset-fld-model') || {}).value.trim()
      || getFormModelName(editWrap);
    const prov = provider || 'custom';
    return {
      id: presetId || presetAutoId(prov, model),
      provider: prov,
      use_type: useType,
      capabilities: capabilities,
      base_url: (editWrap.querySelector('.preset-fld-base') || {}).value.trim(),
      model: model,
      api_key: key,
      auth_scheme: scheme === 'None' ? '' : scheme,
      max_tokens: maxTokens,
      advanced: true,
    };
  }

  const model = getFormModelName(editWrap);
  return {
    id: presetId || presetAutoId(provider, model),
    provider: provider,
    use_type: useType,
    capabilities: capabilities,
    model: model,
    api_key: key,
    auth_scheme: 'Bearer',
    max_tokens: maxTokens,
  };
}

function wirePresetForm(editWrap, p) {
  p = p || {};
  if (p.id) editWrap.setAttribute('data-preset-id', p.id);
  setSelectedCapabilities(editWrap, presetCapabilities(p));

  syncPresetFormFromProvider(editWrap, {
    providerId: resolvePresetProviderId(p),
    modelId: p.model || '',
    capabilities: presetCapabilities(p),
  });
  refreshPresetCopyFromOptions(editWrap);

  const provSel = editWrap.querySelector('.preset-fld-provider');
  if (provSel) {
    provSel.addEventListener('change', function() {
      syncPresetConnectionVisibility(editWrap);
      syncPresetFormFromProvider(editWrap, { capabilities: getSelectedCapabilities(editWrap) });
      updatePresetModelCapHint(editWrap);
    });
  }

  editWrap.querySelectorAll('.preset-cap-chip').forEach(function(btn) {
    btn.addEventListener('click', function() {
      btn.classList.toggle('is-active');
      // 至少保留一个能力
      if (!editWrap.querySelector('.preset-cap-chip.is-active')) btn.classList.add('is-active');
      updatePresetCapabilityHint(editWrap);
      updatePresetModelCapHint(editWrap);
    });
  });

  const modelSel = editWrap.querySelector('.preset-fld-model-id');
  const manualInp = editWrap.querySelector('.preset-fld-model-manual');
  const connModelInp = editWrap.querySelector('.preset-fld-model');
  if (modelSel) modelSel.addEventListener('change', function() {
    updatePresetCapabilityHint(editWrap);
    updatePresetModelCapHint(editWrap);
  });
  if (manualInp) manualInp.addEventListener('input', function() {
    updatePresetCapabilityHint(editWrap);
    updatePresetModelCapHint(editWrap);
  });
  if (connModelInp) connModelInp.addEventListener('input', function() {
    updatePresetCapabilityHint(editWrap);
    updatePresetModelCapHint(editWrap);
  });

  const copySel = editWrap.querySelector('.preset-fld-copy-from');
  if (copySel) {
    copySel.addEventListener('change', function() {
      const pid = copySel.value;
      if (!pid) return;
      const src = (window._llmPresetsCache || []).find(function(x) { return x.id === pid; });
      if (src) applyConnectionFromPreset(editWrap, src);
      copySel.value = '';
    });
  }

  updatePresetCapabilityHint(editWrap);
  updatePresetModelCapHint(editWrap);
}

function wirePresetSaveAndTest(editWrap, editStatus, options) {
  options = options || {};
  const presetId = options.presetId || '';

  editWrap.querySelector('.preset-save-btn').addEventListener('click', async function() {
    const kv = collectPresetPayload(editWrap, presetId);
    if (!kv.provider) {
      editStatus.textContent = '请选择服务商';
      editStatus.classList.add('is-err');
      return;
    }
    if (!kv.model) {
      editStatus.textContent = '请填写或选择模型';
      editStatus.classList.add('is-err');
      return;
    }
    if (kv.advanced && !kv.base_url) {
      editStatus.textContent = '请填写 Base URL';
      editStatus.classList.add('is-err');
      return;
    }
    editStatus.textContent = '保存中…';
    editStatus.classList.remove('is-err');
    try {
      const r = await fetch('/api/ui/llm/presets', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify(kv),
      });
      const j = await r.json().catch(function() { return {}; });
      if (!r.ok) throw new Error(j.detail || r.statusText);
      editStatus.textContent = '已保存。';
      if (options.onSaved) options.onSaved();
      await loadLlmPresets();
      if (typeof refreshMultimodalModelSelects === 'function') {
        await refreshMultimodalModelSelects();
      } else {
        refreshChatModelSelect();
        if (typeof refreshTtsOptions === 'function') refreshTtsOptions().catch(function() {});
      }
    } catch (e) {
      editStatus.classList.add('is-err');
      editStatus.textContent = String(e);
    }
  });

  editWrap.querySelector('.preset-test-btn').addEventListener('click', async function() {
    const kv = collectPresetPayload(editWrap, presetId);
    editStatus.textContent = '测试中…';
    editStatus.classList.remove('is-err');
    try {
      const r = await fetch('/api/ui/llm/presets/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify(kv),
      });
      const j = await r.json().catch(function() { return {}; });
      if (!r.ok) throw new Error(j.detail || r.statusText);
      editStatus.textContent = j.model_hint || '测试通过';
    } catch (e) {
      editStatus.classList.add('is-err');
      editStatus.textContent = String(e);
    }
  });
}
