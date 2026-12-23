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
    // 尾静音 800ms / 128ms ≈ 7 帧
    let endAt = -1;
    for (let i = 0; i < 12; i++) {
      const e = sb.duplexVadFrame(vs, 0.002, F, CFG);
      if (e === 'end') { endAt = i; break; }
    }
    assert(endAt === 6, 'end fires once trailing silence reaches endSilenceMs');
    assert(vs.phase === 'idle' && vs.totalMs === 0 && vs.silenceMs === 0, 'state resets after end');
  }

  // 过短噪声：丢弃
  {
    const vs = sb.duplexNewVadState();
    assert(sb.duplexVadFrame(vs, 0.08, F, CFG) === 'start', 'blip starts');
    let ev = '';
    for (let i = 0; i < 12 && (!ev || ev === 'collect'); i++) ev = sb.duplexVadFrame(vs, 0.002, F, CFG);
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
    for (let i = 0; i < 12 && (!ev || ev === 'collect'); i++) ev = sb.duplexVadFrame(vs, 0.002, F, CFG);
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
}

if (failed) {
  console.error('\n' + failed + ' test(s) failed');
  process.exit(1);
}
console.log('\nall voice-duplex tests passed');
