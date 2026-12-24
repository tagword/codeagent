/* 06h-voice-lock.js — 声纹锁：全双工语音只响应主人声音。
 *
 * 后端 /api/audio/voiceprint*（引擎由服务端选：火山声纹 或 本地 CAM++，见 voiceprint_service）
 * - 录制 6 秒声纹 → POST /api/audio/voiceprint/enroll（存 ~/.codeagent/voiceprint/owner.json）
 * - 全双工每句语音走 POST /api/audio/voiceprint/transcribe（一步拿到文本+声纹判定），不匹配就忽略
 *   （旧路径 verifyPcm → /verify 保留给兼容调用）
 * - 开关存 localStorage `oa_voiceprint_enabled`；未注册时开关禁用
 * 测试钩子：window.__voiceLock = {isEnabled, setEnabled, verifyPcm, transcribe, refresh, status, __setStatus, __startEnroll}
 */
(function initVoiceLock() {
  var LS_KEY = 'oa_voiceprint_enabled';
  var ENROLL_SECONDS = 6;  // 火山声纹要求 ≥5s，留 1s 余量（采样重采样取整）
  var st = {
    enabled: false,
    available: false,
    enrolled: false,
    provider: null,
    threshold: 0.5,
    updatedAt: null,
    durationMs: null
  };
  var recording = false;
  // 自动注册：全双工每说出的一句有效语音喂进来，攒够 ENROLL_SECONDS 自动注册（免按按钮）
  var autoBuf = [];
  var autoSamples = 0;
  var autoAt = 0;
  var autoBusy = false;

  function $(id) { return document.getElementById(id); }
  var chk = $('voiceLockChk');
  var enrollBtn = $('voiceLockEnrollBtn');
  var clearBtn = $('voiceLockClearBtn');
  var hint = $('voiceLockHint');

  function setHint(text) {
    if (hint) hint.textContent = text;
  }

  function fmtAt(s) {
    if (!s) return '';
    return String(s).slice(5, 16);   // MM-DD HH:MM
  }

  function render() {
    if (chk) {
      chk.disabled = !st.available || !st.enrolled || recording;
      chk.checked = !!(st.enrolled && st.enabled);
    }
    if (clearBtn) clearBtn.hidden = !st.enrolled || recording;
    if (enrollBtn) {
      enrollBtn.disabled = recording || !st.available;
      enrollBtn.textContent = st.enrolled ? '重新录制我的声纹（6 秒）' : '录制我的声纹（6 秒）';
    }
    if (recording) return;
    if (!st.available) {
      setHint('声纹不可用：未配置火山凭据，且本地 CAM++ 模型/onnxruntime 不可用');
    } else if (!st.enrolled) {
      setHint('尚未注册声纹：直接说话满 6 秒会自动注册，也可点按钮录 6 秒');
    } else {
      setHint('声纹已注册' + (st.updatedAt ? '（' + fmtAt(st.updatedAt) + '）' : '')
        + (st.provider ? ' · ' + providerLabel(st.provider) : '')
        + (st.enabled ? ' · 已开启，全双工只响应你的声音' : ' · 未开启'));
    }
  }

  function providerLabel(p) {
    return p === 'volc' ? '火山声纹' : (p === 'campplus' ? '本地 CAM++' : '');
  }

  function isEnabled() {
    return !!(st.enabled && st.enrolled && st.available);
  }

  function setEnabled(on) {
    st.enabled = !!on && st.enrolled;
    try { localStorage.setItem(LS_KEY, st.enabled ? '1' : '0'); } catch (_) {}
    render();
  }

  function applyStatus(j) {
    if (!j || typeof j !== 'object') return;
    st.available = !!j.available;
    st.enrolled = !!j.enrolled;
    st.provider = j.provider || st.provider;
    st.threshold = typeof j.threshold === 'number' ? j.threshold : st.threshold;
    st.updatedAt = j.updated_at || null;
    st.durationMs = j.duration_ms || null;
    if (!st.enrolled) st.enabled = false;
    render();
  }

  async function refresh() {
    try {
      var ls = '0';
      try { ls = localStorage.getItem(LS_KEY) || '0'; } catch (_) {}
      st.enabled = ls === '1';
      if (typeof fetch !== 'function') { render(); return st; }
      var resp = await fetch('/api/audio/voiceprint', { credentials: 'same-origin' });
      if (resp.ok) applyStatus(await resp.json());
      else render();
    } catch (_) {
      render();
    }
    return st;
  }

  /** 校验一句语音是否主人。返回 {ok:boolean, score, reason} */
  async function verifyPcm(audioBase64, verifyBase64) {
    if (!audioBase64) return { ok: false, reason: 'empty' };
    try {
      var payload = { audio_base64: audioBase64, sample_rate: 16000 };
      if (verifyBase64) payload.verify_audio_base64 = verifyBase64;
      var resp = await fetch('/api/audio/voiceprint/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify(payload)
      });
      var data = await resp.json().catch(function () { return {}; });
      if (!resp.ok) return { ok: false, reason: 'error', detail: data.detail || '' };
      if (data.match === true) return { ok: true, score: data.score, reason: '' };
      if (data.match === null) return { ok: false, reason: 'not_enrolled' };
      var reason = data.reason || 'mismatch';
      return { ok: false, score: data.score, reason: reason };
    } catch (_) {
      return { ok: false, reason: 'error' };
    }
  }

  /** 一步拿到「文本 + 声纹判定」。返回 {ok:boolean, text, score, reason}（fail-closed） */
  async function transcribe(audioBase64, language, verifyBase64) {
    if (!audioBase64) return { ok: false, text: '', reason: 'empty' };
    try {
      var payload = {
        audio_base64: audioBase64,
        sample_rate: 16000,
        language: language || 'zh-CN'
      };
      if (verifyBase64) payload.verify_audio_base64 = verifyBase64;
      var resp = await fetch('/api/audio/voiceprint/transcribe', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify(payload)
      });
      var data = await resp.json().catch(function () { return {}; });
      if (!resp.ok) return { ok: false, text: '', reason: 'error', detail: data.detail || '' };
      if (data.match === true) {
        return { ok: true, text: String(data.text || ''), score: data.score, reason: '' };
      }
      if (data.match === null) return { ok: false, text: '', reason: 'not_enrolled' };
      return { ok: false, text: '', score: data.score, threshold: data.threshold,
        reason: data.reason || 'mismatch' };
    } catch (_) {
      return { ok: false, text: '', reason: 'error' };
    }
  }

  function b64ToI16(b64) {
    var bin;
    try { bin = atob(String(b64 || '')); } catch (_) { return new Int16Array(0); }
    var n = bin.length >> 1;
    var out = new Int16Array(n);
    for (var i = 0; i < n; i++) {
      var v = bin.charCodeAt(i * 2) | (bin.charCodeAt(i * 2 + 1) << 8);
      out[i] = (v & 0x8000) ? v - 0x10000 : v;
    }
    return out;
  }

  function i16ToB64(i16) {
    var n = i16.length;
    var s = '';
    for (var i = 0; i < n; i++) {
      var v = i16[i] & 0xffff;
      s += String.fromCharCode(v & 0xff, v >> 8);
    }
    return btoa(s);
  }

  function resetAuto() {
    autoBuf = [];
    autoSamples = 0;
    autoAt = 0;
  }

  async function finishAutoEnroll() {
    if (autoBusy) return;
    autoBusy = true;
    var total = Math.min(autoSamples, ENROLL_SECONDS * 16000);
    var merged = new Int16Array(total);
    var off = 0;
    for (var i = 0; i < autoBuf.length && off < total; i++) {
      var take = Math.min(autoBuf[i].length, total - off);
      merged.set(autoBuf[i].subarray(0, take), off);
      off += take;
    }
    var sec = total / 16000;
    resetAuto();
    setHint('正在用你刚才的话注册声纹…');
    try {
      var resp = await fetch('/api/audio/voiceprint/enroll', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ audio_base64: i16ToB64(merged), sample_rate: 16000 })
      });
      var data = await resp.json().catch(function () { return {}; });
      autoBusy = false;
      if (!resp.ok) {
        setHint('自动注册声纹失败：' + (data.detail || resp.statusText || resp.status));
        render();
        return;
      }
      st.enabled = true;
      try { localStorage.setItem(LS_KEY, '1'); } catch (_) {}
      applyStatus(data);
      setHint('已用你的声音自动注册声纹并开启（' + sec.toFixed(1) + 's）');
    } catch (_) {
      autoBusy = false;
      render();
      setHint('自动注册声纹失败：网络错误');
    }
  }

  /** 全双工喂进一句已识别的用户语音（16k int16 base64）；未注册时攒够 6 秒自动注册 */
  function feedUtterance(audioBase64) {
    if (!audioBase64 || st.enrolled || !st.available || recording || autoBusy) return;
    var i16 = b64ToI16(audioBase64);
    var dur = i16.length / 16000;
    if (dur < 0.4) return;
    if (autoAt && Date.now() - autoAt > 600000) resetAuto();
    if (autoSamples >= ENROLL_SECONDS * 16000) return;
    autoAt = Date.now();
    autoBuf.push(i16);
    autoSamples += i16.length;
    var got = autoSamples / 16000;
    setHint('正用你的说话自动注册声纹：已收集 ' + Math.min(got, ENROLL_SECONDS).toFixed(1) + 's / ' + ENROLL_SECONDS + 's');
    if (got >= ENROLL_SECONDS) finishAutoEnroll();
  }

  function mergeChunks(chunks, total) {
    var out = new Float32Array(total);
    var off = 0;
    for (var i = 0; i < chunks.length; i++) {
      out.set(chunks[i], off);
      off += chunks[i].length;
    }
    return out;
  }

  async function startEnroll() {
    if (recording) return;
    var AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setHint('当前浏览器不支持录音');
      return;
    }
    recording = true;
    resetAuto();
    render();
    setHint('准备录音…');
    var stream = null;
    var ctx = null;
    var proc = null;
    var src = null;
    var done = false;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 }
      });
      ctx = new AudioCtx();
      src = ctx.createMediaStreamSource(stream);
      proc = ctx.createScriptProcessor(4096, 1, 1);
      var rate = ctx.sampleRate || 48000;
      var chunks = [];
      var total = 0;
      var target = Math.round(ENROLL_SECONDS * rate);

      var finish = async function () {
        if (done) return;
        done = true;
        recording = false;
        try { proc.onaudioprocess = null; } catch (_) {}
        try { src.disconnect(); proc.disconnect(); } catch (_) {}
        try { stream.getTracks().forEach(function (t) { t.stop(); }); } catch (_) {}
        try { if (ctx && ctx.close) ctx.close(); } catch (_) {}
        var merged = mergeChunks(chunks, total);
        if (!merged.length) {
          render();
          setHint('没录到声音，请重试');
          return;
        }
        var b64 = '';
        try {
          var i16 = voiceResampleToInt16(merged, rate, 16000);
          b64 = voiceInt16ToBase64(i16);
        } catch (_) { b64 = ''; }
        if (!b64) {
          render();
          setHint('录音编码失败，请重试');
          return;
        }
        recording = true;
        render();
        setHint('正在计算声纹…');
        try {
          var resp = await fetch('/api/audio/voiceprint/enroll', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({ audio_base64: b64, sample_rate: 16000 })
          });
          var data = await resp.json().catch(function () { return {}; });
          if (!resp.ok) {
            recording = false;
            render();
            setHint('声纹注册失败：' + (data.detail || resp.statusText || resp.status));
            return;
          }
          recording = false;
          st.enabled = true;
          try { localStorage.setItem(LS_KEY, '1'); } catch (_) {}
          applyStatus(data);
          setHint('声纹已注册并开启' + (st.updatedAt ? '（' + fmtAt(st.updatedAt) + '）' : ''));
        } catch (_) {
          recording = false;
          render();
          setHint('声纹注册失败：网络错误');
        }
      };

      proc.onaudioprocess = function (ev) {
        if (done) return;
        var buf = ev.inputBuffer.getChannelData(0);
        chunks.push(new Float32Array(buf));
        total += buf.length;
        var sec = Math.min(ENROLL_SECONDS, total / rate);
        setHint('正在录音 ' + sec.toFixed(1) + 's / ' + ENROLL_SECONDS + 's：请自然说话（可读一段文字）');
        if (total >= target) finish();
      };
      src.connect(proc);
      proc.connect(ctx.destination);
      if (ctx.resume) { try { ctx.resume(); } catch (_) {} }
    } catch (e) {
      recording = false;
      try { if (proc) proc.onaudioprocess = null; } catch (_) {}
      try { if (stream) stream.getTracks().forEach(function (t) { t.stop(); }); } catch (_) {}
      try { if (ctx && ctx.close) ctx.close(); } catch (_) {}
      render();
      setHint('无法录音：' + (e && e.message ? e.message : '麦克风不可用'));
    }
  }

  async function clearProfile() {
    if (recording) return;
    resetAuto();
    try {
      var resp = await fetch('/api/audio/voiceprint', {
        method: 'DELETE',
        credentials: 'same-origin'
      });
      var data = await resp.json().catch(function () { return {}; });
      if (resp.ok) {
        st.enabled = false;
        try { localStorage.setItem(LS_KEY, '0'); } catch (_) {}
        applyStatus(data);
        setHint('已清除声纹');
      } else {
        setHint('清除失败：' + (data.detail || resp.status));
      }
    } catch (_) {
      setHint('清除失败：网络错误');
    }
  }

  if (chk) chk.addEventListener('change', function () { setEnabled(chk.checked); });
  if (enrollBtn) enrollBtn.addEventListener('click', function () { startEnroll(); });
  if (clearBtn) clearBtn.addEventListener('click', function () { clearProfile(); });

  window.__voiceLock = {
    isEnabled: isEnabled,
    setEnabled: setEnabled,
    verifyPcm: verifyPcm,
    feedUtterance: feedUtterance,
    transcribe: transcribe,
    refresh: refresh,
    status: function () { return st; },
    __startEnroll: startEnroll,
    __clearProfile: clearProfile,
    __setStatus: function (j) { applyStatus(j); }
  };

  refresh();
})();
