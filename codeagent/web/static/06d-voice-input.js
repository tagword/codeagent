/* Long-press voice input on the chat textarea.
   Hold #msg ≥ VOICE_HOLD_MS → capture 16k/16bit mono PCM via WebAudio →
   POST /api/audio/transcribe (火山一句话识别) → insert transcript into the textarea.
   Release to finish. */

var VOICE_HOLD_MS = 420;
var VOICE_MOVE_CANCEL_PX = 12;
var VOICE_MIN_RECORD_MS = 500;
var VOICE_MAX_RECORD_MS = 60000;
var VOICE_TARGET_RATE = 16000;
var VOICE_PROCESSOR_SIZE = 4096;

function voiceResampleToInt16(input, fromRate, toRate) {
  var to = toRate || VOICE_TARGET_RATE;
  var len = input.length;
  if (!len) return new Int16Array(0);
  var outLen = fromRate === to ? len : Math.max(1, Math.floor(len * to / fromRate));
  var out = new Int16Array(outLen);
  var ratio = fromRate / to;
  for (var i = 0; i < outLen; i++) {
    var pos = i * ratio;
    var i0 = Math.floor(pos);
    var i1 = i0 + 1 < len ? i0 + 1 : len - 1;
    var frac = pos - i0;
    var v = input[i0] * (1 - frac) + input[i1] * frac;
    if (v > 1) v = 1;
    if (v < -1) v = -1;
    out[i] = v < 0 ? Math.round(v * 0x8000) : Math.round(v * 0x7fff);
  }
  return out;
}

function voiceInt16ToBase64(samples) {
  var bytes = new Uint8Array(samples.length * 2);
  for (var i = 0; i < samples.length; i++) {
    var v = samples[i];
    bytes[i * 2] = v & 0xff;
    bytes[i * 2 + 1] = (v >> 8) & 0xff;
  }
  var bin = '';
  var CHUNK = 0x8000;
  for (var j = 0; j < bytes.length; j += CHUNK) {
    bin += String.fromCharCode.apply(null, bytes.subarray(j, j + CHUNK));
  }
  return btoa(bin);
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
  var AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!AudioCtx) return;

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
  var audioCtx = null;
  var source = null;
  var processor = null;
  var muteGain = null;
  var stream = null;
  var pcmChunks = [];
  var pcmLength = 0;
  var captureRate = VOICE_TARGET_RATE;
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

  function teardownAudio() {
    try { if (source) source.disconnect(); } catch (_) {}
    try { if (processor) processor.disconnect(); } catch (_) {}
    try { if (muteGain) muteGain.disconnect(); } catch (_) {}
    source = null;
    processor = null;
    muteGain = null;
    if (audioCtx) {
      try { audioCtx.close(); } catch (_) {}
      audioCtx = null;
    }
    releaseStream();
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
    teardownAudio();
    var durationMs = Date.now() - recordStartedAt;
    var discarded = discardRecording;
    discardRecording = false;
    if (discarded || durationMs < VOICE_MIN_RECORD_MS || !pcmLength) {
      pcmChunks = [];
      pcmLength = 0;
      if (!busy) setBar('hidden');
      return;
    }
    var merged = new Float32Array(pcmLength);
    var offset = 0;
    for (var i = 0; i < pcmChunks.length; i++) {
      merged.set(pcmChunks[i], offset);
      offset += pcmChunks[i].length;
    }
    var samples = voiceResampleToInt16(merged, captureRate, VOICE_TARGET_RATE);
    pcmChunks = [];
    pcmLength = 0;
    if (!samples.length) {
      setBar('hidden');
      return;
    }
    var audioBase64;
    try {
      audioBase64 = voiceInt16ToBase64(samples);
    } catch (e) {
      systemMsg('err', '语音处理失败：' + ((e && e.message) || e));
      setBar('hidden');
      return;
    }
    transcribePcm(audioBase64);
  }

  async function transcribePcm(audioBase64) {
    busy = true;
    setBar('transcribing', '识别中…');
    try {
      var resp = await fetch('/api/audio/transcribe', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({
          audio_base64: audioBase64,
          sample_rate: VOICE_TARGET_RATE,
          language: 'zh-CN'
        })
      });
      var data = await resp.json().catch(function() { return {}; });
      if (!resp.ok) throw new Error(data.detail || resp.statusText || '转写失败');
      var text = String(data.text || '').trim();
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

  async function startRecording() {
    if (busy || recording) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      longPressFired = false;
      systemMsg('err', '当前页面无法使用麦克风：需通过 HTTPS 或 localhost 访问');
      return;
    }
    try {
      msg.blur();
      if (window.getSelection) { try { window.getSelection().removeAllRanges(); } catch (_) {} }
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 }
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
    try {
      try {
        audioCtx = new AudioCtx({ sampleRate: VOICE_TARGET_RATE });
      } catch (_) {
        audioCtx = new AudioCtx();
      }
      if (audioCtx.state === 'suspended' && audioCtx.resume) {
        try { await audioCtx.resume(); } catch (_) {}
      }
      captureRate = audioCtx.sampleRate || VOICE_TARGET_RATE;
      source = audioCtx.createMediaStreamSource(stream);
      processor = audioCtx.createScriptProcessor(VOICE_PROCESSOR_SIZE, 1, 1);
      muteGain = audioCtx.createGain();
      muteGain.gain.value = 0;
      pcmChunks = [];
      pcmLength = 0;
      processor.onaudioprocess = function(ev) {
        var input = ev.inputBuffer.getChannelData(0);
        var copy = new Float32Array(input.length);
        copy.set(input);
        pcmChunks.push(copy);
        pcmLength += copy.length;
      };
      source.connect(processor);
      processor.connect(muteGain);
      muteGain.connect(audioCtx.destination);
    } catch (e) {
      teardownAudio();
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
      discardRecording = true;
      stopRecording();
    }
  });
})();
