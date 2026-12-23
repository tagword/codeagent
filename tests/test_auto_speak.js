#!/usr/bin/env node
/**
 * 自动朗读（06f-auto-speak.js）契约 + 行为回归测试。
 * A1 开关：缺省关闭（打字→文字，语音→全双工），localStorage '1' 开启
 * A2 朗读目标：取最后一条带 _ttsRawText 的助手气泡
 * A3 触发：ca:run-finished 延迟播报；cancelled 不播；run-started 取消待播
 * A4 互斥：全双工运行时不自动朗读
 * A5 结构契约：body.html 复选框、03g 写入 col._ttsRawText、静态文件按名排序加载
 */
'use strict';
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const DIR = '/home/u2/agent/codeagent/codeagent/web/static';
const src = fs.readFileSync(path.join(DIR, '06f-auto-speak.js'), 'utf8');

let failed = 0;
function assert(cond, msg) {
  if (!cond) { console.error('FAIL: ' + msg); failed++; }
  else console.log('ok: ' + msg);
}

function makeSandbox(opts) {
  opts = opts || {};
  const store = Object.assign({}, opts.store || {});
  const timers = new Map();
  let timerSeq = 0;
  const winHandlers = {};
  const spoken = [];
  let stopped = 0;
  let duplexState = opts.duplexState || 'off';
  const cols = opts.cols || [];
  const chk = {
    checked: false,
    _handlers: {},
    addEventListener(ev, fn) { this._handlers[ev] = fn; },
  };
  const sandbox = {
    console,
    localStorage: {
      getItem: (k) => (k in store ? store[k] : null),
      setItem: (k, v) => { store[k] = String(v); },
    },
    document: {
      getElementById: (id) => (id === 'ttsAutoSpeakChk' ? chk : null),
      querySelectorAll: (sel) => (sel === '#log .msg-col' ? cols : []),
    },
    window: {
      addEventListener: (ev, fn) => { (winHandlers[ev] = winHandlers[ev] || []).push(fn); },
      __voiceDuplex: opts.noDuplex ? undefined : { getState: () => duplexState },
    },
    setTimeout: (fn, ms) => { const id = ++timerSeq; timers.set(id, { fn, ms }); return id; },
    clearTimeout: (id) => { timers.delete(id); },
    Date, Math, JSON, Promise, String, Number, Object, Array,
  };
  vm.createContext(sandbox);
  sandbox.toggleBubbleTts = (text, btn) => { spoken.push({ text, btn }); };
  sandbox.stopBubbleTtsPlayback = () => { stopped++; };
  sandbox.plainTextForTts = (t) => String(t || '').trim();
  vm.runInContext(src, sandbox, { filename: '06f-auto-speak.js' });
  return {
    sandbox, store, timers, winHandlers, spoken, chk, cols,
    fire: (ev, detail) => (winHandlers[ev] || []).forEach((fn) => fn({ detail })),
    flush: () => { timers.forEach((t) => t.fn()); timers.clear(); },
    getStopped: () => stopped,
    setDuplexState: (s) => { duplexState = s; },
  };
}

// ── A1 开关 ──
{
  const s = makeSandbox();
  assert(s.sandbox.isAutoSpeakEnabled() === false, 'A1 缺省关闭');
  assert(s.chk.checked === false, 'A1 复选框初始未勾选');
  s.chk.checked = true;
  s.chk._handlers.change();
  assert(s.store.oa_tts_auto_speak === '1', 'A1 勾选写入 localStorage');
  assert(s.sandbox.isAutoSpeakEnabled() === true, 'A1 开启后读取为 true');
  const s2 = makeSandbox({ store: { oa_tts_auto_speak: '0' } });
  assert(s2.chk.checked === false, 'A2 关闭态复选框不勾选');
}

