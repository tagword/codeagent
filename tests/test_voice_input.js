#!/usr/bin/env node
/**
 * 长按输入框语音输入（06d-voice-input.js）纯函数回归测试。
 * 从真实源文件加载（mock 浏览器环境），验证：
 *  P1: voicePickMime 按候选顺序挑选受支持的 mime，无支持时返回 ''
 *  P2: voiceExtForMime 映射音频扩展名（m4a 必须不是 mp4，否则服务端 mime 猜成 video）
 *  P3: voiceInsertTranscript 在光标处插入、自动补空格、替换选区、触发 input 事件
 */
'use strict';
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const SRC = path.join('/home/u2/agent/codeagent/codeagent/web/static', '06d-voice-input.js');
const src = fs.readFileSync(SRC, 'utf8');

function makeSandbox(mediaRecorderMock) {
  const sandbox = {
    console,
    document: { getElementById: () => null },
    navigator: {},
    window: { addEventListener: () => {} },
    setTimeout, clearTimeout, Date, Math, JSON, Promise,
    Event: class { constructor(type) { this.type = type; } },
  };
  if (mediaRecorderMock) sandbox.MediaRecorder = mediaRecorderMock;
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox, { filename: 'voice-input.js' });
  return sandbox;
}

let failed = 0;
function assert(cond, msg) {
  if (!cond) { console.error('FAIL: ' + msg); failed++; }
  else console.log('ok: ' + msg);
}

// ---------- P1: voicePickMime ----------
{
  const sb = makeSandbox({ isTypeSupported: (m) => m === 'audio/webm' });
  assert(sb.voicePickMime() === 'audio/webm', 'picks first supported candidate in order');

  const sb2 = makeSandbox({ isTypeSupported: () => false });
  assert(sb2.voicePickMime() === '', 'returns empty string when nothing supported');

  const sb3 = makeSandbox(null);
  assert(sb3.voicePickMime() === '', 'returns empty string without MediaRecorder');
}

// ---------- P2: voiceExtForMime ----------
{
  const sb = makeSandbox(null);
  assert(sb.voiceExtForMime('audio/webm;codecs=opus') === 'webm', 'webm -> webm');
  assert(sb.voiceExtForMime('audio/mp4') === 'm4a', 'audio/mp4 -> m4a (not mp4)');
  assert(sb.voiceExtForMime('audio/ogg;codecs=opus') === 'ogg', 'ogg -> ogg');
  assert(sb.voiceExtForMime('audio/mpeg') === 'mp3', 'mpeg -> mp3');
  assert(sb.voiceExtForMime('') === 'webm', 'empty -> webm fallback');
}

// ---------- P3: voiceInsertTranscript ----------
function fakeTextarea(value, start, end) {
  return {
    value,
    selectionStart: start,
    selectionEnd: end === undefined ? start : end,
    events: [],
    dispatchEvent(ev) { this.events.push(ev.type); },
  };
}
{
  const sb = makeSandbox(null);

  const empty = fakeTextarea('', 0);
  sb.voiceInsertTranscript(empty, '你好');
  assert(empty.value === '你好', 'inserts into empty textarea');
  assert(empty.selectionStart === 2, 'caret moves to end of inserted text');
  assert(empty.events.indexOf('input') >= 0, 'dispatches input event');

  const tail = fakeTextarea('hello', 5);
  sb.voiceInsertTranscript(tail, 'world');
  assert(tail.value === 'hello world', 'adds space separator when needed');

  const sp = fakeTextarea('hello ', 6);
  sb.voiceInsertTranscript(sp, 'world');
  assert(sp.value === 'hello world', 'does not double space when already separated');

  const mid = fakeTextarea('ab cd', 2);
  sb.voiceInsertTranscript(mid, 'XY');
  assert(mid.value === 'ab XY cd', 'inserts at caret position');
  assert(mid.selectionStart === 5, 'caret after inserted text in the middle');

  const sel = fakeTextarea('hello old world', 6, 9);
  sb.voiceInsertTranscript(sel, 'new');
  assert(sel.value === 'hello new world', 'replaces selected range');

  const blank = fakeTextarea('keep', 4);
  sb.voiceInsertTranscript(blank, '   ');
  assert(blank.value === 'keep', 'ignores blank transcript');
}

if (failed) {
  console.error(failed + ' assertion(s) failed');
  process.exit(1);
}
console.log('ALL VOICE INPUT JS TESTS PASSED');
