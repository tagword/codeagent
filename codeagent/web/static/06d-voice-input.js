/* Long-press voice input on the chat textarea.
   Hold #msg ≥ VOICE_HOLD_MS → MediaRecorder → upload attachment → POST /api/audio/transcribe
   → insert transcript into the textarea. Release to finish. */

var VOICE_HOLD_MS = 420;
var VOICE_MOVE_CANCEL_PX = 12;
var VOICE_MIN_RECORD_MS = 500;
var VOICE_MAX_RECORD_MS = 60000;
var VOICE_MIME_CANDIDATES = [
  'audio/webm;codecs=opus',
  'audio/webm',
  'audio/mp4',
  'audio/ogg;codecs=opus'
];

function voicePickMime() {
  if (typeof MediaRecorder === 'undefined' || !MediaRecorder.isTypeSupported) return '';
  for (var i = 0; i < VOICE_MIME_CANDIDATES.length; i++) {
    if (MediaRecorder.isTypeSupported(VOICE_MIME_CANDIDATES[i])) return VOICE_MIME_CANDIDATES[i];
  }
  return '';
}

function voiceExtForMime(mime) {
  var m = String(mime || '').toLowerCase();
  if (m.indexOf('webm') >= 0) return 'webm';
  if (m.indexOf('mp4') >= 0 || m.indexOf('m4a') >= 0 || m.indexOf('aac') >= 0) return 'm4a';
  if (m.indexOf('ogg') >= 0) return 'ogg';
  if (m.indexOf('wav') >= 0) return 'wav';
  if (m.indexOf('mpeg') >= 0 || m.indexOf('mp3') >= 0) return 'mp3';
  return 'webm';
}

function voiceInsertTranscript(textarea, text) {
  var t = String(text || '').trim();
  if (!textarea || !t) return '';
  var val = textarea.value || '';
  var hasSel = typeof textarea.selectionStart === 'number';
  var start = hasSel ? textarea.selectionStart : val.length;
  var end = hasSel ? textarea.selectionEnd : val.length;
  var before = val.slice(0, start);
  var after = val.slice(end);
  var sep = before && !/\s$/.test(before) ? ' ' : '';
  var next = before + sep + t + after;
  textarea.value = next;
  var caret = (before + sep + t).length;
  try { textarea.selectionStart = textarea.selectionEnd = caret; } catch (_) {}
  textarea.dispatchEvent(new Event('input', { bubbles: true }));
  return next;
}

