#!/usr/bin/env node
/**
 * 说话录音本地保存（06i-voice-record.js）契约 + 行为回归测试。
 */
'use strict';
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const DIR = '/home/u2/agent/codeagent/codeagent/web/static';
const src = fs.readFileSync(path.join(DIR, '06i-voice-record.js'), 'utf8');
const duplexSrc = fs.readFileSync(path.join(DIR, '06e-voice-duplex.js'), 'utf8');
const inputSrc = fs.readFileSync(path.join(DIR, '06d-voice-input.js'), 'utf8');
const html = fs.readFileSync(path.join(DIR, 'body.html'), 'utf8');

let failed = 0;
function assert(cond, msg) {
  if (!cond) { console.error('FAIL: ' + msg); failed++; }
  else console.log('ok: ' + msg);
}

function makeEl(id) {
  return {
    id, checked: false, textContent: '', _handlers: {},
    addEventListener(ev, fn) { this._handlers[ev] = fn; },
    trigger(ev) { if (this._handlers[ev]) this._handlers[ev](); }
  };
}

async function makeSandbox(opts) {
  opts = opts || {};
  const store = Object.assign({}, opts.store || {});
  const els = { voiceRecordChk: makeEl('voiceRecordChk'), voiceRecordHint: makeEl('voiceRecordHint') };
  const calls = [];
  const fetchImpl = opts.fetch || (async (url, init) => {
    if (url === '/api/audio/record' && (!init || !init.method || init.method === 'GET')) {
      return { ok: true, json: async () => ({ dir: '/home/u2/.codeagent/recordings', today_count: 2 }) };
    }
    if (url === '/api/audio/record' && init.method === 'POST') {
      return { ok: true, json: async () => ({ id: '2026-12-24/211122-333', file: '/x.wav', duration_ms: 1200, ts: 't' }) };
    }
    return { ok: true, json: async () => ({ ok: true }) };
  });
  const sandbox = {
    console, localStorage: {
      getItem: (k) => (k in store ? store[k] : null),
      setItem: (k, v) => { store[k] = String(v); },
    },
    document: { getElementById: (id) => els[id] || null },
    fetch: (url, init) => { calls.push({ url, init }); return fetchImpl(url, init); },
    window: {},
    Date, Math, JSON, Promise, String, Number, Object, Array,
  };
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox, { filename: '06i-voice-record.js' });
  await new Promise((r) => setTimeout(r, 0));
  return { sandbox, els, store, calls };
}

(async function main() {
  // L1 静态契约
  assert(/id="voiceRecordChk"/.test(html), 'body.html 有录音保存开关');
  assert(/id="voiceRecordHint"/.test(html), 'body.html 有录音保存提示');
  assert(/__voiceRecord\.save\(/.test(duplexSrc), '06e 全双工上报录音');
  assert(/__voiceRecord\.save\(/.test(inputSrc), '06d 长按语音上报录音');
  assert(/__voiceRecord\.attachText\(/.test(duplexSrc) && /__voiceRecord\.attachText\(/.test(inputSrc), '06e/06d 补写识别文本');

  // L2 默认关闭：save 不请求
  {
    const { sandbox, calls, els } = await makeSandbox();
    assert(sandbox.window.__voiceRecord.isEnabled() === false, '默认关闭');
    assert(els.voiceRecordChk.checked === false, '复选框默认不勾');
    assert(sandbox.window.__voiceRecord.save('AAAA') === null, '关闭时 save 直接返回 null');
    assert(calls.filter((c) => c.url === '/api/audio/record' && c.init.method === 'POST').length === 0, '关闭时不发 POST');
    assert(/关闭/.test(els.voiceRecordHint.textContent), '关闭提示');
  }

  // L3 勾选开启：写 localStorage + 上报
  {
    const { sandbox, calls, els, store } = await makeSandbox();
    els.voiceRecordChk.checked = true;
    els.voiceRecordChk.trigger('change');
    assert(sandbox.window.__voiceRecord.isEnabled() === true, '勾选后开启');
    assert(store.oa_save_voice_audio === '1', '开启写 localStorage');
    assert(/开启/.test(els.voiceRecordHint.textContent) && /2/.test(els.voiceRecordHint.textContent), '提示含今日段数');
    const id = await sandbox.window.__voiceRecord.save('AAAA', 16000);
    assert(id === '2026-12-24/211122-333', 'save 返回录音 id');
    const post = calls.filter((c) => c.url === '/api/audio/record' && c.init.method === 'POST').pop();
    assert(!!post && JSON.parse(post.init.body).sample_rate === 16000, 'save POST 带 sample_rate');
    sandbox.window.__voiceRecord.attachText(id, '今天天气不错');
    const tpost = calls.filter((c) => c.url === '/api/audio/record-text').pop();
    assert(!!tpost && JSON.parse(tpost.init.body).text === '今天天气不错', 'attachText POST 识别文本');
    // 本地记忆：新页面保持开启
    const again = await makeSandbox({ store: { oa_save_voice_audio: '1' } });
    assert(again.sandbox.window.__voiceRecord.isEnabled() === true && again.els.voiceRecordChk.checked === true, 'localStorage 记忆开启态');
    // 关闭后不再上报
    els.voiceRecordChk.checked = false;
    els.voiceRecordChk.trigger('change');
    assert(sandbox.window.__voiceRecord.save('AAAA') === null, '关闭后 save 返回 null');
    assert(store.oa_save_voice_audio === '0', '关闭写 localStorage');
  }

  if (failed) { console.error('\n' + failed + ' failed'); process.exit(1); }
  console.log('\nALL PASSED');
})();
