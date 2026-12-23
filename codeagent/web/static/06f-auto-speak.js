/* 自动朗读（auto-speak）—— 输入框打字的回复完成后自动播报（默认关闭）。
 *
 * 路径区分：
 *   - 输入框打字（origin='typed'）→ 文字回复，默认不朗读（想听在「朗读」面板勾选）
 *   - 全双工语音（origin='duplex'）→ 由 06e 自己边生成边播报，本文件一律让位
 * 设置：localStorage 'oa_tts_auto_speak' = '1' | '0'（缺省关闭），入口在「朗读」面板的复选框。
 * 触发：window 'ca:run-finished'（04-ws-connect.js / 06-chat.js 派发）→ 取最后一条助手气泡 → 复用
 *       toggleBubbleTts()（沿用现有 /api/tts 缓存、浏览器 speechSynthesis 兜底、气泡播放态）。
 * 打断：'ca:run-started'（新一轮开始）时取消待播并停掉当前朗读。
 */

var AUTO_SPEAK_STORAGE_KEY = 'oa_tts_auto_speak';
var AUTO_SPEAK_DELAY_MS = 250;
var _autoSpeakTimer = null;
var _autoSpeakGen = 0;

function isAutoSpeakEnabled() {
  try {
    var v = localStorage.getItem(AUTO_SPEAK_STORAGE_KEY);
    return v === '1';   // 缺省关闭（打字→文字，语音→全双工）
  } catch (_) {
    return false;
  }
}

function setAutoSpeakEnabled(on) {
  try { localStorage.setItem(AUTO_SPEAK_STORAGE_KEY, on ? '1' : '0'); } catch (_) {}
}

function autoSpeakDuplexActive() {
  try {
    var d = window.__voiceDuplex;
    if (!d || typeof d.getState !== 'function') return false;
    return d.getState() !== 'off';
  } catch (_) {
    return false;
  }
}

/* 最后一条带朗读按钮的助手气泡（appendBubbleTtsBar 写在 col 上的引用） */
function lastAgentTtsCol() {
  var cols;
  try {
    cols = document.querySelectorAll('#log .msg-col');
  } catch (_) {
    return null;
  }
  for (var i = cols.length - 1; i >= 0; i--) {
    var c = cols[i];
    if (c && c._ttsRawText && c._ttsBtn) return c;
  }
  return null;
}

function autoSpeakLastReply() {
  if (!isAutoSpeakEnabled()) return false;
  if (autoSpeakDuplexActive()) return false;   // 全双工接管朗读
  if (typeof toggleBubbleTts !== 'function') return false;
  var col = lastAgentTtsCol();
  if (!col) return false;
  var text = String(col._ttsRawText || '');
  if (typeof duplexTruncateForTts === 'function') {
    text = duplexTruncateForTts(text, 1800);
  }
  var plain = (typeof plainTextForTts === 'function') ? plainTextForTts(text) : text;
  if (!plain || plain.length < 2) return false;
  toggleBubbleTts(text, col._ttsBtn);
  return true;
}

function cancelAutoSpeakTimer() {
  if (_autoSpeakTimer) {
    clearTimeout(_autoSpeakTimer);
    _autoSpeakTimer = null;
  }
}

function scheduleAutoSpeak(detail) {
  cancelAutoSpeakTimer();
  if (detail && detail.origin === 'duplex') return;   // 全双工自己播报
  if (!isAutoSpeakEnabled()) return;
  if (detail && detail.cancelled) return;
  var gen = _autoSpeakGen;
  _autoSpeakTimer = setTimeout(function () {
    _autoSpeakTimer = null;
    if (gen !== _autoSpeakGen) return;   // 期间开了新一轮 → 丢弃
    autoSpeakLastReply();
  }, AUTO_SPEAK_DELAY_MS);
}

(function initAutoSpeak() {
  window.addEventListener('ca:run-finished', function (ev) {
    scheduleAutoSpeak((ev && ev.detail) || {});
  });
  window.addEventListener('ca:run-started', function () {
    _autoSpeakGen++;
    cancelAutoSpeakTimer();
    if (autoSpeakDuplexActive()) return;   // duplex 自己管理朗读
    if (typeof stopBubbleTtsPlayback === 'function') stopBubbleTtsPlayback();
  });

  var chk = document.getElementById('ttsAutoSpeakChk');
  if (chk) {
    chk.checked = isAutoSpeakEnabled();
    chk.addEventListener('change', function () {
      setAutoSpeakEnabled(chk.checked);
      if (!chk.checked) {
        cancelAutoSpeakTimer();
        if (typeof stopBubbleTtsPlayback === 'function') stopBubbleTtsPlayback();
      }
    });
  }
})();

window.__autoSpeak = {
  isEnabled: isAutoSpeakEnabled,
  setEnabled: setAutoSpeakEnabled,
  speakNow: autoSpeakLastReply,
};
