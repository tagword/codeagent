/**
 * 用户说话录音本地保存（开关 + 上报）。
 * - 开关：复选框 voiceRecordChk，记忆在 localStorage oa_save_voice_audio
 * - 全双工（06e）/ 长按语音（06d）通过 window.__voiceRecord.save(b64) 上报
 * - 识别出文本后 attachText(id, text) 补写同名 .txt
 * - 服务端：POST /api/audio/record → ~/.codeagent/recordings/日期/HHMMSS-mmm.wav
 */
(function () {
  'use strict';

  var LS_KEY = 'oa_save_voice_audio';
  var chk = document.getElementById('voiceRecordChk');
  var hint = document.getElementById('voiceRecordHint');
  var info = null; // GET /api/audio/record 返回 {dir, today_count}

  function isEnabled() {
    try { return localStorage.getItem(LS_KEY) === '1'; } catch (_) { return false; }
  }

  function setHint() {
    if (!hint) return;
    if (!isEnabled()) { hint.textContent = '录音保存：关闭'; return; }
    if (!info) { hint.textContent = '录音保存：开启'; return; }
    hint.textContent = '录音保存：开启（今天已存 ' + info.today_count + ' 段 → ' + info.dir + '）';
  }

  function render() {
    if (chk) chk.checked = isEnabled();
    setHint();
  }

  function setEnabled(on) {
    try { localStorage.setItem(LS_KEY, on ? '1' : '0'); } catch (_) {}
    render();
  }

  async function loadInfo() {
    try {
      var resp = await fetch('/api/audio/record', { credentials: 'same-origin' });
      if (!resp.ok) return;
      info = await resp.json();
      setHint();
    } catch (_) {}
  }

  /** 上报一段 16k int16 base64 音频；未开启返回 null，否则返回 Promise<id|null> */
  function save(audioBase64, sampleRate) {
    if (!isEnabled() || !audioBase64) return null;
    return fetch('/api/audio/record', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ audio_base64: audioBase64, sample_rate: sampleRate || 16000 })
    }).then(function (resp) {
      if (!resp.ok) return null;
      return resp.json();
    }).then(function (data) {
      if (!data || !data.id) return null;
      if (info) { info.today_count = (info.today_count || 0) + 1; setHint(); }
      return data.id;
    }).catch(function () { return null; });
  }

  /** 补写识别文本（sidecar .txt）；失败静默 */
  function attachText(id, text) {
    if (!id || !text || !isEnabled()) return;
    fetch('/api/audio/record-text', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ id: id, text: String(text).slice(0, 4000) })
    }).catch(function () {});
  }

  if (chk) chk.addEventListener('change', function () { setEnabled(chk.checked); });

  window.__voiceRecord = {
    isEnabled: isEnabled,
    setEnabled: setEnabled,
    save: save,
    attachText: attachText,
    refresh: loadInfo,
    __setInfo: function (j) { info = j; setHint(); }
  };

  render();
  loadInfo();
})();
