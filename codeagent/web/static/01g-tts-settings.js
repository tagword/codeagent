const TTS_VOICE_KEY = 'oa_tts_voice_id';
const TTS_MODEL_KEY = 'oa_tts_model';

function getSelectedTtsVoice() {
  try { return localStorage.getItem(TTS_VOICE_KEY) || ''; } catch (_) { return ''; }
}

function setSelectedTtsVoice(val) {
  try { localStorage.setItem(TTS_VOICE_KEY, String(val || '').trim()); } catch (_) {}
}

function getSelectedTtsModel() {
  try { return localStorage.getItem(TTS_MODEL_KEY) || ''; } catch (_) { return ''; }
}

function setSelectedTtsModel(val) {
  try { localStorage.setItem(TTS_MODEL_KEY, String(val || '').trim()); } catch (_) {}
}

function getTtsPlaybackSettings() {
  var voiceSel = document.getElementById('ttsVoiceSelect');
  var modelSel = document.getElementById('ttsModelSelect');
  return {
    voice_id: (voiceSel && voiceSel.value) || getSelectedTtsVoice() || '',
    model: (modelSel && modelSel.value) || getSelectedTtsModel() || '',
  };
}

function populateTtsSelects(data) {
  var voiceSel = document.getElementById('ttsVoiceSelect');
  var modelSel = document.getElementById('ttsModelSelect');
  var hint = document.getElementById('ttsVoiceHint');
  if (!voiceSel || !modelSel) return;

  // providers：MiniMax + 火山引擎（豆包语音 2.0）；旧接口无 providers 时按 MiniMax 兜底
  var providers = (data && Array.isArray(data.providers) && data.providers.length)
    ? data.providers
    : [{ id: 'minimax', name: 'MiniMax', configured: !!(data && data.configured),
         voices: (data && data.voices) || [], models: (data && data.models) || [],
         default_voice_id: data && data.default_voice_id, default_model: data && data.default_model }];
  var anyConfigured = providers.some(function(p) { return p.configured; });

  var curVoice = getSelectedTtsVoice();
  var curModel = getSelectedTtsModel();
  voiceSel.innerHTML = '';
  modelSel.innerHTML = '';

  if (!anyConfigured) {
    voiceSel.disabled = true;
    modelSel.disabled = true;
    var o1 = document.createElement('option');
    o1.value = '';
    o1.textContent = '未配置 TTS（MiniMax API Key 或 火山 VOLC_ASR_API_KEY）';
    voiceSel.appendChild(o1);
    var o2 = document.createElement('option');
    o2.value = '';
    o2.textContent = '未配置 TTS（MiniMax API Key 或 火山 VOLC_ASR_API_KEY）';
    modelSel.appendChild(o2);
    if (hint) hint.style.display = '';
    return;
  }

  voiceSel.disabled = false;
  modelSel.disabled = false;
  if (hint) hint.style.display = '';

  // 音色：按 provider 分组，组内再按语种
  providers.forEach(function(p) {
    if (!p.configured) return;
    var langs = {};
    (p.voices || []).forEach(function(v) {
      var lang = v.lang || '其他';
      if (!langs[lang]) langs[lang] = [];
      langs[lang].push(v);
    });
    Object.keys(langs).sort().forEach(function(lang) {
      var og = document.createElement('optgroup');
      og.label = (p.name || p.id) + ' · ' + lang;
      langs[lang].forEach(function(v) {
        var o = document.createElement('option');
        o.value = v.id;
        o.textContent = v.name + ' · ' + v.id;
        if (v.id === curVoice) o.selected = true;
        og.appendChild(o);
      });
      voiceSel.appendChild(og);
    });
  });
  if (curVoice && !Array.from(voiceSel.options).some(function(o) { return o.value === curVoice; })) {
    var extra = document.createElement('option');
    extra.value = curVoice;
    extra.textContent = curVoice + '（自定义）';
    extra.selected = true;
    voiceSel.insertBefore(extra, voiceSel.firstChild);
  }
  if (!voiceSel.value) {
    var firstProv = providers.filter(function(p) { return p.configured; })[0];
    if (firstProv && firstProv.default_voice_id) {
      voiceSel.value = firstProv.default_voice_id;
      setSelectedTtsVoice(voiceSel.value);
    }
  }

  // 模型：按 provider 分组
  providers.forEach(function(p) {
    if (!p.configured) return;
    var og = document.createElement('optgroup');
    og.label = p.name || p.id;
    (p.models || []).forEach(function(m) {
      var o = document.createElement('option');
      o.value = m.id;
      o.textContent = m.name || m.id;
      if (m.id === curModel) o.selected = true;
      og.appendChild(o);
    });
    modelSel.appendChild(og);
  });
  if (!modelSel.value) {
    var firstProv2 = providers.filter(function(p) { return p.configured; })[0];
    if (firstProv2 && firstProv2.default_model) {
      modelSel.value = firstProv2.default_model;
      setSelectedTtsModel(modelSel.value);
    }
  }
}

async function refreshTtsOptions() {
  try {
    var r = await fetch('/api/ui/tts/options');
    if (!r.ok) return;
    var j = await r.json();
    populateTtsSelects(j);
  } catch (_) {}
}

(function initTtsSettings() {
  var voiceSel = document.getElementById('ttsVoiceSelect');
  var modelSel = document.getElementById('ttsModelSelect');
  refreshTtsOptions().catch(function() {});

  voiceSel && voiceSel.addEventListener('change', function() {
    setSelectedTtsVoice(voiceSel.value);
    if (typeof clearAllBubbleTtsCaches === 'function') clearAllBubbleTtsCaches();
  });
  modelSel && modelSel.addEventListener('change', function() {
    setSelectedTtsModel(modelSel.value);
    if (typeof clearAllBubbleTtsCaches === 'function') clearAllBubbleTtsCaches();
  });
})();
