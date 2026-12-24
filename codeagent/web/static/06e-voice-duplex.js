/* Full-duplex voice conversation (语音对话，免手 / 行驶场景)。
   Tap the dock "语音对话" button once → 之后全程免手：
     listen (VAD) → transcribe → auto-send → wait for agent turn → TTS 朗读 → 继续听…

   状态机（_state）：
     listening   持续采样 + 自适应噪声底，检测到人声开始
     capturing   正在录这一句，静音 endSilenceMs 后收尾（超长自动切句）
                 · 识别结果先挂 pendingText，再等 mergeWaitMs 续说窗口才发送
                   （用户没讲完、中途停顿/被识别延迟截断时，后一句会合并进同一句）
                 · thinking/transcribing 期间仍采集：续说的内容留到本轮回答播完后再发
     transcribing POST /api/audio/transcribe（火山一句话识别，复用长按语音输入同一接口）
     thinking     已自动发送，等 run_finished / POST /api/chat 返回
     thinking     思考期间开口说话（持续 thinkBargeMs）→ 打断当前轮，改说新的
     speaking     POST /api/tts → 播放；播放期间检测到「像人声」的声音（需 echoCancellation）可打断
                  （咳嗽/关门等瞬态噪声自相关低 → 不算人声，不打断）
   Tap 结束按钮 / 再点 dock 按钮 → 退出并释放麦克风。

   依赖（按文件名排序已先加载）：
     03g-bubble-tts.js  plainTextForTts / getTtsPlaybackSettings / stopBubbleTtsPlayback
     06d-voice-input.js voiceResampleToInt16 / voiceInt16ToBase64 / submitChatMessage
     04-ws-connect.js   run_finished → 派发 window CustomEvent 'ca:run-finished'
     06-chat.js         POST /api/chat 返回后派发 'ca:run-finished'
*/

var DUPLEX_DEFAULT_CFG = {
  minThresh: 0.015,        // 绝对起说阈值（RMS）
  noiseFactor: 3.0,        // 自适应阈值 = 噪声底 × noiseFactor
  endSilenceMs: 1600,      // 尾静音多久算一句结束（驾驶场景句中停顿长，别太短）
  mergeWaitMs: 900,        // 识别出文字后等多久再发送（期间再开口则合并进同一句）
  minSpeechMs: 350,        // 短于它视为噪声丢弃
  maxSegmentMs: 12000,     // 单句最长（超长自动送识别；火山一句话识别 >20s 会截断，切短点）
  prerollMs: 320,          // 起说前保留的前摇，避免吞掉第一个字
  bargeMs: 520,            // 打断窗口内至少这么多毫秒是「像人声且够大声」
  bargeWindowMs: 900,      // 打断判定滑窗：最近 900ms 里 ≥520ms 是人声才算（咳嗽 ~300ms 过不了）
  thinkBargeMs: 520,       // 思考中连续说话多久算打断当前轮（此时没在播报，无需回声消除）
  bargeMinRms: 0.07,
  bargeMaxRms: 0.12,      // 播放期打断阈值上限：环境很吵时也不至于要求「喊」（否则永远打不断）       // 打断所需的最低 RMS（绝对下限）
  bargeFloorFactor: 4,     // 打断阈值 = max(bargeMinRms, 播放期噪声底 × 4)
  voicedMin: 0.35,         // 自相关峰 ≥ 它才算「浊音」（咳嗽、关门、宽带噪声都远低于此）
  midFracMin: 0.16,        // 300–3400Hz 能量占比 ≥ 它（发动机轰鸣/电流声集中在低频，占比 ~0.13 以下）
  minVoicedMs: 220,        // 整句里至少这么长的「像人声」帧，否则判为噪声丢弃（不进识别）
  maxUnvoicedMs: 2500,     // 连续采集这么久还没有像样的语音帧 → 判为稳态噪声（发动机/空调）丢弃
  ttsMaxChars: 1800,       // 朗读截断长度（后端单次上限 ~2000）
  thinkTimeoutMs: 300000   // 等回答的最长时间，超时回到聆听
};

function duplexCfg() {
  var out = {};
  Object.keys(DUPLEX_DEFAULT_CFG).forEach(function (k) { out[k] = DUPLEX_DEFAULT_CFG[k]; });
  var ov = (typeof window !== 'undefined' && window.DUPLEX_CFG) || null;
  if (ov && typeof ov === 'object') {
    Object.keys(ov).forEach(function (k) { out[k] = ov[k]; });
  }
  return out;
}

/** 一帧 PCM 的均方根电平。 */
function duplexRms(samples) {
  var n = samples ? samples.length : 0;
  if (!n) return 0;
  var sum = 0;
  for (var i = 0; i < n; i++) { var v = samples[i]; sum += v * v; }
  return Math.sqrt(sum / n);
}

/**
 * 人声（浊音）程度 0..1：去均值后做 4kHz 降采样自相关，取 70–400Hz 音高范围内的最大归一化峰。
 * 元音/浊辅音 ≈ 0.5–0.95；咳嗽、关门、白噪声 ≈ 0–0.25；纯静音 = 0。
 * 用于把「响」和「是人声」分开——光靠电平，一声咳嗽就能触发打断。
 */
function duplexVoicingScore(frame, rate) {
  var n = frame ? frame.length : 0;
  if (n < 64) return 0;
  rate = rate || 16000;
  var step = Math.max(1, Math.round(rate / 4000));
  var m = Math.floor(n / step);
  if (m < 64) return 0;
  var x = new Float32Array(m);
  var i, j, lag, acc, s;
  var mean = 0;
  for (i = 0; i < m; i++) {
    s = 0;
    for (j = 0; j < step; j++) s += (frame[i * step + j] || 0);
    x[i] = s / step;
    mean += x[i];
  }
  mean /= m;
  var e0 = 0;
  for (i = 0; i < m; i++) { x[i] -= mean; e0 += x[i] * x[i]; }
  if (e0 <= 1e-9) return 0;
  var sr = rate / step;
  var minLag = Math.max(2, Math.floor(sr / 400));
  var maxLag = Math.min(Math.floor(sr / 70), Math.floor(m / 2));
  if (maxLag <= minLag) return 0;
  var best = 0;
  for (lag = minLag; lag <= maxLag; lag++) {
    acc = 0;
    for (i = 0; i + lag < m; i++) acc += x[i] * x[i + lag];
    var r = acc / e0;
    if (r > best) best = r;
  }
  return best > 1 ? 1 : (best < 0 ? 0 : best);
}

/**
 * 300–3400Hz（人声共振峰区）能量 / 60–7000Hz 总能量，0..1。
 * 发动机轰鸣、胎噪、电流声集中在 <300Hz（实测 ~0.07–0.13），人声 ~0.4。
 * Hann 窗 + 基 2 FFT，纯函数、不依赖 DOM。
 */
