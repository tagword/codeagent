#!/usr/bin/env node
/**
 * 声纹锁（06h-voice-lock.js）契约 + 行为回归测试。
 * L1 静态契约：body.html 控件、06e 在 transcribeAndSend 里校验、CSS 存在
 * L2 状态：未注册不可开启；注册后可开启并写 localStorage
 * L3 校验：match true/false / too_short / HTTP 500 一律 fail-closed
 */
'use strict';
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const DIR = '/home/u2/agent/codeagent/codeagent/web/static';
const src = fs.readFileSync(path.join(DIR, '06h-voice-lock.js'), 'utf8');
const duplexSrc = fs.readFileSync(path.join(DIR, '06e-voice-duplex.js'), 'utf8');
const html = fs.readFileSync(path.join(DIR, 'body.html'), 'utf8');

let failed = 0;
function assert(cond, msg) {
  if (!cond) { console.error('FAIL: ' + msg); failed++; }
  else console.log('ok: ' + msg);
}

function makeEl(id) {
  return {
    id, checked: false, disabled: false, hidden: false, textContent: '', _handlers: {},
    addEventListener(ev, fn) { this._handlers[ev] = fn; },
    click() { if (this._handlers.click) this._handlers.click(); },
  };
}

async function makeSandbox(opts) {
  opts = opts || {};
  const store = Object.assign({}, opts.store || {});
  const els = {
    voiceLockChk: makeEl('voiceLockChk'),
    voiceLockEnrollBtn: makeEl('voiceLockEnrollBtn'),
    voiceLockClearBtn: makeEl('voiceLockClearBtn'),
    voiceLockHint: makeEl('voiceLockHint'),
  };
  const calls = [];
  const fetchImpl = opts.fetch || (async (url, init) => {
    if (url === '/api/audio/voiceprint' && (!init || !init.method || init.method === 'GET')) {
      return { ok: true, json: async () => ({ available: true, enrolled: !!opts.enrolled, threshold: 0.42, updated_at: opts.updatedAt || null }) };
    }
    return { ok: true, json: async () => ({}) };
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
    atob: (x) => Buffer.from(x, 'base64').toString('binary'),
    btoa: (x) => Buffer.from(x, 'binary').toString('base64'),
    setTimeout, clearTimeout,
  };
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox, { filename: '06h-voice-lock.js' });
  await new Promise((r) => setTimeout(r, 0));
  return { sandbox, els, store, calls };
}

