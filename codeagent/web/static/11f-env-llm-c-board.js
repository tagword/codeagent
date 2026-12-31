/* ================================================================
 * 11f-env-llm-c-board.js
 *   LLM Preset 看板与网络层：
 *     - 渲染 (renderPresetBoard)：平铺列表 + 顶部「默认模型」槽位行
 *     - 默认行 (renderDefaultSlotsRow)：每个能力槽位一个下拉，写 default_preset_ids[slot]
 *     - 网络 (loadLlmPresets)：拉 /api/ui/llm/presets 写回缓存
 *     - 卡片 (buildPresetCard)：单条 preset 的卡片 + 展开/编辑
 *     - 新建 (showNewPresetForm)：点 + 添加 时插入临时表单
 *     - init IIFE：DOMContentLoaded 时绑定 + 首次加载
 *
 *   依赖 11f-env-llm-a-state.js (inferPresetUseType / llmDefaultId /
 *     PRESET_USE_TYPE_LABELS / PRESET_CAPABILITY_SLOTS / PRESET_DEFAULT_SLOTS /
 *     PRESET_BOARD_EMPTY_HINTS / providerLabel / resolvePresetProviderId /
 *     presetCapabilities / presetSupportsCapability)
 *        11f-env-llm-b-form.js (presetFormHtml / wirePresetForm /
 *     wirePresetSaveAndTest / setSelectedCapabilities / getSelectedCapabilities /
 *     syncPresetFormFromProvider / refreshPresetCopyFromOptions /
 *     updatePresetCapabilityHint / updatePresetModelCapHint / presetCardTitle)
 *   上游依赖：00-utils.js (escapeHtml)。
 *
 *   DOM 缓存：llmDom = { list, status, btnAdd, btnRefresh } 在 init IIFE
 *   中一次性 getElementById 填充，避免 8 处散落调用。
 * ================================================================ */

const llmDom = {};

function renderPresetBoard(presets) {
  const list = llmDom.list;
  if (!list) return;
  list.innerHTML = '';
  list.className = 'preset-board';

  // 顶部：按能力分别指定默认模型（一个槽位一个下拉）
  list.appendChild(renderDefaultSlotsRow(presets));

  const cards = document.createElement('div');
  cards.className = 'preset-board-list';
  if (!presets.length) {
    const empty = document.createElement('p');
    empty.className = 'preset-board-section__empty';
    empty.textContent = '暂无预设，点右上角“+ 新增”添加模型';
    cards.appendChild(empty);
  } else {
    presets.forEach(function(p) {
      cards.appendChild(buildPresetCard(p));
    });
  }
  list.appendChild(cards);
}

/** 顶部「默认模型」行：每个能力槽位一个下拉，写 default_preset_ids[slot]。 */
function renderDefaultSlotsRow(presets) {
  const defaults = window._llmDefaultPresetIds || {};
  const row = document.createElement('div');
  row.className = 'preset-defaults';
  PRESET_DEFAULT_SLOTS.forEach(function(def) {
    const item = document.createElement('label');
    item.className = 'preset-defaults__item';

    const label = document.createElement('span');
    label.className = 'preset-defaults__label';
    label.textContent = PRESET_USE_TYPE_LABELS[def.cap] || def.cap;

    const sel = document.createElement('select');
    sel.className = 'form-input-sm preset-defaults__select';
    sel.setAttribute('data-slot', def.slot);

    const ph = document.createElement('option');
    ph.value = '';
    ph.textContent = '未配置';
    sel.appendChild(ph);

    presets.filter(function(p) { return presetSupportsCapability(p, def.cap); })
      .forEach(function(p) {
        const o = document.createElement('option');
        o.value = p.id || '';
        o.textContent = presetCardTitle(p);
        sel.appendChild(o);
      });

    const cur = String(defaults[def.slot] || '');
    sel.value = cur;
    if (sel.value !== cur) sel.value = '';

    sel.addEventListener('change', function() {
      setPresetDefaultForSlot(def.slot, sel.value || '');
    });

    item.appendChild(label);
    item.appendChild(sel);
    row.appendChild(item);
  });
  return row;
}

