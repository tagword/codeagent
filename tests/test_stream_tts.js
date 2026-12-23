#!/usr/bin/env node
/**
 * 流式朗读（06g-stream-tts.js）回归测试。
 * S1: streamTtsFindCut —— 句末切 / 流末尾等待 / 软边界切 / 超长硬切 / final 收尾
 * S2: StreamTts.create —— 分片按序合成播放、onStart/onChunk/onDone、stop 中断
 * S3: 契约 —— 04-ws-connect 派发 ca:text-delta、06e 接入 streamCtl、脚本排序 06g 在 06f 之后
 */
'use strict';
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const DIR = '/home/u2/agent/codeagent/codeagent/web/static';
const src = fs.readFileSync(path.join(DIR, '06g-stream-tts.js'), 'utf8');

function makeSandbox(extra) {
  const sb = Object.assign({
    console, Promise, setTimeout, clearTimeout, AbortController,
    document: { addEventListener: () => {}, removeEventListener: () => {} },
    window: {},
  }, extra || {});
  vm.createContext(sb);
  vm.runInContext(src, sb, { filename: '06g-stream-tts.js' });
  return sb;
}

let failed = 0;
function assert(cond, msg) {
  if (!cond) { console.error('FAIL: ' + msg); failed++; }
  else console.log('ok: ' + msg);
}
function tick(ms) { return new Promise((r) => setTimeout(r, ms || 0)); }

(async () => {
  const sb = makeSandbox();
  const cut = sb.streamTtsFindCut;

  // ---------- S1 ----------
  assert(cut('你好。', false, 160) === 0, 'S1a 句末标点在流末尾 → 等下一个 delta');
  assert(cut('你好。世界', false, 160) === 3, 'S1b 句末标点后还有内容 → 切在标点后');
  assert(cut('你好！？世界', false, 160) === 4, 'S1c 连串标点一并带走');
  assert(cut('hello. world', false, 160) === 6, 'S1d 英文句点+空白 → 切');
  assert(cut('3.14 是圆周率', false, 160) === 0, 'S1e 小数点不切');
  assert(cut('你好。', true, 160) === 3, 'S1f final 时剩余整体作一片');
  assert(cut('没有标点的一长串文字', true, 160) === 10, 'S1g final 无标点也返回全部');
  assert(cut('没有任何标点'.repeat(40), false, 160) > 0, 'S1h 超过 maxChunk 强制切');
  const softSrc = '甲乙丙丁，'.repeat(40);
  const softCut = cut(softSrc, false, 30);
  assert(softCut > 0 && softCut <= 30 && softSrc.charAt(softCut - 1) === '，', 'S1i 超长优先在软边界（逗号）切');
  assert(cut('', false, 160) === 0, 'S1j 空串返回 0');

  // ---------- S2 ----------
  const fetched = [];
  const played = [];
  let starts = 0, dones = 0, chunksSeen = [];
  class FakeAudio {
    constructor(url) { this.url = url; }
    play() {
      played.push(this.url);
      setTimeout(() => { if (this.onended) this.onended(); }, 0);
      return Promise.resolve();
    }
    pause() {}
  }
  const sb2 = makeSandbox({
    fetch: (url, init) => {
      const body = JSON.parse(init.body);
      fetched.push(body.text);
      return Promise.resolve({ ok: true, blob: () => Promise.resolve({ size: 8, text: body.text }) });
    },
    Audio: FakeAudio,
    URL: { createObjectURL: (b) => 'blob:' + b.text, revokeObjectURL: () => {} },
  });
  const donePromise = new Promise((resolve) => {
    const ctl = sb2.window.StreamTts.create({
      onStart: () => { starts++; },
      onChunk: (t, soFar) => { chunksSeen.push(t); },
      onDone: () => { dones++; resolve(); },
    });
    ctl.feed('第一句话说完了。');
    setTimeout(() => ctl.feed('第一句话说完了。第二句也在路上'), 5);
    setTimeout(() => ctl.finish(), 15);
  });
  await Promise.race([donePromise, tick(500)]);
  await tick(30);
  assert(starts === 1, 'S2a onStart 只回调一次');
  assert(dones === 1, 'S2b onDone 在全部播完后回调一次');
  assert(fetched.join('|') === '第一句话说完了。|第二句也在路上', 'S2c 分片按句切分并依次合成：' + fetched.join('|'));
  assert(played.length === 2, 'S2d 两片都播了');
  assert(chunksSeen.join('') === '第一句话说完了。第二句也在路上', 'S2e onChunk 累计文本正确');

  // S2f: stop 中断 → 不再播后续片、不触发 onDone
  let s2fDone = 0, s2fFetched = 0, s2fPlayed = 0;
  class SlowAudio {
    play() { s2fPlayed++; return new Promise(() => {}); }   // 永不结束
    pause() {}
  }
  const sb3 = makeSandbox({
    fetch: () => { s2fFetched++; return Promise.resolve({ ok: true, blob: () => Promise.resolve({ size: 8 }) }); },
    Audio: SlowAudio,
    URL: { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} },
  });
  const ctl3 = sb3.window.StreamTts.create({ onDone: () => { s2fDone++; } });
  ctl3.feed('第一句。第二句。');
  await tick(20);
  ctl3.stop();
  ctl3.feed('第三句。');
  ctl3.finish();
  await tick(30);
  assert(s2fDone === 0, 'S2f stop 后不再触发 onDone');
  assert(ctl3.pendingCount() >= 0, 'S2g pendingCount 可调用');

  // S2h: 后端 TTS 失败 → speechSynthesis 兜底
  const spoken = [];
  const sb4 = makeSandbox({
    fetch: () => Promise.resolve({ ok: false, status: 503 }),
    Audio: FakeAudio,
    URL: { createObjectURL: () => 'blob:y', revokeObjectURL: () => {} },
    SpeechSynthesisUtterance: function (t) { this.text = t; },
  });
  sb4.window.speechSynthesis = {
    speak: (u) => { spoken.push(u.text); setTimeout(() => { if (u.onend) u.onend(); }, 0); },
    cancel: () => {},
  };
  let s2hDone = 0;
  const ctl4 = sb4.window.StreamTts.create({ onDone: () => { s2hDone++; } });
  ctl4.feed('失败也要念出来。');
  ctl4.finish();
  await tick(50);
  assert(spoken.join('') === '失败也要念出来。', 'S2h TTS 失败回退 speechSynthesis');
  assert(s2hDone === 1, 'S2i 回退后仍回调 onDone');

  // ---------- S3 ----------
  const WS = fs.readFileSync(path.join(DIR, '04-ws-connect.js'), 'utf8');
  const DUP = fs.readFileSync(path.join(DIR, '06e-voice-duplex.js'), 'utf8');
  assert(/ca:text-delta/.test(WS) && /handleWsTextDelta/.test(WS), 'S3a 04-ws-connect 在 text_delta 时派发 ca:text-delta');
  assert(/ca:text-delta/.test(DUP) && /StreamTts\.create/.test(DUP), 'S3b 06e 监听 ca:text-delta 并用 StreamTts.create');
  assert(/streamCtl\.finish\(\)/.test(DUP), 'S3c 06e 在 run_finished 时 finish() 冲掉剩余文本');
  const files = fs.readdirSync(DIR).filter((f) => /^06.*\.js$/.test(f)).sort();
  assert(files.indexOf('06g-stream-tts.js') > files.indexOf('06f-auto-speak.js'), 'S3d 06g 在 06f 之后加载');

  if (failed) { console.error('\n' + failed + ' FAILURES'); process.exit(1); }
  console.log('\nALL STREAM TTS TESTS PASSED');
})();