(async function main() {
  // L1 静态契约
  assert(/id="voiceLockChk"/.test(html), 'body.html 有声纹锁复选框');
  assert(/id="voiceLockEnrollBtn"/.test(html), 'body.html 有录制声纹按钮');
  assert(/id="voiceLockClearBtn"/.test(html), 'body.html 有清除声纹按钮');
  assert(/id="voiceLockHint"/.test(html), 'body.html 有提示文本');
  assert(fs.existsSync(path.join(DIR, '06h-voice-lock.css')), '06h-voice-lock.css 存在');
  const fsrc = duplexSrc.slice(duplexSrc.indexOf('async function transcribeAndSend'));
  assert(fsrc.indexOf('__voiceLock') > 0 && fsrc.indexOf('__voiceLock') < 800,
    '06e transcribeAndSend 开头先做声纹校验');
  assert(/setStatus\(state, why\)/.test(duplexSrc), '06e 不匹配时显示忽略原因');
  assert(!/\/api\/audio\/voiceprint\/verify[\s\S]{0,200}audio_llm_id/.test(src), '校验接口不混入 ASR 参数');

  // L2 未注册：不可开启
  {
    const { sandbox, els, store } = await makeSandbox({ enrolled: false, store: { oa_voiceprint_enabled: '1' } });
    assert(els.voiceLockChk.disabled === true, '未注册时复选框禁用');
    assert(sandbox.window.__voiceLock.isEnabled() === false, '未注册时 isEnabled=false');
    assert(/尚未注册/.test(els.voiceLockHint.textContent), '未注册提示');
    sandbox.window.__voiceLock.setEnabled(true);
    assert(sandbox.window.__voiceLock.isEnabled() === false, '未注册时 setEnabled 不生效');
    void store;
  }

  // L2b 已注册：可开启
  {
    const { sandbox, els, store } = await makeSandbox({ enrolled: true, updatedAt: '2026-12-24 20:01:00' });
    assert(els.voiceLockChk.disabled === false, '已注册时复选框可用');
    assert(els.voiceLockClearBtn.hidden === false, '已注册时显示清除按钮');
    assert(/已注册/.test(els.voiceLockHint.textContent), '已注册提示');
    sandbox.window.__voiceLock.setEnabled(true);
    assert(sandbox.window.__voiceLock.isEnabled() === true, '已注册后可开启');
    assert(store.oa_voiceprint_enabled === '1', '开启写 localStorage');
    sandbox.window.__voiceLock.setEnabled(false);
    assert(store.oa_voiceprint_enabled === '0', '关闭写 localStorage');
  }

  // L2c 已注册 + localStorage=1 → 启动即开启
  {
    const { sandbox } = await makeSandbox({ enrolled: true, store: { oa_voiceprint_enabled: '1' } });
    assert(sandbox.window.__voiceLock.isEnabled() === true, 'localStorage 记忆开启态');
  }

  // L3 校验各分支
  {
    let resp = { ok: true, json: async () => ({ match: true, score: 0.61 }) };
    const { sandbox } = await makeSandbox({ enrolled: true, fetch: async () => resp });
    const vl = sandbox.window.__voiceLock;
    let r = await vl.verifyPcm('AAAA');
    assert(r.ok === true && r.score === 0.61, 'match=true → ok');
    resp = { ok: true, json: async () => ({ match: false, score: 0.05, reason: 'mismatch' }) };
    r = await vl.verifyPcm('AAAA');
    assert(r.ok === false && r.reason === 'mismatch', 'match=false → 拒绝');
    resp = { ok: true, json: async () => ({ match: false, score: null, reason: 'too_short' }) };
    r = await vl.verifyPcm('AAAA');
    assert(r.ok === false && r.reason === 'too_short', 'too_short → 拒绝并带原因');
    resp = { ok: false, status: 500, json: async () => ({ detail: 'boom' }) };
    r = await vl.verifyPcm('AAAA');
    assert(r.ok === false && r.reason === 'error', 'HTTP 500 → fail-closed');
    const bad = await makeSandbox({ enrolled: true, fetch: async () => { throw new Error('net'); } });
    r = await bad.sandbox.window.__voiceLock.verifyPcm('AAAA');
    assert(r.ok === false && r.reason === 'error', '网络错误 → fail-closed');
    r = await vl.verifyPcm('');
    assert(r.ok === false && r.reason === 'empty', '空音频 → 拒绝');
  }

  // L4 一步识别 transcribe()（/api/audio/voiceprint/transcribe）
  {
    let resp = { ok: true, json: async () => ({ match: true, text: '今天天气不错', score: 0.9 }) };
    const { sandbox, calls } = await makeSandbox({ enrolled: true, fetch: async () => resp });
    const vl = sandbox.window.__voiceLock;
    let r = await vl.transcribe('AAAA', 'zh-CN');
    assert(r.ok === true && r.text === '今天天气不错', 'transcribe: match=true → 返回文本');
    const call = calls.filter((c) => c.url === '/api/audio/voiceprint/transcribe').pop();
    assert(!!call && JSON.parse(call.init.body).sample_rate === 16000, 'transcribe 调用合并接口并带 sample_rate');
    resp = { ok: true, json: async () => ({ match: false, text: '你好', score: 0.05, reason: 'mismatch' }) };
    r = await vl.transcribe('AAAA');
    assert(r.ok === false && r.reason === 'mismatch' && r.text === '', 'transcribe: 异人 → 拒绝且不返回文本');
    resp = { ok: true, json: async () => ({ match: false, score: null, reason: 'too_short' }) };
    r = await vl.transcribe('AAAA');
    assert(r.ok === false && r.reason === 'too_short', 'transcribe: too_short → 拒绝');
    resp = { ok: true, json: async () => ({ match: null, text: '', enrolled: false }) };
    r = await vl.transcribe('AAAA');
    assert(r.ok === false && r.reason === 'not_enrolled', 'transcribe: 未注册 → 拒绝');
    resp = { ok: false, status: 502, json: async () => ({ detail: 'asr down' }) };
    r = await vl.transcribe('AAAA');
    assert(r.ok === false && r.reason === 'error', 'transcribe: 502 → fail-closed');
    r = await vl.transcribe('');
    assert(r.ok === false && r.reason === 'empty', 'transcribe: 空音频 → 拒绝');
  }

  // L4b 声纹校验窗口：rolling verify audio 透传 + collecting 原因
  {
    const resp = { ok: true, json: async () => ({ match: false, score: 0.31, threshold: 0.35, reason: 'collecting' }) };
    const { sandbox, calls } = await makeSandbox({ enrolled: true, fetch: async () => resp });
    const vl = sandbox.window.__voiceLock;
    const r = await vl.transcribe('AAAA', 'zh-CN', 'BBBB');
    assert(r.ok === false && r.reason === 'collecting' && r.score === 0.31, 'transcribe: collecting 透传');
    const call = calls.filter((c) => c.url === '/api/audio/voiceprint/transcribe').pop();
    const sent = JSON.parse(call.init.body);
    assert(sent.verify_audio_base64 === 'BBBB', 'transcribe: 带 verify_audio_base64 窗口');
  }
  assert(/vpWindowPush\(int16\)/.test(duplexSrc) && /vpWindowB64\(/.test(duplexSrc), '06e 维护声纹滚动窗口');
  assert(/transcribeAndSend\(b64, recP, vpB64\)/.test(duplexSrc), '06e 把窗口音频传入识别');
  assert(/lockRes\.reason === 'collecting'/.test(duplexSrc), '06e 处理 collecting 提示');

  // L5 自动注册：未注册时边说话边攒，满 6 秒自动调 enroll（免按钮）
  {
    const pcm3s = new Int16Array(16000 * 3);
    const b64 = Buffer.from(pcm3s.buffer).toString('base64');
    const { sandbox, calls, els, store } = await makeSandbox({
      enrolled: false,
      fetch: async (url, init) => {
        if (url === '/api/audio/voiceprint/enroll' && init && init.method === 'POST') {
          return { ok: true, json: async () => ({ available: true, enrolled: true, provider: 'volc', threshold: 0.5, updated_at: '2026-12-24 21:00:00' }) };
        }
        return { ok: true, json: async () => ({ available: true, enrolled: false, threshold: 0.5 }) };
      }
    });
    const vl = sandbox.window.__voiceLock;
    vl.feedUtterance(b64);
    await new Promise((r) => setTimeout(r, 0));
    assert(calls.filter((c) => c.url === '/api/audio/voiceprint/enroll').length === 0, '自动注册：3 秒还不够，不提交');
    assert(/已收集 3\.0s/.test(els.voiceLockHint.textContent), '自动注册：提示已收集时长');
    vl.feedUtterance(b64);
    await new Promise((r) => setTimeout(r, 0));
    const enr = calls.filter((c) => c.url === '/api/audio/voiceprint/enroll' && c.init.method === 'POST');
    assert(enr.length === 1, '自动注册：攒够 6 秒自动提交 enroll');
    const body = JSON.parse(enr[0].init.body);
    const sent = Buffer.from(body.audio_base64, 'base64').length / 2 / 16000;
    assert(Math.abs(sent - 6) < 0.05 && body.sample_rate === 16000, '自动注册：提交 6 秒 16k PCM');
    assert(vl.status().enrolled === true && vl.isEnabled() === true, '自动注册成功后自动开启声纹锁');
    assert(store.oa_voiceprint_enabled === '1', '自动注册成功后写 localStorage');
    assert(/自动注册声纹并开启/.test(els.voiceLockHint.textContent), '自动注册成功提示');
    vl.feedUtterance(b64);
    await new Promise((r) => setTimeout(r, 0));
    assert(calls.filter((c) => c.url === '/api/audio/voiceprint/enroll' && c.init.method === 'POST').length === 1, '已注册后不再自动提交');
  }
  // L5b 06e 在识别出有效文本后喂给声纹锁
  assert(/__voiceLock\.feedUtterance\(audioBase64\)/.test(duplexSrc), '06e 识别出文本后调用 feedUtterance');

  // L1b 06e 在声纹锁开启时走合并接口
  assert(/__voiceLock\.transcribe\(/.test(duplexSrc), '06e 声纹锁路径调用 window.__voiceLock.transcribe');

  if (failed) { console.error('\n' + failed + ' failed'); process.exit(1); }
  console.log('\nALL PASSED');
})();