(function initVoiceInput() {
  var msg = document.getElementById('msg');
  if (!msg || typeof navigator === 'undefined') return;
  if (typeof MediaRecorder === 'undefined') return;

  var composeEl = msg.closest ? msg.closest('.compose') : null;
  var bar = null;
  var holdTimer = null;
  var maxTimer = null;
  var pressStart = null;
  var pressPointerId = null;
  var pressMeta = null;
  var held = false;
  var longPressFired = false;
  var lastGestureAt = 0;
  var recording = false;
  var busy = false;
  var recorder = null;
  var stream = null;
  var chunks = [];
  var recordStartedAt = 0;
  var discardRecording = false;

  function ensureBar() {
    if (bar) return bar;
    bar = document.createElement('div');
    bar.className = 'voice-input-bar';
    bar.hidden = true;
    var dot = document.createElement('span');
    dot.className = 'voice-input-bar__dot';
    var label = document.createElement('span');
    label.className = 'voice-input-bar__text';
    bar.appendChild(dot);
    bar.appendChild(label);
    (composeEl || document.body).appendChild(bar);
    return bar;
  }

  function setBar(mode, text) {
    if (mode === 'hidden') {
      if (bar) bar.hidden = true;
      return;
    }
    ensureBar();
    bar.hidden = false;
    bar.classList.toggle('voice-input-bar--recording', mode === 'recording');
    bar.classList.toggle('voice-input-bar--transcribing', mode === 'transcribing');
    var label = bar.querySelector('.voice-input-bar__text');
    if (label) label.textContent = text || '';
  }

  function releaseStream() {
    if (stream) {
      try { stream.getTracks().forEach(function(t) { t.stop(); }); } catch (_) {}
      stream = null;
    }
  }

  function clearHold() {
    if (holdTimer) { clearTimeout(holdTimer); holdTimer = null; }
    pressStart = null;
    pressPointerId = null;
    pressMeta = null;
    held = false;
  }

  function stopRecording() {
    if (!recording) return;
    recording = false;
    if (maxTimer) { clearTimeout(maxTimer); maxTimer = null; }
    msg.classList.remove('is-voice-recording');
    try {
      if (recorder && recorder.state !== 'inactive') recorder.stop();
    } catch (_) {}
  }

  function blobToBase64(blob) {
    return new Promise(function(resolve, reject) {
      var reader = new FileReader();
      reader.onload = function() {
        var s = String(reader.result || '');
        var i = s.indexOf(',');
        resolve(i >= 0 ? s.slice(i + 1) : s);
      };
      reader.onerror = function() { reject(new Error('读取录音失败')); };
      reader.readAsDataURL(blob);
    });
  }

  async function transcribeBlob(blob, mime) {
    busy = true;
    setBar('transcribing', '识别中…');
    try {
      var ext = voiceExtForMime(mime);
      var filename = 'voice-' + Date.now() + '.' + ext;
      var data_base64 = await blobToBase64(blob);
      var r1 = await fetch('/api/attachments/batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({
          agent_id: agentId,
          session_id: sessionId,
          files: [{ filename: filename, mime: mime, data_base64: data_base64 }]
        })
      });
      var j1 = await r1.json().catch(function() { return {}; });
      if (!r1.ok) throw new Error(j1.detail || r1.statusText || '上传失败');
      var aid = (j1.attachment_ids && j1.attachment_ids[0]) || '';
      if (!aid) throw new Error((j1.errors && j1.errors[0]) || '上传失败');

      var r2 = await fetch('/api/audio/transcribe', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({
          agent_id: agentId,
          session_id: sessionId,
          attachment_id: aid,
          audio_llm_id: (typeof getSelectedAudioModel === 'function' ? getSelectedAudioModel() : '')
        })
      });
      var j2 = await r2.json().catch(function() { return {}; });
      if (!r2.ok) throw new Error(j2.detail || r2.statusText || '转写失败');

      var text = String(j2.text || '').trim();
      if (!text) {
        systemMsg('info', '没识别到语音内容');
        return;
      }
      voiceInsertTranscript(msg, text);
    } catch (err) {
      systemMsg('err', '语音识别失败：' + ((err && err.message) || err));
    } finally {
      busy = false;
      setBar('hidden');
    }
  }

  function onRecorderStop() {
    var durationMs = Date.now() - recordStartedAt;
    var discarded = discardRecording;
    discardRecording = false;
    releaseStream();
    if (discarded || durationMs < VOICE_MIN_RECORD_MS || !chunks.length) {
      chunks = [];
      recorder = null;
      if (!busy) setBar('hidden');
      return;
    }
    var blobMime = (recorder && recorder.mimeType) || (chunks[0] && chunks[0].type) || 'audio/webm';
    var blob = new Blob(chunks, { type: blobMime });
    chunks = [];
    recorder = null;
    if (blob.size < 400) {
      setBar('hidden');
      return;
    }
    transcribeBlob(blob, blobMime);
  }

  async function startRecording() {
    if (busy || recording) return;
    if (typeof audioModelReadyForAttachments === 'function' && !audioModelReadyForAttachments()) {
      longPressFired = false;
      systemMsg('err', '请先选择音频转写模型（模型栈 → 音频）');
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      longPressFired = false;
      systemMsg('err', '当前页面无法使用麦克风：需通过 HTTPS 或 localhost 访问');
      return;
    }
    try {
      msg.blur();
      if (window.getSelection) { try { window.getSelection().removeAllRanges(); } catch (_) {} }
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true }
      });
    } catch (err) {
      longPressFired = false;
      var name = err && err.name;
      var why = name === 'NotAllowedError' ? '未授权麦克风权限'
        : (name === 'NotFoundError' ? '未检测到麦克风设备' : ((err && err.message) || '打开失败'));
      systemMsg('err', '麦克风不可用：' + why);
      return;
    }
    if (!held) {
      releaseStream();
      longPressFired = false;
      systemMsg('info', '麦克风已授权，请再次长按输入框说话');
      return;
    }
    var mime = voicePickMime();
    try {
      recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    } catch (_) {
      try { recorder = new MediaRecorder(stream); } catch (e) {
        releaseStream();
        systemMsg('err', '无法开始录音：' + ((e && e.message) || e));
        return;
      }
    }
    chunks = [];
    recorder.ondataavailable = function(ev) {
      if (ev.data && ev.data.size) chunks.push(ev.data);
    };
    recorder.onstop = onRecorderStop;
    recorder.onerror = function() {
      recording = false;
      msg.classList.remove('is-voice-recording');
      releaseStream();
      setBar('hidden');
      systemMsg('err', '录音出错');
    };
    try {
      recorder.start();
    } catch (e) {
      releaseStream();
      systemMsg('err', '无法开始录音：' + ((e && e.message) || e));
      return;
    }
    recording = true;
    discardRecording = false;
    recordStartedAt = Date.now();
    msg.classList.add('is-voice-recording');
    setBar('recording', '正在聆听… 松开结束');
    maxTimer = setTimeout(stopRecording, VOICE_MAX_RECORD_MS);
  }

  msg.addEventListener('pointerdown', function(e) {
    if (busy || recording) return;
    if (e.button !== undefined && e.button !== 0) return;
    if (e.isPrimary === false) return;
    var isTouch = e.pointerType === 'touch' || e.pointerType === 'pen';
    var wasFocused = document.activeElement === msg;
    // 手机端未聚焦时：不长按就不该弹键盘 → 阻止 pointerdown 默认聚焦，短按松手再手动 focus()
    if (isTouch && !wasFocused && e.cancelable) {
      e.preventDefault();
    }
    held = true;
    pressStart = { x: e.clientX, y: e.clientY };
    pressPointerId = e.pointerId;
    pressMeta = { isTouch: isTouch, wasFocused: wasFocused };
    holdTimer = setTimeout(function() {
      holdTimer = null;
      longPressFired = true;
      lastGestureAt = Date.now();
      startRecording();
    }, VOICE_HOLD_MS);
  });

  window.addEventListener('pointermove', function(e) {
    if (!pressStart || !holdTimer) return;
    if (pressPointerId !== null && e.pointerId !== undefined && e.pointerId !== pressPointerId) return;
    var dx = e.clientX - pressStart.x;
    var dy = e.clientY - pressStart.y;
    if (Math.sqrt(dx * dx + dy * dy) > VOICE_MOVE_CANCEL_PX) {
      clearHold();
    }
  });

  function endPress(e) {
    if (pressPointerId !== null && e && e.pointerId !== undefined && e.pointerId !== pressPointerId) return;
    var wasLong = longPressFired;
    var meta = pressMeta;
    held = false;
    if (holdTimer) { clearTimeout(holdTimer); holdTimer = null; }
    pressStart = null;
    pressPointerId = null;
    pressMeta = null;
    if (recording) stopRecording();
    if (wasLong) {
      lastGestureAt = Date.now();
      longPressFired = false;
    } else if (meta && meta.isTouch && !meta.wasFocused) {
      // 短按：还原「点击输入框唤起键盘」的普通行为
      try { msg.focus(); } catch (_) {}
    }
  }

  window.addEventListener('pointerup', endPress);
  window.addEventListener('pointercancel', endPress);

  // 长按期间抑制系统右键/长按菜单，并在松手后吞掉紧跟着的 click（避免重新聚焦弹出键盘）
  document.addEventListener('contextmenu', function(e) {
    if (recording || busy || longPressFired) e.preventDefault();
  }, true);

  document.addEventListener('click', function(e) {
    if (!lastGestureAt || Date.now() - lastGestureAt > 500) return;
    if (e.target === msg) {
      e.stopPropagation();
      e.preventDefault();
    }
  }, true);

  window.addEventListener('keydown', function(e) {
    if (e.key === 'Escape' && recording) {
      clearHold();
      recording = false;
      discardRecording = true;
      msg.classList.remove('is-voice-recording');
      try { if (recorder && recorder.state !== 'inactive') recorder.stop(); } catch (_) {}
      releaseStream();
      setBar('hidden');
    }
  });
})();
