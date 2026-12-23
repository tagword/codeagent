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

if (failed) {
  console.error('\n' + failed + ' test(s) failed');
  process.exit(1);
}
console.log('\nall voice-duplex tests passed');
