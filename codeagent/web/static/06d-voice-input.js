/* Hold-to-talk voice input.
   Two entry points: hold the dock mic button, or long-press the textarea (≥ VOICE_HOLD_MS).
   Touch: long-press only works while the textarea is NOT focused (keyboard down);
   once the user taps into the field the keyboard is up and long-press is normal text selection.
   Captures 16k/16bit mono PCM via WebAudio → POST /api/audio/transcribe
   (火山一句话识别) → release to send directly.
   Slide up (touch) or Esc to cancel. */

var VOICE_HOLD_MS = 420;
var VOICE_MOVE_CANCEL_PX = 12;
var VOICE_SLIDE_CANCEL_PX = 64;
var VOICE_MIN_RECORD_MS = 500;
var VOICE_MAX_RECORD_MS = 60000;
var VOICE_TARGET_RATE = 16000;
var VOICE_PROCESSOR_SIZE = 4096;
var VOICE_BAR_COUNT = 12;
var VOICE_BAR_GAINS = [0.45, 0.7, 1, 0.85, 0.6, 1, 0.75, 0.95, 0.55, 0.9, 0.65, 0.4];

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

function voiceFormatDuration(ms) {
  var total = Math.floor(Math.max(0, ms || 0) / 1000);
  var m = Math.floor(total / 60);
  var s = total % 60;
  return m + ':' + (s < 10 ? '0' : '') + s;
}

function voiceLevelFromRms(rms) {
  var v = (rms || 0) * 6;
  if (!(v > 0)) return 0;
  return v > 1 ? 1 : v;
}

function voiceShouldCancel(dy, threshold) {
  return threshold > 0 && dy <= -threshold;
}

function voiceHoldAllowed(isTouch, wasFocused) {
  // 触屏且输入框已聚焦（键盘已弹出）时不触发长按录音——此时长按应交给系统做文本选择
  return !(isTouch && wasFocused);
}

function voiceHintText(isTouch) {
  return isTouch ? '松开发送 · 上滑取消' : '松开发送 · Esc 取消';
}

function voicePlaceholder(isTouch) {
  return isTouch ? '输入消息，或按住麦克风说话' : '输入消息，Enter 发送 · Shift+Enter 换行';
}

