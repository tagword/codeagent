#!/usr/bin/env node
/**
 * 全双工语音对话（06e-voice-duplex.js）纯函数 + 结构契约回归测试。
 * D1: duplexRms —— 均方根电平
 * D2: duplexVadFrame —— 起说 / 持续 / 尾静音收尾 / 过短丢弃 / 超长切句 / 噪声底自适应
 * D3: duplexTruncateForTts —— 句读处截断
 * D4: duplexStatusLabel —— 各状态中文提示
 * D5: 结构契约 —— body.html 按钮、CSS 状态条、事件派发（WS + POST）、复用既有识别/TTS 接口
 */
'use strict';
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const DIR = '/home/u2/agent/codeagent/codeagent/web/static';
const SRC = path.join(DIR, '06e-voice-duplex.js');
const src = fs.readFileSync(SRC, 'utf8');

function makeSandbox() {
  const sandbox = {
    console,
    document: { getElementById: () => null, querySelectorAll: () => [], addEventListener: () => {} },
    navigator: {},
    window: { addEventListener: () => {} },
    setTimeout, clearTimeout, Date, Math, JSON, Promise, String, Number, Object,
    Float32Array, Int16Array, Uint8Array,
  };
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox, { filename: 'voice-duplex.js' });
  return sandbox;
}

let failed = 0;
function assert(cond, msg) {
  if (!cond) { console.error('FAIL: ' + msg); failed++; }
  else console.log('ok: ' + msg);
}

const sb = makeSandbox();
const CFG = sb.DUPLEX_DEFAULT_CFG;

// ---------- D1: duplexRms ----------
{
  assert(sb.duplexRms([]) === 0, 'empty -> 0');
  const flat = sb.duplexRms(new Float32Array([0.5, -0.5, 0.5, -0.5]));
  assert(Math.abs(flat - 0.5) < 1e-6, 'rms of ±0.5 = 0.5');
  const quiet = sb.duplexRms(new Float32Array([0.01, 0.01]));
  const loud = sb.duplexRms(new Float32Array([0.2, 0.2]));
  assert(loud > quiet, 'louder signal -> larger rms');
}