function duplexMidFrac(frame, rate) {
  var n = frame ? frame.length : 0;
  if (n < 256) return 0;
  rate = rate || 16000;
  var size = 1;
  while (size * 2 <= n) size *= 2;
  var re = new Float64Array(size);
  var im = new Float64Array(size);
  var i, j, k, bit, tmp;
  for (i = 0; i < size; i++) {
    re[i] = frame[i] * (0.5 - 0.5 * Math.cos(2 * Math.PI * i / (size - 1)));
  }
  for (i = 1, j = 0; i < size; i++) {
    bit = size >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) { tmp = re[i]; re[i] = re[j]; re[j] = tmp; }
  }
  for (var len = 2; len <= size; len <<= 1) {
    var wr = Math.cos(-2 * Math.PI / len);
    var wi = Math.sin(-2 * Math.PI / len);
    for (i = 0; i < size; i += len) {
      var cr = 1, ci = 0;
      for (k = 0; k < len / 2; k++) {
        var a = i + k, b = a + len / 2;
        var vr = re[b] * cr - im[b] * ci;
        var vi = re[b] * ci + im[b] * cr;
        re[b] = re[a] - vr; im[b] = im[a] - vi;
        re[a] = re[a] + vr; im[a] = im[a] + vi;
        var ncr = cr * wr - ci * wi;
        ci = cr * wi + ci * wr;
        cr = ncr;
      }
    }
  }
  var binHz = rate / size;
  var tot = 0, mid = 0;
  for (k = 1; k < size / 2; k++) {
    var f = k * binHz;
    if (f < 60 || f > 7000) continue;
    var p = re[k] * re[k] + im[k] * im[k];
    tot += p;
    if (f >= 300 && f <= 3400) mid += p;
  }
  return tot > 0 ? mid / tot : 0;
}

/** 这一帧「像人声」吗：既是浊音（自相关高）又有人声共振峰能量（不是低频轰鸣）。 */
function duplexSpeechLike(frame, rate, cfg) {
  cfg = cfg || DUPLEX_DEFAULT_CFG;
  if (duplexVoicingScore(frame, rate) < cfg.voicedMin) return false;
  return duplexMidFrac(frame, rate) >= cfg.midFracMin;
}

function duplexNewVadState() {
  return { phase: 'idle', totalMs: 0, silenceMs: 0, noise: 0.004, peak: 0, voicedMs: 0 };
}

/**
 * 逐帧 VAD（纯函数，就地修改 vs）。
 * 返回：'' 静默 / 'start' 检测到起说 / 'collect' 句中 / 'end' 一句结束 / 'discard' 太短丢弃
 */
function duplexVadFrame(vs, rms, frameMs, cfg, voiced) {
  cfg = cfg || DUPLEX_DEFAULT_CFG;
  if (voiced === undefined) voiced = true;   // 旧调用方/单测只给电平 → 视为人声
  var thresh = Math.max(cfg.minThresh, vs.noise * cfg.noiseFactor);
  if (vs.phase === 'idle') {
    var a = Math.min(1, frameMs / 1500);
    // 噪声底缓慢跟随环境：只向下/小幅向上，避免把人声抬成"新噪声底"
    var target = Math.min(rms, vs.noise * 4 + 0.02);
    vs.noise = vs.noise * (1 - a) + target * a;
    if (rms > thresh) {
      vs.phase = 'speech';
      vs.totalMs = frameMs;
      vs.silenceMs = 0;
      vs.peak = rms;
      vs.voicedMs = voiced ? frameMs : 0;
      return 'start';
    }
    return '';
  }
  vs.totalMs += frameMs;
  if (rms > vs.peak) vs.peak = rms;
  if (rms > thresh * 0.7) vs.silenceMs = 0;
  else vs.silenceMs += frameMs;
  if (voiced && rms > thresh * 0.7) vs.voicedMs = (vs.voicedMs || 0) + frameMs;
  if (vs.silenceMs >= cfg.endSilenceMs) {
    var speechMs = vs.totalMs - vs.silenceMs;
    var wasPeak = vs.peak;
    var wasVoiced = vs.voicedMs || 0;
    vs.phase = 'idle';
    vs.totalMs = 0;
    vs.silenceMs = 0;
    vs.peak = 0;
    vs.voicedMs = 0;
    if (speechMs >= cfg.minSpeechMs && wasVoiced >= cfg.minVoicedMs) return 'end';
    // 太短，或够长但不像人声（咳嗽/关门/噪声）→ 判为环境噪声，抬高噪声底
    vs.noise = Math.min(0.12, Math.max(vs.noise, wasPeak * 0.6));
    return 'discard';
  }
  // 稳态噪声（发动机/空调）：录了很久仍没有像样的语音帧 → 当噪声丢弃，并抬高噪声底
  var unvoicedLimit = cfg.maxUnvoicedMs || 2500;
  if (vs.totalMs >= unvoicedLimit && (vs.voicedMs || 0) < cfg.minVoicedMs) {
    var wasPeakU = vs.peak;
    vs.phase = 'idle';
    vs.totalMs = 0;
    vs.silenceMs = 0;
    vs.peak = 0;
    vs.voicedMs = 0;
    vs.noise = Math.min(0.12, Math.max(vs.noise, wasPeakU * 0.6));
    return 'discard';
  }
  if (vs.totalMs >= cfg.maxSegmentMs) {
    vs.phase = 'idle';
    vs.totalMs = 0;
    vs.silenceMs = 0;
    vs.peak = 0;
    vs.voicedMs = 0;
    return 'end';
  }
  return 'collect';
}

/** 朗读前截断：优先在句读处切，避免念到一半断在词中间。 */
function duplexTruncateForTts(text, maxChars) {
  var t = String(text || '').trim();
  var max = Number(maxChars) > 0 ? Number(maxChars) : DUPLEX_DEFAULT_CFG.ttsMaxChars;
  if (t.length <= max) return t;
  var cut = t.slice(0, max);
  var marks = ['。', '！', '？', '；', '!', '?', '.', ';', '\n'];
  var idx = -1;
  for (var i = 0; i < marks.length; i++) {
    var p = cut.lastIndexOf(marks[i]);
    if (p > idx) idx = p;
  }
  if (idx > max * 0.5) cut = cut.slice(0, idx + 1);
  return cut;
}

function duplexStatusLabel(state) {
  switch (state) {
    case 'listening': return '在听…';
    case 'capturing': return '正在听你说…';
    case 'transcribing': return '识别中…';
    case 'thinking': return '思考中…';
    case 'waiting': return '等待当前回答完成…';
    case 'speaking': return '正在回答…（说话可打断）';
    default: return '';
  }
}

function duplexReplyTextFromDom() {
  try {
    var bubbles = document.querySelectorAll('#log .msg-agent .bubble');
    if (!bubbles.length) return '';
    return bubbles[bubbles.length - 1].textContent || '';
  } catch (_) { return ''; }
}

function duplexPlainForTts(raw) {
  var t = String(raw || '');
  if (typeof plainTextForTts === 'function') return plainTextForTts(t);
  return t.replace(/\s+/g, ' ').trim();
}

