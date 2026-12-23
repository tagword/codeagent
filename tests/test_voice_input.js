#!/usr/bin/env node
/**
 * 长按输入框语音输入（06d-voice-input.js）纯函数回归测试。
 * 从真实源文件加载（mock 浏览器环境），验证：
 *  P1: voiceResampleToInt16 —— 16k 直通 / 48k→16k 降采样长度与幅值 / 裁剪与量化
 *  P2: voiceInt16ToBase64 —— 小端 16bit 编码，可被服务端 base64 解出同样字节
 *  P3: voiceInsertTranscript —— 光标处插入、自动补空格、替换选区、触发 input 事件
 */
'use strict';
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const SRC = path.join('/home/u2/agent/codeagent/codeagent/web/static', '06d-voice-input.js');
const src = fs.readFileSync(SRC, 'utf8');

function makeSandbox() {
  const sandbox = {
    console,
    document: { getElementById: () => null },
    navigator: {},
    window: { addEventListener: () => {} },
    setTimeout, clearTimeout, Date, Math, JSON, Promise, String,
    Float32Array, Int16Array, Uint8Array,
    btoa, atob, Event: class { constructor(type) { this.type = type; } },
  };
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox, { filename: 'voice-input.js' });
  return sandbox;
}

let failed = 0;
function assert(cond, msg) {
  if (!cond) { console.error('FAIL: ' + msg); failed++; }
  else console.log('ok: ' + msg);
}

const sb = makeSandbox();

// ---------- P1: voiceResampleToInt16 ----------
{
  const same = sb.voiceResampleToInt16(new Float32Array([0, 0.5, -0.5, 1, -1]), 16000, 16000);
  assert(same.length === 5, 'same rate keeps length');
  assert(same[1] === 16384, '0.5 -> 16383/16384 (positive scale)');
  assert(same[2] === -16384, '-0.5 -> -16384 (negative scale 32768)');
  assert(same[3] === 32767, '1 clamps to 32767');
  assert(same[4] === -32768, '-1 clamps to -32768');
  assert(same[0] === 0, '0 -> 0');

  const loud = sb.voiceResampleToInt16(new Float32Array([3, -3]), 16000, 16000);
  assert(loud[0] === 32767 && loud[1] === -32768, 'out-of-range samples clamp');

  // 48k → 16k：长度 3 倍缩小，线性插值取到 1/3 处
  const ramp = new Float32Array(48);
  for (let i = 0; i < 48; i++) ramp[i] = i / 48;
  const down = sb.voiceResampleToInt16(ramp, 48000, 16000);
  assert(down.length === 16, '48k->16k length is 1/3');
  assert(down[1] > down[0] && down[15] > down[14], 'downsampled signal stays monotonic');

  assert(sb.voiceResampleToInt16(new Float32Array(0), 48000, 16000).length === 0, 'empty -> empty');
}

// ---------- P2: voiceInt16ToBase64 ----------
{
  const b64 = sb.voiceInt16ToBase64(new Int16Array([1, -1, 258]));
  const buf = Buffer.from(b64, 'base64');
  assert(buf.length === 6, 'base64 decodes to 2 bytes per sample');
  assert(buf[0] === 0x01 && buf[1] === 0x00, 'little endian 1 -> 01 00');
  assert(buf[2] === 0xff && buf[3] === 0xff, 'little endian -1 -> ff ff');
  assert(buf[4] === 0x02 && buf[5] === 0x01, 'little endian 258 -> 02 01');
  assert(sb.voiceInt16ToBase64(new Int16Array(0)) === '', 'empty samples -> empty string');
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