(function initVoiceInput() {
  var msg = document.getElementById('msg');
  if (!msg || typeof navigator === 'undefined') return;
  var AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!AudioCtx) return;

  var micBtn = document.getElementById('voiceBtn');
  var composeEl = msg.closest ? msg.closest('.compose') : null;
  var panel = null;
  var holdTimer = null;
  var maxTimer = null;
  var tickTimer = null;
  var rafId = 0;
  var pressStart = null;
  var pressPointerId = null;
  var pressMeta = null;
  var pressFromMic = false;
  var held = false;
  var longPressFired = false;
  var lastGestureAt = 0;
  var recording = false;
  var busy = false;
  var cancelArmed = false;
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
  var levelTarget = 0;
  var levelShown = 0;

  var coarsePointer = typeof window.matchMedia === 'function'
    && window.matchMedia('(pointer: coarse)').matches;
  var voiceSupported = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia)
    && window.isSecureContext !== false;

  if (coarsePointer) msg.setAttribute('placeholder', voicePlaceholder(true));
  if (micBtn && voiceSupported) {
    micBtn.hidden = false;
  } else if (micBtn && micBtn.parentNode) {
    micBtn.parentNode.removeChild(micBtn);
    micBtn = null;
  }

  function ensurePanel() {
    if (panel) return panel;
    panel = document.createElement('div');
    panel.className = 'voice-panel';
    panel.hidden = true;
    panel.setAttribute('role', 'status');
    panel.setAttribute('aria-live', 'polite');
    var wave = document.createElement('div');
    wave.className = 'voice-panel__wave';
    wave.setAttribute('aria-hidden', 'true');
    for (var i = 0; i < VOICE_BAR_COUNT; i++) {
      var bar = document.createElement('span');
      bar.className = 'voice-panel__bar';
      bar.style.setProperty('--voice-bar-k', String(VOICE_BAR_GAINS[i % VOICE_BAR_GAINS.length]));
      wave.appendChild(bar);
    }
    var progress = document.createElement('div');
    progress.className = 'voice-panel__progress';
    progress.setAttribute('aria-hidden', 'true');
    var time = document.createElement('div');
    time.className = 'voice-panel__time';
    time.textContent = '0:00';
    var hint = document.createElement('div');
    hint.className = 'voice-panel__hint';
    panel.appendChild(wave);
    panel.appendChild(progress);
    panel.appendChild(time);
    panel.appendChild(hint);
    (composeEl || document.body).appendChild(panel);
    return panel;
  }

  function setMicState(state) {
    if (!micBtn) return;
    if (state) micBtn.setAttribute('data-voice-state', state);
    else micBtn.removeAttribute('data-voice-state');
  }

  function setPanel(mode, text) {
    if (mode === 'hidden') {
      if (panel) panel.hidden = true;
      return;
    }
    ensurePanel();
    panel.hidden = false;
    panel.classList.toggle('voice-panel--transcribing', mode === 'transcribing');
    panel.classList.toggle('voice-panel--cancel', mode === 'cancel');
    var hint = panel.querySelector('.voice-panel__hint');
    if (hint) hint.textContent = text || '';
  }

  function buzz(ms) {
    try { if (navigator.vibrate) navigator.vibrate(ms); } catch (_) {}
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

  function stopMeters() {
    if (tickTimer) { clearInterval(tickTimer); tickTimer = null; }
    if (rafId && window.cancelAnimationFrame) {
      try { window.cancelAnimationFrame(rafId); } catch (_) {}
    }
    rafId = 0;
    levelTarget = 0;
    levelShown = 0;
  }

  function startMeters() {
    stopMeters();
    tickTimer = setInterval(function() {
      if (!panel) return;
      var t = panel.querySelector('.voice-panel__time');
      if (t) t.textContent = voiceFormatDuration(Date.now() - recordStartedAt);
    }, 200);
    var raf = window.requestAnimationFrame;
    if (typeof raf !== 'function') return;
    var loop = function() {
      if (!recording) return;
      levelShown = levelShown * 0.62 + levelTarget * 0.38;
      if (panel) panel.style.setProperty('--voice-level', levelShown.toFixed(3));
      rafId = raf(loop);
    };
    rafId = raf(loop);
  }

  function clearHold() {
    if (holdTimer) { clearTimeout(holdTimer); holdTimer = null; }
    pressStart = null;
    pressPointerId = null;
    pressMeta = null;
    pressFromMic = false;
    held = false;
  }

  function setCancelArm(on) {
    if (cancelArmed === on) return;
    cancelArmed = on;
    setMicState(on ? 'cancel' : 'recording');
    setPanel(on ? 'cancel' : 'recording', on ? '松开取消' : voiceHintText(
      !!(pressMeta && pressMeta.isTouch) || coarsePointer
    ));
  }

  function stopRecording() {
    if (!recording) return;
    recording = false;
    cancelArmed = false;
    if (maxTimer) { clearTimeout(maxTimer); maxTimer = null; }
    msg.classList.remove('is-voice-recording');
    stopMeters();
    teardownAudio();
    var durationMs = Date.now() - recordStartedAt;
    var discarded = discardRecording;
    discardRecording = false;
    buzz(8);
    if (discarded || durationMs < VOICE_MIN_RECORD_MS || !pcmLength) {
      pcmChunks = [];
      pcmLength = 0;
      if (!busy) {
        setPanel('hidden');
        setMicState('');
      }
      if (discarded) systemMsg('info', '已取消语音输入');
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
      setPanel('hidden');
      setMicState('');
      return;
    }
    var audioBase64;
    try {
      audioBase64 = voiceInt16ToBase64(samples);
    } catch (e) {
      systemMsg('err', '语音处理失败：' + ((e && e.message) || e));
      setPanel('hidden');
      setMicState('');
      return;
    }
    transcribePcm(audioBase64);
  }

  function voiceSendMessage() {
    if (typeof submitChatMessage === 'function') {
      try { submitChatMessage(); return true; } catch (_) {}
    }
    var btn = document.getElementById('send');
    if (btn && typeof btn.click === 'function') {
      try { btn.click(); return true; } catch (_) {}
    }
    return false;
  }

  async function transcribePcm(audioBase64) {
    busy = true;
    setPanel('transcribing', '识别中…');
    setMicState('transcribing');
    var recP = null;
    try {
      if (window.__voiceRecord && typeof window.__voiceRecord.save === 'function') {
        recP = window.__voiceRecord.save(audioBase64, VOICE_TARGET_RATE);
      }
    } catch (_) { recP = null; }
    try {
      var resp = await fetch('/api/audio/transcribe', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({
          audio_base64: audioBase64,
          sample_rate: VOICE_TARGET_RATE,
          language: 'zh-CN',
          audio_llm_id: (typeof getSelectedAudioModel === 'function'
            ? getSelectedAudioModel() : '') || undefined
        })
      });
      var data = await resp.json().catch(function() { return {}; });
      if (!resp.ok) throw new Error(data.detail || resp.statusText || '转写失败');
      var text = String(data.text || '').trim();
      if (!text) {
        systemMsg('info', '没识别到语音内容');
        return;
      }
      try {
        if (recP && typeof recP.then === 'function' && window.__voiceRecord) {
          recP.then(function (id) { if (id) window.__voiceRecord.attachText(id, text); });
        }
      } catch (_) {}
      if (document.activeElement !== msg) {
        // 未聚焦时 caret 可能停在旧位置，先移到末尾再插入
        try { msg.selectionStart = msg.selectionEnd = (msg.value || '').length; } catch (_) {}
      }
      voiceInsertTranscript(msg, text);
      voiceSendMessage();
    } catch (err) {
      systemMsg('err', '语音识别失败：' + ((err && err.message) || err));
    } finally {
      busy = false;
      setPanel('hidden');
      setMicState('');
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
      setMicState('');
      var name = err && err.name;
      var why = name === 'NotAllowedError' ? '未授权麦克风权限'
        : (name === 'NotFoundError' ? '未检测到麦克风设备' : ((err && err.message) || '打开失败'));
      systemMsg('err', '麦克风不可用：' + why);
      return;
    }
    if (!held) {
      releaseStream();
      longPressFired = false;
      setMicState('');
      systemMsg('info', '麦克风已授权，请再次按住麦克风说话');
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
        var sum = 0;
        for (var k = 0; k < copy.length; k += 4) sum += copy[k] * copy[k];
        var rms = Math.sqrt(sum / Math.max(1, Math.ceil(copy.length / 4)));
        levelTarget = voiceLevelFromRms(rms);
      };
      source.connect(processor);
      processor.connect(muteGain);
      muteGain.connect(audioCtx.destination);
    } catch (e) {
      teardownAudio();
      setMicState('');
      systemMsg('err', '无法开始录音：' + ((e && e.message) || e));
      return;
    }
    recording = true;
    discardRecording = false;
    cancelArmed = false;
    recordStartedAt = Date.now();
    msg.classList.add('is-voice-recording');
    setMicState('recording');
    setPanel('recording', voiceHintText(!!(pressMeta && pressMeta.isTouch) || coarsePointer));
    startMeters();
    buzz(12);
    maxTimer = setTimeout(stopRecording, VOICE_MAX_RECORD_MS);
  }

  function beginPress(e, fromMic) {
    if (busy || recording) return;
    if (e.button !== undefined && e.button !== 0) return;
    if (e.isPrimary === false) return;
    var isTouch = e.pointerType === 'touch' || e.pointerType === 'pen';
    var wasFocused = !fromMic && document.activeElement === msg;
    if (fromMic) {
      if (e.cancelable) e.preventDefault();
      setMicState('pressing');
    } else if (isTouch && !wasFocused && e.cancelable) {
      // 手机端未聚焦时：不长按就不该弹键盘 → 阻止 pointerdown 默认聚焦，短按松手再手动 focus()
      e.preventDefault();
    }
    held = true;
    pressFromMic = !!fromMic;
    pressStart = { x: e.clientX, y: e.clientY };
    pressPointerId = e.pointerId;
    pressMeta = { isTouch: isTouch, wasFocused: wasFocused };
    if (!voiceHoldAllowed(isTouch, wasFocused)) return;
    holdTimer = setTimeout(function() {
      holdTimer = null;
      longPressFired = true;
      lastGestureAt = Date.now();
      startRecording();
    }, VOICE_HOLD_MS);
  }

  msg.addEventListener('pointerdown', function(e) { beginPress(e, false); });
  if (micBtn) {
    micBtn.addEventListener('pointerdown', function(e) { beginPress(e, true); });
  }

  window.addEventListener('pointermove', function(e) {
    if (!pressStart) return;
    if (pressPointerId !== null && e.pointerId !== undefined && e.pointerId !== pressPointerId) return;
    var dx = e.clientX - pressStart.x;
    var dy = e.clientY - pressStart.y;
    if (recording) {
      var touchLike = !!(pressMeta && pressMeta.isTouch);
      setCancelArm(touchLike && voiceShouldCancel(dy, VOICE_SLIDE_CANCEL_PX));
      return;
    }
    if (!holdTimer) return;
    if (Math.sqrt(dx * dx + dy * dy) > VOICE_MOVE_CANCEL_PX) {
      clearHold();
      setMicState('');
    }
  });

  function endPress(e) {
    if (pressPointerId !== null && e && e.pointerId !== undefined && e.pointerId !== pressPointerId) return;
    var wasLong = longPressFired;
    var meta = pressMeta;
    var fromMic = pressFromMic;
    var armed = cancelArmed;
    held = false;
    if (holdTimer) { clearTimeout(holdTimer); holdTimer = null; }
    pressStart = null;
    pressPointerId = null;
    pressMeta = null;
    pressFromMic = false;
    if (recording) {
      if (armed) discardRecording = true;
      cancelArmed = false;
      stopRecording();
    } else if (fromMic) {
      setMicState('');
    }
    if (wasLong) {
      lastGestureAt = Date.now();
      longPressFired = false;
    } else if (fromMic) {
      systemMsg('info', '按住麦克风说话，松开结束');
    } else if (meta && meta.isTouch && !meta.wasFocused) {
      // 短按：还原「点击输入框唤起键盘」的普通行为
      try { msg.focus(); } catch (_) {}
    }
  }

  window.addEventListener('pointerup', endPress);
  window.addEventListener('pointercancel', endPress);

  // 长按期间抑制系统右键/长按菜单，并在松手后吞掉紧跟着的 click（避免重新聚焦弹出键盘）
  document.addEventListener('contextmenu', function(e) {
    if (recording || busy || longPressFired || (micBtn && e.target === micBtn)) e.preventDefault();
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
