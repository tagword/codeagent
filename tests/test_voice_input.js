#!/usr/bin/env node
/**
 * 长按输入框语音输入（06d-voice-input.js）纯函数回归测试。
 * 从真实源文件加载（mock 浏览器环境），验证：
 *  P1: voiceResampleToInt16 —— 16k 直通 / 48k→16k 降采样长度与幅值 / 裁剪与量化
 *  P2: voiceInt16ToBase64 —— 小端 16bit 编码，可被服务端 base64 解出同样字节
 *  P3: voiceInsertTranscript —— 光标处插入、自动补空格、替换选区、触发 input 事件
 *  P4: 录音浮层辅助 —— 时长格式、电平映射、上滑取消判定、提示文案、触屏占位符
 *  P5: 结构契约 —— body.html 有麦克风按钮、CSS 有浮层/按钮态样式
 *  P6: 聚焦态（键盘已弹出）禁止长按语音
 *  P7: 识别完成后直接发送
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

// ---------- P4: recording overlay helpers ----------
{
  assert(sb.voiceFormatDuration(0) === '0:00', 'duration 0ms -> 0:00');
  assert(sb.voiceFormatDuration(999) === '0:00', 'duration <1s -> 0:00');
  assert(sb.voiceFormatDuration(1000) === '0:01', 'duration 1s -> 0:01');
  assert(sb.voiceFormatDuration(59000) === '0:59', 'duration 59s -> 0:59');
  assert(sb.voiceFormatDuration(60000) === '1:00', 'duration 60s -> 1:00');
  assert(sb.voiceFormatDuration(61000) === '1:01', 'duration 61s -> 1:01');
  assert(sb.voiceFormatDuration(-5) === '0:00', 'negative duration -> 0:00');

  assert(sb.voiceLevelFromRms(0) === 0, 'rms 0 -> level 0');
  assert(sb.voiceLevelFromRms(NaN) === 0, 'NaN rms -> level 0');
  assert(sb.voiceLevelFromRms(0.01) > 0 && sb.voiceLevelFromRms(0.01) < 1, 'quiet rms -> partial level');
  assert(sb.voiceLevelFromRms(0.05) > sb.voiceLevelFromRms(0.01), 'level grows with rms');
  assert(sb.voiceLevelFromRms(0.5) === 1, 'loud rms clamps to 1');
  assert(sb.voiceLevelFromRms(-0.2) === 0, 'negative rms clamps to 0');

  assert(sb.voiceShouldCancel(-64, 64) === true, 'slide up to threshold cancels');
  assert(sb.voiceShouldCancel(-90, 64) === true, 'slide past threshold cancels');
  assert(sb.voiceShouldCancel(-30, 64) === false, 'small upward move does not cancel');
  assert(sb.voiceShouldCancel(40, 64) === false, 'downward move does not cancel');
  assert(sb.voiceShouldCancel(-90, 0) === false, 'mouse (threshold 0) never cancels by slide');

  assert(sb.voiceHintText(true).indexOf('上滑取消') >= 0, 'touch hint mentions slide-up cancel');
  assert(sb.voiceHintText(false).indexOf('Esc') >= 0, 'desktop hint mentions Esc cancel');
  assert(sb.voicePlaceholder(true).indexOf('麦克风') >= 0, 'touch placeholder mentions mic');
  assert(sb.voicePlaceholder(false).indexOf('Enter') >= 0, 'desktop placeholder keeps Enter hint');
}

// ---------- P5: structure contract ----------
{
  const HTML = fs.readFileSync(path.join('/home/u2/agent/codeagent/codeagent/web/static', 'body.html'), 'utf8');
  const CSS = fs.readFileSync(path.join('/home/u2/agent/codeagent/codeagent/web/static', '06d-voice-input.css'), 'utf8');
  assert(/id="voiceBtn"/.test(HTML), 'body.html has mic button #voiceBtn');
  assert(/id="voiceBtn"[^>]*hidden/.test(HTML), 'mic button hidden until JS enables it');
  assert(/class="compose__tool-btn compose__voice-btn"/.test(HTML), 'mic button uses tool-btn styling');
  assert(HTML.indexOf('voiceBtn') < HTML.indexOf('id="send"'), 'mic button sits before send button');
  assert(/\.voice-panel\s*\{/.test(CSS), 'css defines .voice-panel overlay');
  assert(/\.voice-panel__bar\s*\{/.test(CSS), 'css defines waveform bars');
  assert(/\.voice-panel--cancel\s*\{/.test(CSS), 'css defines cancel state');
  assert(/\.voice-panel--transcribing\s*\.voice-panel__wave/.test(CSS), 'css hides wave while transcribing');
  assert(/data-voice-state="recording"/.test(CSS), 'css defines mic recording state');
  assert(/data-voice-state="transcribing"/.test(CSS), 'css defines mic transcribing state');
  assert(!/\.voice-input-bar/.test(CSS), 'legacy pill bar css removed');
  assert(!/\.voice-input-bar/.test(src), 'legacy pill bar js removed');
}

// ---------- P6: 聚焦态（键盘已弹出）不触发长按语音 ----------
{
  assert(sb.voiceHoldAllowed(true, false) === true, 'touch unfocused -> hold allowed');
  assert(sb.voiceHoldAllowed(true, true) === false, 'touch focused (keyboard up) -> hold disabled');
  assert(sb.voiceHoldAllowed(false, false) === true, 'mouse unfocused -> hold allowed');
  assert(sb.voiceHoldAllowed(false, true) === true, 'mouse focused -> hold still allowed');
  assert(/if \(!voiceHoldAllowed\(isTouch, wasFocused\)\) return;/.test(src),
    'beginPress skips arming hold timer when not allowed');
}

// ---------- P7: 识别后直接发送 ----------
{
  assert(/function voiceSendMessage\(\)/.test(src), 'voiceSendMessage helper exists');
  assert(/voiceInsertTranscript\(msg, text\);\s*\n\s*voiceSendMessage\(\);/.test(src),
    'transcribePcm sends right after inserting transcript');
  assert(/typeof submitChatMessage === 'function'/.test(src),
    'send reuses submitChatMessage when available');
  assert(/getElementById\('send'\)/.test(src), 'falls back to #send button click');
  assert(/document\.activeElement !== msg/.test(src), 'caret moved to end when textarea unfocused');
  assert(/audio_llm_id:/.test(src), 'transcribe request carries audio_llm_id (模型配置→语音识别)');
  assert(/getSelectedAudioModel/.test(src), 'reads the compose audio preset selector');
}

if (failed) {
  console.error(failed + ' assertion(s) failed');
  process.exit(1);
}
console.log('ALL VOICE INPUT JS TESTS PASSED');