async function setPresetDefaultForSlot(slot, presetId) {
  const st = llmDom.status;
  try {
    const r = await fetch('/api/ui/llm/presets/default', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ preset_id: presetId, use_type: slot }),
    });
    const j = await r.json().catch(function() { return {}; });
    if (!r.ok) throw new Error(j.detail || r.statusText);
    await loadLlmPresets();
    if (typeof refreshMultimodalModelSelects === 'function') {
      await refreshMultimodalModelSelects();
    } else {
      refreshChatModelSelect();
    }
  } catch (e) {
    if (st) { st.classList.add('is-err'); st.textContent = String(e); }
  }
}

async function loadLlmPresets() {
  const list = llmDom.list;
  const status = llmDom.status;
  if (!list) return;
  if (status) status.classList.remove('is-err');
  try {
    await ensureProviderCatalog();
    const r = await fetch('/api/ui/llm/presets');
    if (!r.ok) throw new Error((await r.json()).detail || r.statusText);
    const j = await r.json();
    const presets = j.presets || [];
    window._llmPresetsCache = presets;
    window._llmDefaultId = j.default_id || '';
    llmDefaultId = j.default_id || '';
    window._llmDefaultPresetIds = j.default_preset_ids || {};
    if (j.providers && j.providers.length) llmProviderCatalog = j.providers;

    renderPresetBoard(presets);

    if (status) {
      status.classList.remove('is-err');
      status.textContent = '共 ' + presets.length + ' 个预设';
    }
    if (typeof refreshMultimodalModelSelects === 'function') {
      refreshMultimodalModelSelects().catch(function() {});
    }
  } catch (e) {
    if (status) {
      status.classList.add('is-err');
      status.textContent = '加载预设失败：' + String(e);
    }
  }
}

function buildPresetCard(p) {
  const wrap = document.createElement('div');
  wrap.className = 'preset-card-wrap';
  const header = document.createElement('div');
  header.className = 'preset-card';

  const info = document.createElement('div');
  info.className = 'preset-card__info';

  const nameRow = document.createElement('div');
  nameRow.className = 'preset-card__name';
  nameRow.textContent = presetCardTitle(p);
  const provBadge = document.createElement('span');
  provBadge.className = 'preset-card__badge preset-card__badge--provider';
  provBadge.textContent = providerLabel(p);
  nameRow.appendChild(provBadge);

  // 能力徽标：只显示用户勾选的能力；被设为该能力默认的标「默认」
  const defaultIds = window._llmDefaultPresetIds || {};
  presetCapabilities(p).forEach(function(cap) {
    const slot = PRESET_CAPABILITY_SLOTS[cap] || cap;
    const isDef = !!p.id && defaultIds[slot] === p.id;
    const capBadge = document.createElement('span');
    capBadge.className = 'preset-card__badge preset-card__badge--cap' + (isDef ? ' is-default' : '');
    capBadge.textContent = (PRESET_USE_TYPE_LABELS[cap] || cap) + (isDef ? ' · 默认' : '');
    nameRow.appendChild(capBadge);
  });

  const detail = document.createElement('div');
  detail.className = 'preset-card__detail';
  const modelTxt = (p.model_label || p.model || '').trim();
  const urlHint = (p.base_url || '').trim();
  detail.textContent = (modelTxt ? modelTxt + ' · ' : '') +
    (urlHint ? urlHint + ' · ' : '') +
    (p.api_key ? '已配置 Key' : '未配置 Key');

  info.appendChild(nameRow);
  info.appendChild(detail);

  const actions = document.createElement('div');
  actions.className = 'preset-card__actions';

  const btnDel = document.createElement('button');
  btnDel.type = 'button';
  btnDel.className = 'btn btn--ghost btn--xs preset-del';
  btnDel.textContent = '删除';
  btnDel.addEventListener('click', async function(ev) {
    ev.stopPropagation();
    if (!confirm('确定删除预设「' + presetCardTitle(p) + '」？')) return;
    try {
      const dr = await fetch('/api/ui/llm/presets/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ preset_id: p.id }),
      });
      const dj = await dr.json().catch(function() { return {}; });
      if (!dr.ok) throw new Error(dj.detail || dr.statusText);
      await loadLlmPresets();
      if (typeof refreshMultimodalModelSelects === 'function') {
        await refreshMultimodalModelSelects();
      } else {
        refreshChatModelSelect();
        if (typeof refreshTtsOptions === 'function') refreshTtsOptions().catch(function() {});
      }
    } catch (e) {
      const st = llmDom.status;
      if (st) { st.classList.add('is-err'); st.textContent = String(e); }
    }
  });
  actions.appendChild(btnDel);

  header.appendChild(info);
  header.appendChild(actions);

  const editWrap = document.createElement('div');
  editWrap.className = 'preset-edit-wrap';
  editWrap.style.display = 'none';

  const editStatus = document.createElement('div');
  editStatus.className = 'status-line';

  editWrap.innerHTML = presetFormHtml(p);
  editWrap.appendChild(editStatus);
  wirePresetForm(editWrap, p);

  const toggleEdit = function(show) {
    editWrap.style.display = show ? 'block' : 'none';
    editStatus.textContent = '';
    editStatus.classList.remove('is-err');
  };
  header.style.cursor = 'pointer';
  header.addEventListener('click', function(e) {
    if (e.target.closest('.btn') || e.target.closest('.preset-card__actions')) return;
    const opening = editWrap.style.display !== 'block';
    toggleEdit(opening);
    if (opening) {
      syncPresetFormFromProvider(editWrap, {
        providerId: resolvePresetProviderId(p),
        modelId: p.model || '',
        capabilities: presetCapabilities(p),
      });
      refreshPresetCopyFromOptions(editWrap);
      updatePresetCapabilityHint(editWrap);
      updatePresetModelCapHint(editWrap);
    }
  });

  editWrap.querySelector('.preset-cancel-btn').addEventListener('click', function() { toggleEdit(false); });
  wirePresetSaveAndTest(editWrap, editStatus, {
    presetId: p.id,
    onSaved: function() { toggleEdit(false); },
  });

  wrap.appendChild(header);
  wrap.appendChild(editWrap);
  return wrap;
}