/** 语气词 / 拟声词 / 停顿词：识别出来也没让 agent 干什么事，应当忽略而不是打断当前回答。 */
var DUPLEX_FILLER_CHARS = '嗯啊哦呃唔噢喔诶哎咳唉嘿哈呵呼嘶额嘛吧呀嘞咯嗷呜哼嘻咦呃';

/**
 * 判断一段识别文本是否「值得打断 agent 当前回复」。
 * 空 / 纯标点 / 全是语气词（嗯、啊、咳咳、哈哈…）/ 单个非指令字 → false（忽略，继续干活）。
 */
function duplexIsMeaningful(text) {
  var t = String(text || '');
  t = t.replace(/[\s\u3000]+/g, '');
  t = t.replace(/[，。！？；：、,.!?;:"'“”‘’（）()【】\[\]…—\-~～·]/g, '');
  if (!t) return false;
  var allFiller = true;
  for (var i = 0; i < t.length; i++) {
    if (DUPLEX_FILLER_CHARS.indexOf(t.charAt(i)) < 0) { allFiller = false; break; }
  }
  if (allFiller) return false;
  if (t.length === 1) return '停走开不说等别关'.indexOf(t) >= 0;
  return true;
}

(function initVoiceDuplex() {
  var msg = document.getElementById('msg');
  var AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!msg || !AudioCtx) return;
  var btn = document.getElementById('duplexBtn');
  var supported = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia)
    && window.isSecureContext !== false;
  if (!supported) {
    if (btn && btn.parentNode) btn.parentNode.removeChild(btn);
    return;
  }

  // 开关：CODEAGENT_VOICE_DUPLEX_ENABLED（默认 1）。关闭时隐藏 dock 按钮并退出当前会话。
  var enabled = true;
  function applyEnabled() {
    if (btn) btn.hidden = !enabled;
    if (!enabled && active) stopDuplex('已关闭全双工语音对话');
  }
  function loadEnabled() {
    enabled = true;
    try {
      if (typeof fetch === 'function') {
        fetch('/api/ui/env/chat', { credentials: 'same-origin' })
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(function (j) {
            if (!j) return;
            var v = j.CODEAGENT_VOICE_DUPLEX_ENABLED;
            if (v === undefined || v === null || v === '') return;
            enabled = String(v) !== '0';
            applyEnabled();
          })
          .catch(function () {});
      }
    } catch (_) {}
  }
  function setEnabled(on) {
    enabled = !!on;
    applyEnabled();
  }
  loadEnabled();
  applyEnabled();
  window.addEventListener('ca:duplex-enabled-changed', function () { loadEnabled(); });

  var CFRAME = 2048;           // ScriptProcessor 帧长（样本数）
  var PREROLL_SPEAKING_FACTOR = 5;  // 播放中保留前摇 = prerollMs * 5（够包住打断的那句开头）

  var cfg = duplexCfg();
  var active = false;
  var state = 'off';           // off | listening | capturing | transcribing | thinking | waiting | speaking
  var bargeCand = null;        // 候选打断 { prev: 'speaking'|'thinking' }：先录下识别，无意义就忽略、接着原状态干活
  var playbackPaused = false;  // 候选打断期间暂停播报（StreamTts / audioEl / speechSynthesis）
  var duplexSid = '';
  var turnSeq = 0;

  var audioCtx = null;
  var stream = null;
  var source = null;
  var processor = null;
  var muteGain = null;
  var captureRate = 16000;
  var echoCancelled = false;

  var vad = duplexNewVadState();
  var preroll = [];
  var prerollMs = 0;
  var segment = [];
  var segmentMs = 0;
  // 声纹校验滚动窗口：最近 ≤8 秒的用户语音（短句声纹得分不稳，拼长再比）
  var VP_WIN_SAMPLES = 16000 * 8;
  var vpWin = [];
  var vpWinSamples = 0;
  var lastFrameMs = 0;

  var audioEl = null;
  var audioUrl = '';
  var currentPlain = '';
  var streamCtl = null;        // 流式朗读控制器（06g StreamTts），边生成边播报
  var bargeWin = [];           // 最近 ~1s 的打断判定帧 [{ok, ms}]
  var thinkWin = [];           // 思考期打断判定窗
  var speakFloor = 0.02;
  var turnTimer = 0;
  var thinkTimer = 0;
  var mergeTimer = 0;
  var pendingText = '';        // 已识别但还没发送的一句（等续说窗口）

  var bar = null;
  var barViz = null;
  var barStatus = null;
  var barSub = null;
  var barInterrupt = null;
  var lastSaid = '';
  var vizLevel = 0;

  function sl() { return document.getElementById('log'); }

  function duplexStatusHint(state) {
    switch (state) {
      case 'listening': return '直接说话，说完自动发送';
      case 'capturing': return '说完停顿一下即可';
      case 'transcribing': return '正在把你的话转成文字';
      case 'thinking': return '直接开口说话可打断当前回答';
      case 'waiting': return '当前回答结束后自动发送';
      case 'speaking': return echoCancelled ? '直接开口说话可打断' : '点「打断」按钮（或点状态条）可插话';
      default: return '';
    }
  }

  function ensureBar() {
    if (bar) return bar;
    bar = document.createElement('div');
    bar.className = 'duplex-bar';
    bar.hidden = true;
    bar.setAttribute('role', 'status');
    bar.setAttribute('aria-live', 'polite');

    barViz = document.createElement('span');
    barViz.className = 'duplex-bar__viz';
    barViz.setAttribute('aria-hidden', 'true');
    for (var i = 0; i < 4; i++) {
      var bl = document.createElement('i');
      bl.className = 'duplex-bar__bar';
      barViz.appendChild(bl);
    }
    bar.appendChild(barViz);

    var col = document.createElement('span');
    col.className = 'duplex-bar__col';

    barStatus = document.createElement('span');
    barStatus.className = 'duplex-bar__status';
    barStatus.textContent = '';
    col.appendChild(barStatus);

    barSub = document.createElement('span');
    barSub.className = 'duplex-bar__sub';
    barSub.textContent = '';
    col.appendChild(barSub);
    bar.appendChild(col);

    var acts = document.createElement('span');
    acts.className = 'duplex-bar__actions';

    barInterrupt = document.createElement('button');
    barInterrupt.type = 'button';
    barInterrupt.className = 'duplex-bar__btn duplex-bar__btn--interrupt';
    barInterrupt.textContent = '打断';
    barInterrupt.hidden = true;
    barInterrupt.addEventListener('click', function (e) {
      e.stopPropagation();
      interruptNow();
    });
    acts.appendChild(barInterrupt);

    var closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'duplex-bar__btn duplex-bar__btn--close';
    closeBtn.textContent = '结束';
    closeBtn.title = '结束语音对话';
    closeBtn.setAttribute('aria-label', '结束语音对话');
    closeBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      stopDuplex('已结束语音对话');
    });
    acts.appendChild(closeBtn);

    bar.appendChild(acts);
    bar.addEventListener('click', function (e) {
      if (e.target && e.target.closest && e.target.closest('button')) return;
      interruptNow();
    });
    document.body.appendChild(bar);
    return bar;
  }

  function placeBar() {
    if (!bar) return;
    var box = document.querySelector('.compose__box') || document.querySelector('.compose');
    if (!box) return;
    var r = box.getBoundingClientRect();
    if (!r.width) return;
    var w = Math.min(Math.round(r.width), 560);
    bar.style.width = w + 'px';
    bar.style.left = Math.round(r.left + (r.width - w) / 2) + 'px';
    bar.style.transform = 'none';
    var bottom = Math.round(window.innerHeight - r.top + 8);
    bottom = Math.min(Math.max(bottom, 12), Math.round(window.innerHeight - 72));
    bar.style.bottom = bottom + 'px';
  }

  function renderSub() {
    if (!barSub) return;
    var sub = '';
    if (state === 'speaking' && currentPlain) {
      sub = '播报：' + currentPlain;
    } else if (lastSaid) {
      sub = '你说：' + lastSaid;
    }
    barSub.textContent = sub || duplexStatusHint(state);
  }

  function setSaid(text) {
    lastSaid = String(text || '').trim();
    renderSub();
  }

  function setStatus(st, text, keepState) {
    if (keepState) st = state;
    state = st;
    ensureBar();
    placeBar();
    bar.hidden = !active;
    bar.setAttribute('data-duplex-state', st || 'off');
    if (barStatus) {
      var lbl = text != null ? text : duplexStatusLabel(st);
      if (text == null) {
        if (st === 'thinking') lbl = '思考中…（直接说话可打断）';
        else if (st === 'speaking' && !echoCancelled) lbl = '正在回答…（点「打断」插话）';
      }
      barStatus.textContent = lbl;
    }
    renderSub();
    if (barInterrupt) barInterrupt.hidden = st !== 'speaking' && st !== 'thinking';
    if (btn) {
      if (active) btn.setAttribute('data-duplex-state', st || 'on');
      else btn.removeAttribute('data-duplex-state');
    }
  }

  function pulseViz(rms) {
    if (!barViz) return;
    var target = Math.min(1, Math.sqrt(Math.max(0, rms)) * 2.4);
    vizLevel = vizLevel * 0.55 + target * 0.45;
    barViz.style.setProperty('--lv', vizLevel.toFixed(3));
  }

  function buzz(ms) { try { if (navigator.vibrate) navigator.vibrate(ms); } catch (_) {} }

  function beep(freq, dur) {
    if (!audioCtx) return;
    try {
      var o = audioCtx.createOscillator();
      var g = audioCtx.createGain();
      o.type = 'sine';
      o.frequency.value = freq;
      var t0 = audioCtx.currentTime;
      g.gain.setValueAtTime(0.0001, t0);
      g.gain.exponentialRampToValueAtTime(0.06, t0 + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
      o.connect(g);
      g.connect(audioCtx.destination);
      o.start(t0);
      o.stop(t0 + dur + 0.02);
    } catch (_) {}
  }

  function clearTimers() {
    if (turnTimer) { clearTimeout(turnTimer); turnTimer = 0; }
    if (thinkTimer) { clearTimeout(thinkTimer); thinkTimer = 0; }
    cancelMergeTimer();
  }

  function cancelMergeTimer() {
    if (mergeTimer) { clearTimeout(mergeTimer); mergeTimer = 0; }
  }

  /** 等续说窗口：窗口内用户再开口（merged 进 pendingText）就把发送推迟。 */
  function armMergeFlush() {
    cancelMergeTimer();
    if (!pendingText) return;
    mergeTimer = setTimeout(function () {
      mergeTimer = 0;
      if (!active || !pendingText) return;
      if (state !== 'listening') return;
      if (vad.phase === 'speech') { armMergeFlush(); return; }
      var text = pendingText;
      pendingText = '';
      duplexSendText(text);
    }, cfg.mergeWaitMs);
  }

  function stopStreamTts() {
    if (!streamCtl) return;
    var c = streamCtl;
    streamCtl = null;
    try { c.stop(); } catch (_) {}
  }

  function stopSpeakingAudio() {
    stopStreamTts();
    if (audioEl) {
      try { audioEl.pause(); audioEl.src = ''; } catch (_) {}
      audioEl.onended = null;
      audioEl.onerror = null;
      audioEl = null;
    }
    if (audioUrl) {
      try { URL.revokeObjectURL(audioUrl); } catch (_) {}
      audioUrl = '';
    }
    if (window.speechSynthesis) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }
    playbackPaused = false;
    bargeWin = [];
  }

  /** 候选打断：先暂停播报（不销毁），识别结果无意义就接着播。 */
  function pausePlayback() {
    playbackPaused = true;
    if (streamCtl && typeof streamCtl.pause === 'function') {
      try { streamCtl.pause(); } catch (_) {}
    }
    if (audioEl) { try { audioEl.pause(); } catch (_) {} }
    if (window.speechSynthesis && window.speechSynthesis.pause) {
      try { window.speechSynthesis.pause(); } catch (_) {}
    }
  }

  function resumePlayback() {
    if (!playbackPaused) return;
    playbackPaused = false;
    if (streamCtl && typeof streamCtl.resume === 'function') {
      try { streamCtl.resume(); } catch (_) {}
    }
    if (audioEl) {
      try {
        var p = audioEl.play();
        if (p && typeof p.catch === 'function') p.catch(function () {});
      } catch (_) {}
    }
    if (window.speechSynthesis && window.speechSynthesis.resume) {
      try { window.speechSynthesis.resume(); } catch (_) {}
    }
  }

  /** 候选打断作废（没识别出内容 / 全是语气词 / 短噪声被丢弃）：恢复被打断前的状态继续干活。 */
  function abandonBargeCandidate() {
    var cand = bargeCand;
    bargeCand = null;
    if (!cand) return;
    if (cand.prev === 'speaking') {
      resumePlayback();
      setStatus('speaking', duplexStatusLabel('speaking'));
    } else {
      resumePlayback();
      setStatus('thinking', duplexStatusLabel('thinking'));
    }
  }

  /** 候选打断的真结果落地：有意义 → 真打断（取消本轮 + 当新的一句发出去）；无意义 → 忽略。 */
  function resolveBargeCandidate(text) {
    var cand = bargeCand;
    bargeCand = null;
    if (!cand) return;
    if (!duplexIsMeaningful(text)) {
      resetBuffers();
      thinkWin = [];
      abandonBargeCandidateRestore(cand);
      beep(240, 0.05);
      return;
    }
    cancelCurrentRun();
    resetBuffers();
    thinkWin = [];
    pendingText = '';
    setSaid('');
    buzz(10);
    setStatus('listening', duplexStatusLabel('listening'));
    duplexSendText(String(text || '').trim());
  }

  function abandonBargeCandidateRestore(cand) {
    resumePlayback();
    if (cand.prev === 'speaking') setStatus('speaking', duplexStatusLabel('speaking'));
    else setStatus('thinking', duplexStatusLabel('thinking'));
  }

  function resetBuffers() {
    vad = duplexNewVadState();
    preroll = [];
    prerollMs = 0;
    segment = [];
    segmentMs = 0;
    bargeWin = [];
    speakFloor = 0.02;
  }

  function backToListening() {
    if (!active) return;
    clearTimers();
    thinkSpeechMs = 0;
    bargeCand = null;
    stopSpeakingAudio();
    resetBuffers();
    thinkWin = [];
    setStatus('listening', duplexStatusLabel('listening'));
    if (pendingText) armMergeFlush();   // thinking 期续说的内容，回答播完后自动发出
  }

  // ---------- 音频采集 ----------

  function releaseAudio() {
    if (processor) {
      try { processor.onaudioprocess = null; } catch (_) {}
      try { processor.disconnect(); } catch (_) {}
    }
    try { if (source) source.disconnect(); } catch (_) {}
    try { if (muteGain) muteGain.disconnect(); } catch (_) {}
    processor = null;
    source = null;
    muteGain = null;
    if (audioCtx) {
      try { audioCtx.close(); } catch (_) {}
      audioCtx = null;
    }
    if (stream) {
      try { stream.getTracks().forEach(function (t) { t.stop(); }); } catch (_) {}
      stream = null;
    }
  }

  function onFrame(raw) {
    if (!active) return;
    var frame = new Float32Array(raw.length);
    frame.set(raw);
    var frameMs = frame.length / captureRate * 1000;
    lastFrameMs = frameMs;
    var rms = duplexRms(frame);
    pulseViz(rms);

    var voiced = rms >= Math.max(cfg.minThresh, vad.noise * cfg.noiseFactor) * 0.5
      && duplexSpeechLike(frame, captureRate, cfg);

    if (state === 'speaking' && !bargeCand) {
      // 播放期：保留较长前摇（用户打断时把这句话的开头也带上）+ 检测打断
      preroll.push(frame);
      prerollMs += frameMs;
      var keepMs = cfg.prerollMs * PREROLL_SPEAKING_FACTOR;
      while (preroll.length > 1 && prerollMs - (preroll[0].length / captureRate * 1000) >= keepMs) {
        prerollMs -= preroll[0].length / captureRate * 1000;
        preroll.shift();
      }
      handleSpeakingFrame(rms, frameMs, voiced);
      return;
    }

    // listening / capturing / transcribing / thinking 都继续采集：
    // 识别或思考期间用户接着说话，不再被静默丢弃
    if (!bargeCand && state !== 'listening' && state !== 'capturing'
        && state !== 'transcribing' && state !== 'thinking') return;

    if (vad.phase !== 'speech') {
      preroll.push(frame);
      prerollMs += frameMs;
      while (preroll.length > 1 && prerollMs - (preroll[0].length / captureRate * 1000) >= cfg.prerollMs) {
        prerollMs -= preroll[0].length / captureRate * 1000;
        preroll.shift();
      }
      var ev0 = duplexVadFrame(vad, rms, frameMs, cfg, voiced);
      if (ev0 === 'start') {
        segment = preroll.slice();
        segmentMs = prerollMs;
        cancelMergeTimer();   // 又开口了：这句还没说完，先别发
        if (!bargeCand && (state === 'listening' || state === 'capturing')) {
          setStatus('capturing', duplexStatusLabel('capturing'));
        }
      }
      return;
    }

    // capturing
    segment.push(frame);
    segmentMs += frameMs;
    if (state === 'thinking' && !bargeCand) handleThinkingBarge(rms, frameMs, voiced);
    var ev = duplexVadFrame(vad, rms, frameMs, cfg, voiced);
    if (ev === 'end') {
      finishSegment();
    } else if (ev === 'discard') {
      resetBuffers();
      if (bargeCand) {
        var candD = bargeCand;
        bargeCand = null;
        abandonBargeCandidateRestore(candD);
      } else if (state === 'capturing' || state === 'listening') {
        setStatus('listening', duplexStatusLabel('listening'));
      }
      if (pendingText) armMergeFlush();
    }
  }

  /** 点「打断」/ 点状态条：停掉当前朗读或取消思考中这一轮，回到聆听。 */
  function interruptNow() {
    if (state === 'speaking') {
      stopSpeakingAudio();
      backToListening();
      return;
    }
    if (state === 'thinking') {
      cancelCurrentRun();
      setStatus('listening', duplexStatusLabel('listening'));
      return;
    }
  }

  /** 取消后端正在跑的这一轮（思考中插话用）。 */
  function cancelCurrentRun() {
    buzz(10);
    turnSeq++;            // 当前轮回调作废（流式朗读 / speakReply / 定时器）
    clearTimers();
    stopSpeakingAudio();
    thinkWin = [];
    try {
      if (typeof stopActiveChat === 'function'
          && typeof isSessionRunning === 'function' && isSessionRunning(sessionId)) {
        stopActiveChat();
      }
    } catch (_) {}
  }

  /**
   * 滑动窗口累计「像人声且够大声」的毫秒数，返回 { okMs, totalMs }。
   * 用比例而非「连续 N 帧」：人声里夹半帧辅音/静音不该把累计清零，
   * 而咳嗽/关门（~300ms 宽带瞬态）或稳态轰鸣（从不是人声）都到不了门槛。
   */
  function bargeWindow(win, ok, frameMs, cfg) {
    win.push({ ok: !!ok, ms: frameMs });
    var total = 0, okMs = 0, i;
    for (i = 0; i < win.length; i++) { total += win[i].ms; if (win[i].ok) okMs += win[i].ms; }
    var keep = cfg.bargeWindowMs || 900;
    while (win.length > 1 && total - win[0].ms >= keep) {
      total -= win[0].ms;
      if (win[0].ok) okMs -= win[0].ms;
      win.shift();
    }
    return { okMs: okMs, totalMs: total };
  }

  /** 思考中检测到用户持续说话 → 打断当前轮，把正在录的这段当作新的一句。 */
  function handleThinkingBarge(rms, frameMs, voiced) {
    // 思考中没在播报，用与 VAD 起说相同的阈值即可（不必等到"播放期打断"那么大声）
    var thresh = Math.max(cfg.minThresh, vad.noise * cfg.noiseFactor);
    var w = bargeWindow(thinkWin, voiced && rms > thresh, frameMs, cfg);
    if (w.okMs < cfg.thinkBargeMs) return;
    thinkWin = [];
    // 先当候选：暂停（若有）播报并继续录，识别出有意义的内容才真的取消当前轮
    bargeCand = { prev: 'thinking' };
    pausePlayback();
    buzz(10);
    setStatus('thinking', duplexStatusLabel('capturing'), true);
  }

  function handleSpeakingFrame(rms, frameMs, voiced) {
    if (!echoCancelled) { bargeWin = []; return; }   // 无回声消除时不冒险打断（否则会自激）
    speakFloor = speakFloor * 0.97 + Math.min(rms, 0.2) * 0.03;
    var thresh = Math.max(cfg.bargeMinRms, speakFloor * cfg.bargeFloorFactor);
    if (cfg.bargeMaxRms > 0 && thresh > cfg.bargeMaxRms) thresh = cfg.bargeMaxRms;
    var w = bargeWindow(bargeWin, voiced && rms > thresh, frameMs, cfg);
    if (w.okMs < cfg.bargeMs) return;
    // 疑似打断：先暂停播报（不销毁），把这段（含前摇）当候选录下来；识别出有意义的话才真打断
    bargeWin = [];
    bargeCand = { prev: 'speaking' };
    pausePlayback();
    buzz(10);
    vad = duplexNewVadState();
    vad.phase = 'speech';
    vad.silenceMs = 0;
    vad.totalMs = prerollMs;
    vad.voicedMs = Math.max(cfg.minVoicedMs, cfg.bargeMs);
    segment = preroll.slice();
    segmentMs = prerollMs;
    setStatus('speaking', duplexStatusLabel('capturing'), true);
  }

  function concatFrames(frames) {
    var total = 0;
    for (var i = 0; i < frames.length; i++) total += frames[i].length;
    var out = new Float32Array(total);
    var off = 0;
    for (var j = 0; j < frames.length; j++) {
      out.set(frames[j], off);
      off += frames[j].length;
    }
    return out;
  }

  function vpWindowPush(int16) {
    if (!int16 || !int16.length) return;
    vpWin.push(int16);
    vpWinSamples += int16.length;
    while (vpWinSamples > VP_WIN_SAMPLES && vpWin.length > 1) {
      vpWinSamples -= vpWin[0].length;
      vpWin.shift();
    }
  }

  /** 声纹校验音频：窗口内累计音频（无累积时返回当前句） */
  function vpWindowB64(curLen, curB64) {
    if (vpWinSamples <= curLen) return curB64;
    try {
      var mergedVp = new Int16Array(vpWinSamples);
      var off = 0;
      for (var i = 0; i < vpWin.length; i++) {
        mergedVp.set(vpWin[i], off);
        off += vpWin[i].length;
      }
      return voiceInt16ToBase64(mergedVp);
    } catch (_) { return curB64; }
  }

  function finishSegment() {
    var merged = concatFrames(segment);
    var hadAudio = merged.length > 0;
    resetBuffers();
    if (!hadAudio) {
      if (bargeCand) { abandonBargeCandidate(); return; }
      setStatus('listening', duplexStatusLabel('listening'));
      return;
    }
    var b64 = '';
    var int16 = null;
    try {
      int16 = (typeof voiceResampleToInt16 === 'function')
        ? voiceResampleToInt16(merged, captureRate, 16000)
        : new Int16Array(0);
      b64 = (typeof voiceInt16ToBase64 === 'function') ? voiceInt16ToBase64(int16) : '';
    } catch (_) { b64 = ''; }
    if (!b64) {
      if (bargeCand) { abandonBargeCandidate(); return; }
      setStatus('listening', duplexStatusLabel('listening'));
      return;
    }
    var vpB64 = b64;
    try {
      if (int16 && int16.length) vpWindowPush(int16);
      vpB64 = vpWindowB64(int16 ? int16.length : 0, b64);
    } catch (_) { vpB64 = b64; }
    var recP = null;
    try {
      if (window.__voiceRecord && typeof window.__voiceRecord.save === 'function') {
        recP = window.__voiceRecord.save(b64, 16000);
      }
    } catch (_) { recP = null; }
    transcribeAndSend(b64, recP, vpB64);
  }

  // ---------- 识别 + 自动发送 ----------

  function ignoreByVoiceLock(lockRes) {
    var why;
    if (lockRes && lockRes.reason === 'too_short') why = '语音太短，无法验证声纹，已忽略';
    else if (lockRes && lockRes.reason === 'error') why = '声纹校验失败，已忽略';
    else if (lockRes && lockRes.reason === 'no_voiceprint') why = '声纹未注册，已忽略';
    else if (lockRes && lockRes.reason === 'collecting') {
      why = '声纹样本还不够（句子偏短'
        + (typeof lockRes.score === 'number' ? '，相似度 ' + lockRes.score.toFixed(2) : '')
        + '），这句没发，请再说一句';
    }
    else {
      why = '不是主人的声音';
      if (lockRes && typeof lockRes.score === 'number') {
        why += '（相似度 ' + lockRes.score.toFixed(2)
          + (typeof lockRes.threshold === 'number' ? ' / 阈值 ' + lockRes.threshold : '') + '）';
      }
      why += '，已忽略';
    }
    if (bargeCand) {
      var prevCand = bargeCand;
      bargeCand = null;
      abandonBargeCandidateRestore(prevCand);
    }
    setStatus(state, why);
    beep(300, 0.09);
  }

  async function fetchTranscript(audioBase64) {
    var resp = await fetch('/api/audio/transcribe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({
        audio_base64: audioBase64,
        sample_rate: 16000,
        language: 'zh-CN',
        audio_llm_id: (typeof getSelectedAudioModel === 'function'
          ? getSelectedAudioModel() : '') || undefined
      })
    });
    var data = await resp.json().catch(function () { return {}; });
    if (!resp.ok) throw new Error(data.detail || resp.statusText || '转写失败');
    return String(data.text || '').trim();
  }

  async function transcribeAndSend(audioBase64, recP, verifyBase64) {
    var useLock = !!(window.__voiceLock && typeof window.__voiceLock.isEnabled === 'function'
        && window.__voiceLock.isEnabled());
    var fromState = state;
    if (bargeCand) setStatus(fromState, duplexStatusLabel('transcribing'), true);
    else if (fromState === 'capturing') setStatus('transcribing', duplexStatusLabel('transcribing'));
    var text = '';
    try {
      if (useLock && typeof window.__voiceLock.transcribe === 'function') {
        // 声纹锁：一步拿「文本 + 声纹判定」（火山引擎一次调用同时完成 ASR 与声纹比对）
        var lockRes = null;
        try { lockRes = await window.__voiceLock.transcribe(audioBase64, 'zh-CN', verifyBase64 || audioBase64); } catch (_) { lockRes = null; }
        if (!active) return;
        if (!lockRes || !lockRes.ok) { ignoreByVoiceLock(lockRes); return; }
        text = String(lockRes.text || '').trim();
      } else {
        if (useLock) {
          // 旧路径：先本地 verify 再转写
          var vr = null;
          try { vr = await window.__voiceLock.verifyPcm(audioBase64, verifyBase64 || audioBase64); } catch (_) { vr = null; }
          if (!active) return;
          if (!vr || !vr.ok) { ignoreByVoiceLock(vr); return; }
        }
        text = await fetchTranscript(audioBase64);
      }
    } catch (_) {
      if (!active) return;
      if (bargeCand) { abandonBargeCandidate(); return; }
      if (state === 'capturing' || state === 'transcribing' || state === 'listening') {
        setStatus('listening', '没听清，继续说话…');
      }
      beep(300, 0.09);
      if (pendingText) armMergeFlush();
      return;
    }
    if (!active) return;
    if (bargeCand) { resolveBargeCandidate(text); return; }
    if (!text) {
      if (state === 'capturing' || state === 'transcribing' || state === 'listening') {
        setStatus('listening', '没识别到内容，继续说话…');
      }
      if (pendingText) armMergeFlush();
      return;
    }
    // 录音落地：补写这句识别出的文本
    try {
      if (recP && typeof recP.then === 'function' && window.__voiceRecord) {
        recP.then(function (id) { if (id) window.__voiceRecord.attachText(id, text); });
      }
    } catch (_) {}
    // 未注册声纹时：把这句已识别的本人语音喂给声纹锁，攒够 6 秒自动注册
    try {
      if (window.__voiceLock && typeof window.__voiceLock.feedUtterance === 'function') {
        window.__voiceLock.feedUtterance(audioBase64);
      }
    } catch (_) {}
    // 拼到本句待发送文本（续说合并）
    pendingText = pendingText ? (pendingText + text) : text;
    setSaid(pendingText);
    if (state === 'thinking' || state === 'speaking' || state === 'waiting') {
      // 本轮已经发出去了：续说的部分留到本轮回答播完后再自动发送
      return;
    }
    setStatus(vad.phase === 'speech' ? 'capturing' : 'listening',
      vad.phase === 'speech' ? duplexStatusLabel('capturing') : '继续说，说完了自动发送…');
    if (vad.phase !== 'speech') armMergeFlush();
  }

  function duplexSendText(text) {
    if (!active) return;
    pendingText = '';
    if (typeof isSessionRunning === 'function' && isSessionRunning(sessionId)) {
      setStatus('waiting', duplexStatusLabel('waiting'));
      setTimeout(function () { if (active && state === 'waiting') duplexSendText(text); }, 800);
      return;
    }
    turnSeq++;
    var seq = turnSeq;
    duplexSid = sessionId;
    try { msg.value = ''; } catch (_) {}
    msg.value = text;
    if (typeof saveMsgDraft === 'function') saveMsgDraft();
    beep(880, 0.05);
    stopStreamTts();
    stopSpeakingAudio();
    currentPlain = '';
    streamCtl = makeStreamCtl(seq);
    setStatus('thinking', duplexStatusLabel('thinking'));
    clearTimers();
    thinkTimer = setTimeout(function () {
      if (active && state === 'thinking' && seq === turnSeq) {
        setStatus('listening', '等太久没等到回答，继续说话…');
        backToListening();
      }
    }, cfg.thinkTimeoutMs);

    try {
      try { window.__chatSubmitOrigin = 'duplex'; } catch (_) {}
      var p = (typeof submitChatMessage === 'function') ? submitChatMessage() : null;
      if (!p) { backToListening(); return; }
      if (typeof p.then === 'function') {
        p.then(function () { onTurnMaybeFinished(seq); })
         .catch(function () {
           if (active && seq === turnSeq && state === 'thinking') backToListening();
         });
      }
    } catch (_) {
      backToListening();
    }
  }

  function onTurnMaybeFinished(seq) {
    if (!active || seq !== turnSeq) return;
    if (state !== 'thinking' && state !== 'speaking') return;
    if (streamCtl && streamCtl.hasChunks()) {
      // 本轮已经在流式朗读（06g）：冲掉剩余文本；播放完成由 ctl.onDone 回到聆听
      if (streamCtl.isDone()) backToListening();
      else streamCtl.finish();
      return;
    }
    if (state !== 'thinking') return;
    if (turnTimer) return;
    turnTimer = setTimeout(function () {
      turnTimer = 0;
      if (active && seq === turnSeq && state === 'thinking') speakReply(seq);
    }, 300);
  }

  function onRunFinished(ev) {
    if (!active) return;
    var d = (ev && ev.detail) || {};
    if (d.sessionId && duplexSid && d.sessionId !== duplexSid) return;
    if (d.origin === 'typed') return;   // 浏览器输入框打字的轮次不归全双工管
    if (d.cancelled) {
      stopStreamTts();
      if (state === 'thinking' || state === 'speaking') backToListening();
      return;
    }
    if (state !== 'thinking' && state !== 'speaking') return;
    onTurnMaybeFinished(turnSeq);
  }

  function onRunStarted(ev) {
    if (!active) return;
    var d = (ev && ev.detail) || {};
    if (d.sessionId && duplexSid && d.sessionId !== duplexSid) return;
    if (d.origin === 'typed') return;
    // 自动续跑：正在朗读上一段 → 停掉，回到思考态等最终回答
    if (state === 'speaking') {
      stopSpeakingAudio();
      setStatus('thinking', duplexStatusLabel('thinking'));
    }
  }

  // ---------- TTS 朗读 ----------

  /** 为当前轮建一个流式朗读控制器：text_delta 到的每一句先合成先播，不等全文。 */
  function makeStreamCtl(seq) {
    if (typeof StreamTts === 'undefined' || !StreamTts || typeof StreamTts.create !== 'function') return null;
    return StreamTts.create({
      onStart: function () {
        if (!active || seq !== turnSeq) return;
        if (state !== 'thinking' && state !== 'speaking') return;
        setStatus('speaking', duplexStatusLabel('speaking'));
      },
      onChunk: function (_chunk, soFar) {
        if (!active || seq !== turnSeq) return;
        currentPlain = String(soFar || '');
        renderSub();
      },
      onDone: function () {
        if (!active || seq !== turnSeq) return;
        if (state === 'speaking' || state === 'thinking') backToListening();
      }
    });
  }

  function onTextDelta(ev) {
    if (!active) return;
    var d = (ev && ev.detail) || {};
    if (d.sessionId && duplexSid && d.sessionId !== duplexSid) return;
    if (d.origin === 'typed') return;
    if (state !== 'thinking' && state !== 'speaking') return;
    if (!streamCtl) return;
    streamCtl.feed(d.text || '');
  }

  async function speakReply(seq) {
    if (!active || seq !== turnSeq) return;
    stopStreamTts();
    var raw = duplexReplyTextFromDom();
    var plain = duplexTruncateForTts(duplexPlainForTts(raw), cfg.ttsMaxChars);
    if (!plain || plain.length < 2) {
      backToListening();
      return;
    }
    currentPlain = plain;
    setStatus('speaking', duplexStatusLabel('speaking'));
    renderSub();
    if (typeof stopBubbleTtsPlayback === 'function') stopBubbleTtsPlayback();
    var settings = (typeof getTtsPlaybackSettings === 'function')
      ? getTtsPlaybackSettings() : { voice_id: '', model: '' };
    try {
      var r = await fetch('/api/tts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({
          text: plain,
          voice_id: settings.voice_id || undefined,
          model: settings.model || undefined
        })
      });
      if (!r.ok) throw new Error('tts ' + r.status);
      var blob = await r.blob();
      if (!active || seq !== turnSeq) return;
      playAudioBlob(blob, seq);
    } catch (_) {
      if (!active || seq !== turnSeq) return;
      speakWithBrowser(plain, seq);
    }
  }

  function playAudioBlob(blob, seq) {
    stopSpeakingAudio();
    audioUrl = URL.createObjectURL(blob);
    var a = new Audio(audioUrl);
    audioEl = a;
    bargeWin = [];
    speakFloor = 0.02;
    preroll = [];
    prerollMs = 0;
    function done() {
      if (audioEl !== a) return;
      stopSpeakingAudio();
      if (active && seq === turnSeq && state === 'speaking') backToListening();
    }
    a.onended = done;
    a.onerror = done;
    var p = a.play();
    if (p && typeof p.catch === 'function') {
      p.catch(function () {
        if (audioEl !== a) return;
        // 浏览器自动播放被拦截：提示点一下屏幕恢复
        if (barStatus) barStatus.textContent = '点击屏幕继续播放…';
        var resume = function () {
          document.removeEventListener('click', resume, true);
          if (audioEl !== a) return;
          try { a.play(); } catch (_) {}
          if (barStatus) barStatus.textContent = duplexStatusLabel('speaking');
        };
        document.addEventListener('click', resume, true);
      });
    }
  }

  function speakWithBrowser(text, seq) {
    if (!window.speechSynthesis) {
      if (active && seq === turnSeq) backToListening();
      return;
    }
    stopSpeakingAudio();
    bargeWin = [];
    speakFloor = 0.02;
    var u = new SpeechSynthesisUtterance(text);
    u.lang = 'zh-CN';
    u.onend = function () { if (active && seq === turnSeq && state === 'speaking') backToListening(); };
    u.onerror = function () { if (active && seq === turnSeq && state === 'speaking') backToListening(); };
    try { window.speechSynthesis.speak(u); } catch (_) { backToListening(); }
  }

  // ---------- 进入 / 退出 ----------

  async function startDuplex() {
    if (active) return;
    try { stopBubbleTtsPlayback(); } catch (_) {}
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 }
      });
    } catch (err) {
      var name = err && err.name;
      var why = name === 'NotAllowedError' ? '未授权麦克风权限'
        : (name === 'NotFoundError' ? '未检测到麦克风设备' : ((err && err.message) || '打开失败'));
      systemMsg('err', '语音对话无法启动：' + why);
      return;
    }
    try {
      var track = stream.getAudioTracks && stream.getAudioTracks()[0];
      var st = (track && track.getSettings) ? track.getSettings() : {};
      // 部分浏览器不上报该字段但实际开了 AEC：只有明确 false 才禁用语音打断
      echoCancelled = st.echoCancellation !== false;
    } catch (_) { echoCancelled = false; }

    try {
      try { audioCtx = new AudioCtx({ sampleRate: 16000 }); }
      catch (_) { audioCtx = new AudioCtx(); }
      if (audioCtx.state === 'suspended' && audioCtx.resume) {
        try { await audioCtx.resume(); } catch (_) {}
      }
      captureRate = audioCtx.sampleRate || 16000;
      source = audioCtx.createMediaStreamSource(stream);
      processor = audioCtx.createScriptProcessor(CFRAME, 1, 1);
      muteGain = audioCtx.createGain();
      muteGain.gain.value = 0;
      processor.onaudioprocess = function (ev) {
        onFrame(ev.inputBuffer.getChannelData(0));
      };
      source.connect(processor);
      processor.connect(muteGain);
      muteGain.connect(audioCtx.destination);
    } catch (err) {
      releaseAudio();
      systemMsg('err', '语音对话音频初始化失败：' + ((err && err.message) || err));
      return;
    }

    active = true;
    duplexSid = sessionId;
    cfg = duplexCfg();
    lastSaid = '';
    pendingText = '';
    thinkWin = [];
    bargeWin = [];
    vizLevel = 0;
    try { msg.blur(); } catch (_) {}
    try { if (window.getSelection) window.getSelection().removeAllRanges(); } catch (_) {}
    buzz(12);
    backToListening();
    setStatus('listening', duplexStatusLabel('listening'));
    ensureBar();
    bar.hidden = false;
    placeBar();
  }

  function stopDuplex(reason) {
    if (!active) return;
    active = false;
    clearTimers();
    stopSpeakingAudio();
    releaseAudio();
    resetBuffers();
    pendingText = '';
    state = 'off';
    if (bar) bar.hidden = true;
    if (btn) btn.removeAttribute('data-duplex-state');
    buzz(10);
    if (reason) systemMsg('info', reason);
  }

  if (btn) {
    btn.addEventListener('click', function () {
      if (active) stopDuplex('已结束语音对话');
      else startDuplex();
    });
  }

  window.addEventListener('resize', function () { if (active) placeBar(); });
  window.addEventListener('ca:run-finished', onRunFinished);
  window.addEventListener('ca:run-started', onRunStarted);
  window.addEventListener('ca:text-delta', onTextDelta);

  window.__voiceDuplex = {
    start: startDuplex,
    stop: stopDuplex,
    setEnabled: setEnabled,
    isEnabled: function () { return enabled; },
    getState: function () { return state; },
    __setStatus: function (st, text) { setStatus(st, text); },
    __isBarging: function () { return !!bargeCand; },
    __isPaused: function () { return !!playbackPaused; },
    __debug: function () {
      return { state: state, barge: bargeCand ? bargeCand.prev : null, paused: playbackPaused,
        noise: vad.noise, speakFloor: speakFloor, phase: vad.phase, segMs: segmentMs };
    },
    __setSaid: setSaid,
    // 自动化测试用：模拟一轮「已发送、等待流式回答」（不真的 POST /api/chat）
    __beginStreamTurn: function () {
      turnSeq++;
      stopSpeakingAudio();
      currentPlain = '';
      streamCtl = makeStreamCtl(turnSeq);
      setStatus('thinking', duplexStatusLabel('thinking'));
    },
    __streamFinish: function () { if (streamCtl) streamCtl.finish(); },
    // 自动化测试用：直接灌合成电平帧走真实 onFrame 路径
    __feedLevel: function (level, ms, kind) {
      // kind: 'speech'（默认，180Hz 谐波堆，实测过声学判据）/ 'noise'（宽带噪声）/ 'hum'（发动机轰鸣：低频谐波）
      var total = Math.max(1, Math.round(captureRate * ms / 1000));
      var kinds = { speech: [180, 8, 0.8], hum: [90, 12, 1.0] };
      var spec = kinds[kind || 'speech'];
      var f0 = spec ? spec[0] : 180, nh = spec ? spec[1] : 8, decay = spec ? spec[2] : 0.8;
      var norm = 0, k2;
      for (k2 = 1; k2 <= nh; k2++) norm += Math.pow(k2, -decay);
      for (var off = 0; off < total; off += CFRAME) {
        var len = Math.min(CFRAME, total - off);
        var buf = new Float32Array(len);
        for (var i = 0; i < len; i++) {
          var n = off + i;
          if (kind === 'noise') { buf[i] = level * 0.7 * (Math.random() * 2 - 1); continue; }
          var s = 0;
          for (k2 = 1; k2 <= nh; k2++) {
            s += Math.pow(k2, -decay) * Math.sin(2 * Math.PI * f0 * k2 * n / captureRate);
          }
          buf[i] = level * s / norm;
        }
        onFrame(buf);
      }
    }
  };
})();