// ---------- D2: duplexVadFrame ----------
{
  const F = 128; // ms per frame
  function feed(vs, rms, n, cfg) {
    const evs = [];
    for (let i = 0; i < n; i++) evs.push(sb.duplexVadFrame(vs, rms, F, cfg || CFG));
    return evs;
  }

  // 基本：静音 → 起说 → 持续 → 尾静音收尾
  {
    const vs = sb.duplexNewVadState();
    const quiet = feed(vs, 0.003, 5);
    assert(quiet.every(e => e === ''), 'silence frames emit nothing');
    const first = sb.duplexVadFrame(vs, 0.08, F, CFG);
    assert(first === 'start', 'loud frame after silence -> start');
    assert(vs.phase === 'speech', 'phase becomes speech');
    const more = feed(vs, 0.08, 8);
    assert(more.every(e => e === 'collect'), 'continued speech -> collect');
    // 尾静音阈值按配置换算成帧数（默认 1600ms / 128ms = 13 帧）
    const need = Math.ceil(CFG.endSilenceMs / F) - 1;
    let endAt = -1;
    for (let i = 0; i < need + 5; i++) {
      const e = sb.duplexVadFrame(vs, 0.002, F, CFG);
      if (e === 'end') { endAt = i; break; }
    }
    assert(endAt === need, 'end fires once trailing silence reaches endSilenceMs');
    // 句中停顿（< 1.2s）不能把句子截断 —— 驾驶场景常见
    {
      const vs2 = sb.duplexNewVadState();
      sb.duplexVadFrame(vs2, 0.08, F, CFG);
      const paused = feed(vs2, 0.002, Math.floor(1200 / F));
      assert(paused.every(e => e === 'collect'), 'mid-sentence pause (1.2s) does not end segment');
      assert(sb.duplexVadFrame(vs2, 0.08, F, CFG) === 'collect', 'speech resumes in same segment');
    }
    // 续说合并窗口存在
    assert(CFG.endSilenceMs >= 1400, 'endSilenceMs generous enough for mid-sentence pauses');
    assert(CFG.mergeWaitMs > 0, 'merge window configured');
    assert(/pendingText/.test(src) && /armMergeFlush/.test(src), 'merge/pending continuation logic present');
    // 思考中可直接说话打断 + 打断入口（按钮/状态条）不依赖语音
    assert(CFG.thinkBargeMs > 0 && CFG.thinkBargeMs <= 800, 'thinkBargeMs configured');
    assert(/handleThinkingBarge/.test(src) && /cancelCurrentRun/.test(src), 'thinking barge-in implemented');
    assert(/stopActiveChat/.test(src), 'thinking barge cancels running turn via stopActiveChat');
    assert(/function interruptNow\b/.test(src) && /bar\.addEventListener\('click'/.test(src),
      'interrupt via button or tapping status bar');
    assert(/echoCancellation !== false/.test(src), 'only explicit false disables voice barge-in');
    assert(vs.phase === 'idle' && vs.totalMs === 0 && vs.silenceMs === 0, 'state resets after end');
  }

  // 过短噪声：丢弃
  {
    const vs = sb.duplexNewVadState();
    assert(sb.duplexVadFrame(vs, 0.08, F, CFG) === 'start', 'blip starts');
    let ev = '';
    for (let i = 0; i < Math.ceil(CFG.endSilenceMs / F) + 2 && (!ev || ev === 'collect'); i++) ev = sb.duplexVadFrame(vs, 0.002, F, CFG);
    assert(ev === 'discard', 'very short blip -> discard');
  }

  // 超长切句
  {
    const cfg = Object.assign({}, CFG, { maxSegmentMs: 500 });
    const vs = sb.duplexNewVadState();
    assert(sb.duplexVadFrame(vs, 0.08, F, cfg) === 'start', 'long speech starts');
    let ev = 'collect';
    for (let i = 0; i < 20 && ev === 'collect'; i++) ev = sb.duplexVadFrame(vs, 0.08, F, cfg);
    assert(ev === 'end', 'maxSegmentMs forces end');
  }

  // 短促噪声丢弃后抬高噪声底：同样的声音不再反复触发
  {
    const vs = sb.duplexNewVadState();
    assert(sb.duplexVadFrame(vs, 0.06, F, CFG) === 'start', 'short noise starts');
    let ev = '';
    for (let i = 0; i < Math.ceil(CFG.endSilenceMs / F) + 2 && (!ev || ev === 'collect'); i++) ev = sb.duplexVadFrame(vs, 0.002, F, CFG);
    assert(ev === 'discard', 'short noise discarded');
    assert(vs.noise >= 0.03, 'noise floor raised after discard');
    assert(sb.duplexVadFrame(vs, 0.03, F, CFG) === '', 'same-level noise no longer triggers');
  }

  // 静音中混入轻微环境噪声不误触发
  {
    const vs = sb.duplexNewVadState();
    const evs = feed(vs, 0.005, 30);
    assert(evs.every(e => e === ''), 'low ambient noise never starts speech');
  }
}

// ---------- D2b: duplexVoicingScore —— 「响」≠「人声」（咳嗽不打断） ----------
{
  const RATE = 16000;
  const F = 128;
  const N = 2048;
  function sine(freq, amp) {
    const a = new Float32Array(N);
    for (let i = 0; i < N; i++) a[i] = amp * Math.sin(2 * Math.PI * freq * i / RATE);
    return a;
  }
  function noise(amp, decay) {
    const a = new Float32Array(N);
    let s = 12345;
    for (let i = 0; i < N; i++) {
      s = (s * 1103515245 + 12345) & 0x7fffffff;
      const r = (s / 0x7fffffff) * 2 - 1;
      const env = decay ? Math.exp(-i / (N / 6)) : 1;
      a[i] = amp * r * env;
    }
    return a;
  }
  const v200 = sb.duplexVoicingScore(sine(180, 0.3), RATE);
  const v300 = sb.duplexVoicingScore(sine(300, 0.3), RATE);
  assert(v200 >= CFG.voicedMin && v200 > 0.6, 'voiced sine 180Hz scores high (' + v200.toFixed(3) + ')');
  assert(v300 >= CFG.voicedMin && v300 > 0.6, 'voiced sine 300Hz scores high (' + v300.toFixed(3) + ')');
  const nz = sb.duplexVoicingScore(noise(0.3, false), RATE);
  assert(nz < CFG.voicedMin, 'white noise scores below voicedMin (' + nz.toFixed(3) + ')');
  const cough = sb.duplexVoicingScore(noise(0.4, true), RATE);
  assert(cough < CFG.voicedMin, 'cough-like decaying burst scores below voicedMin (' + cough.toFixed(3) + ')');
  assert(sb.duplexVoicingScore(new Float32Array(N), RATE) === 0, 'silence scores 0');
  assert(sb.duplexVoicingScore(new Float32Array(N).fill(0.2), RATE) === 0, 'DC offset does not count as voice');
  assert(CFG.voicedMin > 0 && CFG.minVoicedMs > 0, 'voicing thresholds configured');

  // 结构：只有 voiced 帧才累计打断时长（播放期 / 思考期都是）
  assert(/bargeWindow\(bargeWin, voiced && rms > thresh, frameMs, cfg\)/.test(src),
    'speaking barge uses sliding window of speech-like loud frames');
  assert(/bargeWindow\(thinkWin, voiced && rms > thresh, frameMs, cfg\)/.test(src),
    'thinking barge uses sliding window too');
  assert(/duplexSpeechLike\(frame, captureRate, cfg\)/.test(src), 'onFrame gates on speech-like frames');
  assert(CFG.bargeWindowMs >= CFG.bargeMs * 1.5, 'barge needs sustained speech in a wider window');

  // VAD：够长但不像人声的段（咳嗽/关门）→ discard，不送识别
  {
    const vs = sb.duplexNewVadState();
    assert(sb.duplexVadFrame(vs, 0.08, F, CFG, false) === 'start', 'loud non-voiced frame starts');
    for (let i = 0; i < 12; i++) sb.duplexVadFrame(vs, 0.08, F, CFG, false);
    let done = '';
    for (let i = 0; i < Math.ceil(CFG.endSilenceMs / F) + 3; i++) {
      const e = sb.duplexVadFrame(vs, 0.002, F, CFG, false);
      if (e === 'end' || e === 'discard') { done = e; break; }
    }
    assert(done === 'discard', 'loud noise segment (never voiced) is discarded');
  }
  // 真人声（voiced=true）同样时长 → end
  {
    const vs = sb.duplexNewVadState();
    sb.duplexVadFrame(vs, 0.08, F, CFG, true);
    for (let i = 0; i < 12; i++) sb.duplexVadFrame(vs, 0.08, F, CFG, true);
    let done = '';
    for (let i = 0; i < Math.ceil(CFG.endSilenceMs / F) + 3; i++) {
      const e = sb.duplexVadFrame(vs, 0.002, F, CFG, false);
      if (e === 'end' || e === 'discard') { done = e; break; }
    }
    assert(done === 'end', 'voiced speech segment ends normally');
  }
  // 有长度但浊音不足（只有一帧）→ discard
  {
    const vs = sb.duplexNewVadState();
    sb.duplexVadFrame(vs, 0.08, F, CFG, true);
    for (let i = 0; i < 10; i++) sb.duplexVadFrame(vs, 0.08, F, CFG, false);
    let done = '';
    for (let i = 0; i < Math.ceil(CFG.endSilenceMs / F) + 3; i++) {
      const e = sb.duplexVadFrame(vs, 0.002, F, CFG, false);
      if (e === 'end' || e === 'discard') { done = e; break; }
    }
    assert(done === 'discard', 'segment with too little voicing is discarded');
  }
}

// ---------- D2c: duplexMidFrac / duplexSpeechLike —— 发动机轰鸣不算人声 ----------
{
  const RATE = 16000;
  const N = 2048;
  function harm(f0, nh, decay, amp) {
    const a = new Float32Array(N);
    let norm = 0;
    for (let k = 1; k <= nh; k++) norm += Math.pow(k, -decay);
    for (let i = 0; i < N; i++) {
      let s = 0;
      for (let k = 1; k <= nh; k++) s += Math.pow(k, -decay) * Math.sin(2 * Math.PI * f0 * k * i / RATE);
      a[i] = amp * s / norm;
    }
    return a;
  }
  function noise(amp, decay) {
    const a = new Float32Array(N);
    let s = 12345;
    for (let i = 0; i < N; i++) {
      s = (s * 1103515245 + 12345) & 0x7fffffff;
      const r = (s / 0x7fffffff) * 2 - 1;
      a[i] = amp * r * (decay ? Math.exp(-i / (N / 6)) : 1);
    }
    return a;
  }
  // 近似人声：180Hz 基频 + 谐波（共振峰区有能量）
  const speech = harm(180, 8, 0.8, 0.3);
  assert(sb.duplexVoicingScore(speech, RATE) >= CFG.voicedMin, 'speech-like: voiced');
  assert(sb.duplexMidFrac(speech, RATE) >= 0.3, 'speech-like: midFrac high (' + sb.duplexMidFrac(speech, RATE).toFixed(2) + ')');
  assert(sb.duplexSpeechLike(speech, RATE, CFG) === true, 'speech-like passes');
  // 发动机轰鸣：90Hz 谐波堆 —— 自相关很高（"像浊音"），但能量全在低频
  const engine = harm(90, 12, 1.0, 0.3);
  assert(sb.duplexVoicingScore(engine, RATE) >= CFG.voicedMin, 'engine rumble is periodic (voicing high)');
  assert(sb.duplexMidFrac(engine, RATE) < CFG.midFracMin,
    'engine rumble midFrac below gate (' + sb.duplexMidFrac(engine, RATE).toFixed(2) + ')');
  assert(sb.duplexSpeechLike(engine, RATE, CFG) === false, 'engine rumble rejected');
  assert(sb.duplexSpeechLike(harm(75, 12, 1.0, 0.3), RATE, CFG) === false, 'engine 75Hz rejected');
  // 咳嗽 / 白噪声 / 静音 / DC
  assert(sb.duplexSpeechLike(noise(0.4, true), RATE, CFG) === false, 'cough rejected');
  assert(sb.duplexSpeechLike(noise(0.3, false), RATE, CFG) === false, 'white noise rejected');
  assert(sb.duplexSpeechLike(new Float32Array(N), RATE, CFG) === false, 'silence rejected');
  assert(sb.duplexSpeechLike(new Float32Array(N).fill(0.2), RATE, CFG) === false, 'DC rejected');
  // 纯正弦（假麦克风/电流声）没有共振峰能量 → 不算人声
  const sine = new Float32Array(N);
  for (let i = 0; i < N; i++) sine[i] = 0.3 * Math.sin(2 * Math.PI * 180 * i / RATE);
  assert(sb.duplexSpeechLike(sine, RATE, CFG) === false, 'pure low sine rejected (no mid band)');

  // 稳态噪声（发动机）：录满 maxUnvoicedMs 仍无语音帧 → discard，不送识别
  {
    const F = 128;
    const vs = sb.duplexNewVadState();
    assert(sb.duplexVadFrame(vs, 0.12, F, CFG, false) === 'start', 'steady hum starts');
    let ev = 'collect';
    let steps = 0;
    for (; steps < Math.ceil(CFG.maxUnvoicedMs / F) + 3; steps++) {
      ev = sb.duplexVadFrame(vs, 0.12, F, CFG, false);
      if (ev === 'discard') break;
    }
    assert(ev === 'discard', 'steady non-speech noise discarded after maxUnvoicedMs');
    assert(vs.noise >= 0.06, 'noise floor raised after steady-noise discard');
  }
}

// ---------- D3: duplexTruncateForTts ----------
{
  const short = '你好世界';
  assert(sb.duplexTruncateForTts(short, 100) === short, 'short text unchanged');
  const long = '第一句话。第二句话。第三句话。';
  const cut = sb.duplexTruncateForTts(long, 12);
  assert(cut.endsWith('。'), 'truncates at sentence boundary');
  assert(cut.length <= 12, 'truncated length within limit');
  const noMark = 'a'.repeat(50);
  assert(sb.duplexTruncateForTts(noMark, 20).length === 20, 'no punctuation -> hard cut');
  assert(sb.duplexTruncateForTts('  hi  ', 10) === 'hi', 'trims whitespace');
  assert(sb.duplexTruncateForTts('x'.repeat(5000)).length <= CFG.ttsMaxChars, 'default cap applied');
}

// ---------- D4: duplexStatusLabel ----------
{
  ['listening', 'capturing', 'transcribing', 'thinking', 'speaking', 'waiting'].forEach(function (st) {
    const label = sb.duplexStatusLabel(st);
    assert(typeof label === 'string' && label.length > 0, 'status label for ' + st);
  });
  assert(sb.duplexStatusLabel('off') === '', 'off has empty label');
  assert(sb.duplexStatusLabel('speaking').indexOf('打断') >= 0, 'speaking label mentions interrupt');
}

// ---------- D5: 结构契约 ----------
{
  const HTML = fs.readFileSync(path.join(DIR, 'body.html'), 'utf8');
  const CSS = fs.readFileSync(path.join(DIR, '06e-voice-duplex.css'), 'utf8');
  const WS = fs.readFileSync(path.join(DIR, '04-ws-connect.js'), 'utf8');
  const CHAT = fs.readFileSync(path.join(DIR, '06-chat.js'), 'utf8');

  assert(/id="duplexBtn"/.test(HTML), 'body.html has #duplexBtn');
  assert(/id="duplexBtn"[^>]*hidden/.test(HTML), 'duplex button hidden until JS enables it');
  assert(HTML.indexOf('duplexBtn') < HTML.indexOf('id="send"'), 'duplex button sits before send button');
  assert(/\.duplex-bar\s*\{/.test(CSS), 'css defines .duplex-bar');
  assert(/\.duplex-bar__btn--interrupt/.test(CSS), 'css defines interrupt button');
  assert(/\.duplex-bar__viz\s*\{/.test(CSS), 'css defines duplex level meter');
  assert(/\.duplex-bar__sub\s*\{/.test(CSS), 'css defines duplex sub line');
  assert(/data-duplex-state="speaking"/.test(CSS), 'css covers speaking state');

  assert(/ca:run-finished/.test(WS), 'ws layer dispatches ca:run-finished');
  assert(/ca:run-started/.test(WS), 'ws layer dispatches ca:run-started');
  assert(/ca:run-finished/.test(CHAT), 'chat POST fallback dispatches ca:run-finished');
  assert(/addEventListener\('ca:run-finished'/.test(src), 'duplex listens to ca:run-finished');
  assert(/addEventListener\('ca:run-started'/.test(src), 'duplex listens to ca:run-started');

  assert(/\/api\/audio\/transcribe/.test(src), 'reuses /api/audio/transcribe');
  assert(/\/api\/tts/.test(src), 'reuses /api/tts');
  assert(/echoCancellation: true/.test(src), 'requests echoCancellation for barge-in');
  assert(/if \(!echoCancelled\)/.test(src), 'barge-in disabled without echoCancellation');
  assert(/typeof submitChatMessage === 'function'/.test(src), 'sends via submitChatMessage');
  assert(/__voiceDuplex/.test(src), 'exposes window.__voiceDuplex for automation');
  assert(/__setSaid/.test(src), 'exposes setSaid for automation');

  // 来源区分：输入框打字(origin=typed) 的轮次不归全双工管
  assert((src.match(/d\.origin === 'typed'/g) || []).length >= 3,
    'duplex ignores typed-origin run-started / text-delta / run-finished');
  assert(/window\.__chatSubmitOrigin = 'duplex'/.test(src), 'duplex marks its own submissions');
  assert(/__chatTurnOrigin/.test(WS) && /origin: \(window\.__chatTurnOrigin/.test(WS),
    'ws layer carries turn origin');
  assert(/__chatSubmitOrigin === 'duplex'/.test(CHAT) && /origin: .*submitOrigin/.test(CHAT),
    'chat submit records origin and dispatches it');
  // 全双工轮次要求后端口语化输出（voice_mode → VOICE_MODE_SUFFIX）
  assert(/function buildChatRequestBody\(requestSid, text, attachmentIds, origin\)/.test(CHAT),
    'buildChatRequestBody accepts origin');
  assert(/voice_mode: isVoice/.test(CHAT) && /buildChatRequestBody\(requestSid, text, attachmentIds, submitOrigin\)/.test(CHAT),
    'duplex turn sends voice_mode=true');
}

// ---------- D6: 候选打断——无意义的内容不该打断 agent ----------
{
  const M = sb.duplexIsMeaningful;
  assert(typeof M === 'function', 'duplexIsMeaningful exported');
  // 无意义 → false（忽略，继续干活）
  ['', '   ', '。', '？！', '嗯', '嗯嗯', '嗯嗯嗯', '啊', '啊哦', '咳咳', '哈哈', '嗯哼', '呃……', '哦'].forEach((t) => {
    assert(M(t) === false, 'meaningless: ' + JSON.stringify(t));
  });
  // 有意义 → true（真的打断）
  ['停', '停一下', '换个话题', '打开空调', '不要念了', '等一下', 'go back', '关'].forEach((t) => {
    assert(M(t) === true, 'meaningful: ' + JSON.stringify(t));
  });

  // 结构契约：先候选、后判定；无意义恢复、有意义才取消本轮
  assert(/bargeCand = \{ prev: 'speaking' \}/.test(src), 'speaking barge becomes a candidate first');
  assert(/bargeCand = \{ prev: 'thinking' \}/.test(src), 'thinking barge becomes a candidate first');
  assert(/function pausePlayback\(\)/.test(src) && /function resumePlayback\(\)/.test(src),
    'playback pause/resume for candidate barge');
  assert(/function resolveBargeCandidate\(text\)/.test(src), 'candidate resolved after ASR');
  assert(/function duplexIsMeaningful\(text\)/.test(src), 'meaningful gate called on ASR text');
  // handleSpeakingFrame 里不再立刻 stopSpeakingAudio（改成 pausePlayback）
  const hsf = src.slice(src.indexOf('function handleSpeakingFrame'), src.indexOf('function concatFrames'));
  assert(!/stopSpeakingAudio\(\)/.test(hsf), 'speaking barge no longer stops playback immediately');
  assert(/pausePlayback\(\)/.test(hsf), 'speaking barge pauses playback');
  // 取消本轮只发生在 resolveBargeCandidate 的有意义分支
  const thr = src.slice(src.indexOf('function handleThinkingBarge'), src.indexOf('function handleSpeakingFrame'));
  assert(!/cancelCurrentRun\(\)/.test(thr), 'thinking barge does not cancel before ASR');
  const rbc = src.slice(src.indexOf('function resolveBargeCandidate'), src.indexOf('function abandonBargeCandidateRestore'));
  assert(/if \(!duplexIsMeaningful\(text\)\)/.test(rbc) && /cancelCurrentRun\(\)/.test(rbc),
    'resolveBargeCandidate cancels only meaningful interruptions');
  // 短噪声被 discard 时也要恢复原状态
  assert(/if \(bargeCand\) \{[\s\S]{0,120}abandonBargeCandidateRestore\(candD\)/.test(src),
    'discarded candidate restores previous state');
  // 06g 支持 pause/resume
  const STTS = fs.readFileSync(path.join(DIR, '06g-stream-tts.js'), 'utf8');
  assert(/pause: pause/.test(STTS) && /resume: resume/.test(STTS), 'StreamTts exposes pause/resume');
}

// ---------- D7: 开关 CODEAGENT_VOICE_DUPLEX_ENABLED ----------
{
  const HTML = fs.readFileSync(path.join(DIR, 'body.html'), 'utf8');
  const ENVJS = fs.readFileSync(path.join(DIR, '11e-env-config.js'), 'utf8');
  assert(/id="duplexEnabledChk"/.test(HTML), 'body.html has #duplexEnabledChk toggle');
  assert(/CODEAGENT_VOICE_DUPLEX_ENABLED/.test(src), 'duplex reads CODEAGENT_VOICE_DUPLEX_ENABLED');
  assert(/setEnabled: setEnabled/.test(src) && /isEnabled: function/.test(src),
    'duplex exposes setEnabled/isEnabled');
  assert(/ca:duplex-enabled-changed/.test(src), 'duplex listens to ca:duplex-enabled-changed');
  assert(/CODEAGENT_VOICE_DUPLEX_ENABLED/.test(ENVJS), 'env config page reads/writes the flag');
  assert(/ca:duplex-enabled-changed/.test(ENVJS), 'env config page notifies duplex after save');
}

if (failed) {
  console.error('\n' + failed + ' test(s) failed');
  process.exit(1);
}
console.log('\nall voice-duplex tests passed');