// ── A2 目标：最后一条助手气泡 ──
{
  const b1 = {}, b2 = {};
  const s = makeSandbox({ store: { oa_tts_auto_speak: '1' }, cols: [
    { _ttsRawText: '第一条', _ttsBtn: b1 },
    { _ttsRawText: '第二条最终回复', _ttsBtn: b2 },
    {},
  ] });
  s.fire('ca:run-finished', { sessionId: 's1', cancelled: false });
  assert(s.timers.size === 1, 'A2 run-finished 安排延迟播报');
  s.flush();
  assert(s.spoken.length === 1 && s.spoken[0].text === '第二条最终回复' && s.spoken[0].btn === b2,
    'A2 播报最后一条助手回复并复用其按钮');
}

// ── A3 取消 / 中断 ──
{
  const b = {};
  const s = makeSandbox({ store: { oa_tts_auto_speak: '1' }, cols: [{ _ttsRawText: '回复', _ttsBtn: b }] });
  s.fire('ca:run-finished', { cancelled: true });
  s.flush();
  assert(s.spoken.length === 0, 'A3 cancelled 不播报');

  s.fire('ca:run-finished', { cancelled: false });
  s.fire('ca:run-started', {});
  s.flush();
  assert(s.spoken.length === 0, 'A3 run-started 取消待播');
  assert(s.getStopped() > 0, 'A3 run-started 停止当前朗读');
}

// ── A4 全双工互斥 ──
{
  const b = {};
  const s = makeSandbox({ store: { oa_tts_auto_speak: '1' }, cols: [{ _ttsRawText: '回复', _ttsBtn: b }], duplexState: 'listening' });
  s.fire('ca:run-finished', { cancelled: false });
  s.flush();
  assert(s.spoken.length === 0, 'A4 duplex 运行时自动朗读让位');
  s.setDuplexState('off');
  s.fire('ca:run-finished', { cancelled: false });
  s.flush();
  assert(s.spoken.length === 1, 'A4 duplex 退出后恢复自动朗读');
}

// ── A5 关闭开关时不播报 ──
{
  const b = {};
  const s = makeSandbox({ cols: [{ _ttsRawText: '回复', _ttsBtn: b }], store: { oa_tts_auto_speak: '0' } });
  s.fire('ca:run-finished', { cancelled: false });
  s.flush();
  assert(s.spoken.length === 0, 'A5 关闭后不自动朗读');
}

// ── A7 来源区分：打字(typed) 才走本模块；全双工(duplex) 一律让位 ──
{
  const b = {};
  const s = makeSandbox({ store: { oa_tts_auto_speak: '1' }, cols: [{ _ttsRawText: '回复', _ttsBtn: b }] });
  s.fire('ca:run-finished', { cancelled: false, origin: 'duplex' });
  s.flush();
  assert(s.spoken.length === 0, 'A7 origin=duplex 时自动朗读让位');
  s.fire('ca:run-finished', { cancelled: false, origin: 'typed' });
  s.flush();
  assert(s.spoken.length === 1, 'A7 origin=typed 且开关开启时自动朗读');
}

// ── A6 结构契约 ──
{
  const body = fs.readFileSync(path.join(DIR, 'body.html'), 'utf8');
  assert(/id="ttsAutoSpeakChk"/.test(body), 'A6 body.html 含自动朗读复选框');
  assert(body.indexOf('ttsAutoSpeakChk') > body.indexOf('id="composeStackTts"'), 'A6 复选框位于朗读面板内');
  const bubble = fs.readFileSync(path.join(DIR, '03g-bubble-tts.js'), 'utf8');
  assert(/col\._ttsRawText = rawText/.test(bubble) && /col\._ttsBtn = btn/.test(bubble),
    'A6 appendBubbleTtsBar 写入 col._ttsRawText / _ttsBtn');
  const names = fs.readdirSync(DIR).filter((f) => f.endsWith('.js')).sort();
  assert(names.indexOf('06f-auto-speak.js') > names.indexOf('06e-voice-duplex.js'),
    'A6 排序加载：06f 在 06e 之后（可用 duplexTruncateForTts）');
  assert(names.indexOf('06f-auto-speak.js') > names.indexOf('03g-bubble-tts.js'),
    'A6 排序加载：06f 在 03g 之后（可用 toggleBubbleTts）');
}

if (failed) { console.error('\n' + failed + ' FAILED'); process.exit(1); }
console.log('\nALL AUTO SPEAK TESTS PASSED');