function showNewPresetForm(preferredUseType) {
  const list = llmDom.list;
  if (!list) return;
  const cards = list.querySelector('.preset-board-list') || list;

  const existing = list.querySelector('.preset-card-wrap.is-new');
  if (existing) existing.remove();

  const useType = (preferredUseType || 'chat').trim();
  const wrap = document.createElement('div');
  wrap.className = 'preset-card-wrap is-new';

  const editWrap = document.createElement('div');
  editWrap.className = 'preset-edit-wrap';
  editWrap.style.display = 'block';
  const editStatus = document.createElement('div');
  editStatus.className = 'status-line';

  const seed = { provider: 'deepseek', provider_stored: 'deepseek', use_type: useType, capabilities: [useType] };
  if (useType === 'vision' || useType === 'image' || useType === 'audio') {
    seed.provider = 'ollama';
    seed.provider_stored = 'ollama';
  }

  editWrap.innerHTML = presetFormHtml(seed);
  editWrap.appendChild(editStatus);

  editWrap.querySelector('.preset-cancel-btn').addEventListener('click', function() { wrap.remove(); });
  wirePresetForm(editWrap, seed);
  wirePresetSaveAndTest(editWrap, editStatus, {
    onSaved: function() { wrap.remove(); },
  });

  wrap.appendChild(editWrap);

  const empty = cards.querySelector('.preset-board-section__empty');
  if (empty) empty.remove();
  cards.insertBefore(wrap, cards.firstChild);

  setSelectedCapabilities(editWrap, [useType]);
  syncPresetFormFromProvider(editWrap, { capabilities: [useType], providerId: resolvePresetProviderId(seed) });
  wrap.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

(function () {
  // 一次性填充 DOM 缓存（避免 8 处散落 getElementById）
  [
    ['list',       'llmPresetList'],
    ['status',     'llmPresetStatus'],
    ['btnAdd',     'btnLlmPresetAdd'],
    ['btnRefresh', 'btnLlmPresetRefresh'],
  ].forEach(function(pair) {
    llmDom[pair[0]] = document.getElementById(pair[1]);
  });
  if (llmDom.btnAdd) llmDom.btnAdd.addEventListener('click', function() { showNewPresetForm('chat'); });
  if (llmDom.btnRefresh) llmDom.btnRefresh.addEventListener('click', function () { loadLlmPresets(); });
  loadLlmPresets();
})();
