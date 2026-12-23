/* 流式朗读（StreamTts）—— 边生成边播报（句级切片）。
 *
 * 背景：全双工此前要等整轮回答结束（run_finished）才把全文一次 POST /api/tts → 拿到整段 mp3 才出声，
 *       延迟 = 生成全文 + 全文合成。实际上 LLM 流式输出（WS text_delta）早就到了浏览器，可以
 *       「生成一句、合成一句、播一句」：首字出声延迟从数秒降到首句 TTS 时间（通常 < 1s）。
 *
 * 用法：
 *   var ctl = StreamTts.create({ onStart, onChunk, onDone, onError, maxChunk });
 *   ctl.feed(fullTextSoFar);   // 收到 text_delta（累计全文）就喂进来
 *   ctl.finish(finalText?);    // 本轮结束：冲掉剩余文本（不传则用最后一次 feed 的全文）
 *   ctl.pause() / ctl.resume() // 候选打断期间先暂停（识别后若无意义 → 接着播）
 *   ctl.stop();                // 打断 / 退出 / 新一轮
 *
 * 切句规则（streamTtsFindCut）：
 *   - 句末标点（。！？；!?; … 换行 / 英文句点后跟空白）→ 立刻切（末尾若正好是标点且后面暂无内容，等下一个 delta）
 *   - 无句末标点但缓冲超过 maxChunk → 退到最近的软边界（，,、：: 或空格），再不行硬切
 *   - finish 时剩余的文本整体作为最后一片
 *
 * 兜底：某一片 /api/tts 失败 → 这一片改用浏览器 speechSynthesis（不影响其它片）。
 */

var STREAM_TTS_SENT_END = '。！？；!?;…\n';
var STREAM_TTS_SOFT_END = '，,、：:';
var STREAM_TTS_DEFAULT_MAX_CHUNK = 160;
var STREAM_TTS_MAX_PREFETCH = 2;

function streamTtsIsSentenceEnd(text, i) {
  var c = text.charAt(i);
  if (STREAM_TTS_SENT_END.indexOf(c) >= 0) return true;
  if (c === '.') {
    var nxt = text.charAt(i + 1);
    return nxt === '' || nxt === ' ' || nxt === '\n' || nxt === '\t';
  }
  return false;
}

/**
 * 在缓冲文本里找一个切片长度；返回 0 表示「还不够，继续等」。
 * isFinal=true 时剩余文本全部作为一片（返回 buf.length 或 0）。
 */
function streamTtsFindCut(buf, isFinal, maxChunk) {
  var max = Number(maxChunk) > 0 ? Number(maxChunk) : STREAM_TTS_DEFAULT_MAX_CHUNK;
  var n = buf.length;
  if (!n) return 0;
  for (var i = 0; i < n; i++) {
    if (!streamTtsIsSentenceEnd(buf, i)) continue;
    var j = i + 1;
    // 连串标点（？！ / …… / ！？）一并带走
    while (j < n && STREAM_TTS_SENT_END.indexOf(buf.charAt(j)) >= 0) j++;
    // 标点落在流末尾：后一个 delta 可能接着标点/文字 → 先等；除非缓冲已经很长
    if (j < n || isFinal || n >= max) return j;
    return 0;
  }
  if (isFinal) return n;
  if (n <= max) return 0;
  var floor = Math.floor(max * 0.5);
  for (var k = max; k >= floor; k--) {
    var ch = buf.charAt(k - 1);
    if (STREAM_TTS_SOFT_END.indexOf(ch) >= 0 || ch === ' ' || ch === '\t') return k;
  }
  // 英文尽量退到单词边界
  for (var m = max; m >= floor; m--) {
    if (buf.charAt(m - 1) === ' ') return m;
  }
  return max;
}

function StreamTtsCreate(opts) {
  opts = opts || {};
  var maxChunk = Number(opts.maxChunk) > 0 ? Number(opts.maxChunk) : STREAM_TTS_DEFAULT_MAX_CHUNK;

  var chunks = [];        // { text, state, blob, promise, abort }
  var playIdx = 0;
  var consumed = 0;       // feed 进来的累计全文里已切成片的部分
  var lastFull = '';
  var lastChunkText = '';
  var finished = false;
  var stopped = false;
  var started = false;    // onStart 只回调一次
  var playing = false;
  var doneNotified = false;
  var currentAudio = null;
  var currentUrl = '';
  var spokenParts = [];
  var paused = false;
  var pauseWaiters = [];

  function plain(raw) {
    var t = String(raw || '');
    if (typeof plainTextForTts === 'function') t = plainTextForTts(t);
    else t = t.replace(/\s+/g, ' ').trim();
    return String(t || '').trim();
  }

  function textSettings() {
    try {
      if (typeof getTtsPlaybackSettings === 'function') return getTtsPlaybackSettings() || {};
    } catch (_) {}
    return {};
  }

  function pushChunk(raw) {
    var text = plain(raw);
    if (!text) return;
    if (text === lastChunkText) return;
    lastChunkText = text;
    chunks.push({ text: text, state: 'pending', blob: null, promise: null, abort: null });
  }

  function fetchChunk(item) {
    if (item.promise) return item.promise;
    item.state = 'fetching';
    var settings = textSettings();
    var ctl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
    item.abort = ctl;
    var init = {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({
        text: item.text,
        voice_id: settings.voice_id || undefined,
        model: settings.model || undefined
      })
    };
    if (ctl) init.signal = ctl.signal;
    item.promise = fetch('/api/tts', init).then(function (r) {
      if (!r.ok) throw new Error('tts ' + r.status);
      return r.blob();
    }).then(function (blob) {
      if (blob && blob.size === 0) throw new Error('tts empty');
      item.blob = blob;
      item.state = 'ready';
      return blob;
    }, function (err) {
      item.state = 'failed';
      throw err;
    });
    return item.promise;
  }

  function prefetch() {
    var count = 0;
    for (var i = playIdx; i < chunks.length && count < STREAM_TTS_MAX_PREFETCH; i++) {
      var it = chunks[i];
      if (it.state === 'pending') {
        fetchChunk(it).catch(function () {});
        count++;
      } else if (it.state === 'fetching' || it.state === 'ready') {
        count++;
      }
    }
  }

  function notifyStart() {
    if (started || stopped) return;
    started = true;
    try { if (opts.onStart) opts.onStart(); } catch (_) {}
  }

  function notifyChunk(item) {
    spokenParts.push(item.text);
    try { if (opts.onChunk) opts.onChunk(item.text, spokenParts.join('')); } catch (_) {}
  }

  function notifyDone() {
    if (doneNotified || stopped) return;
    doneNotified = true;
    try { if (opts.onDone) opts.onDone(); } catch (_) {}
  }

  function cleanupAudio() {
    if (currentAudio) {
      try { currentAudio.onended = null; currentAudio.onerror = null; currentAudio.pause(); } catch (_) {}
      currentAudio = null;
    }
    if (currentUrl) {
      try { URL.revokeObjectURL(currentUrl); } catch (_) {}
      currentUrl = '';
    }
  }

  function waitResume() {
    if (!paused) return Promise.resolve();
    return new Promise(function (res) { pauseWaiters.push(res); });
  }

  function pause() {
    if (stopped || paused) return;
    paused = true;
    if (currentAudio) { try { currentAudio.pause(); } catch (_) {} }
    if (window.speechSynthesis && window.speechSynthesis.pause) {
      try { window.speechSynthesis.pause(); } catch (_) {}
    }
  }

  function resume() {
    if (stopped || !paused) return;
    paused = false;
    if (currentAudio) {
      try {
        var p = currentAudio.play();
        if (p && typeof p.catch === 'function') p.catch(function () {});
      } catch (_) {}
    }
    if (window.speechSynthesis && window.speechSynthesis.resume) {
      try { window.speechSynthesis.resume(); } catch (_) {}
    }
    var ws = pauseWaiters; pauseWaiters = [];
    for (var i = 0; i < ws.length; i++) { try { ws[i](); } catch (_) {} }
  }

  function playBlob(blob) {
    if (!paused) return playBlobNow(blob);
    return waitResume().then(function () { if (stopped) return; return playBlobNow(blob); });
  }

  function playBlobNow(blob) {
    return new Promise(function (resolve) {
      cleanupAudio();
      var url = URL.createObjectURL(blob);
      currentUrl = url;
      var a = new Audio(url);
      currentAudio = a;
      var settled = false;
      function done() {
        if (settled) return;
        settled = true;
        if (currentAudio === a) cleanupAudio();
        resolve();
      }
      a.onended = done;
      a.onerror = done;
      var p;
      try { p = a.play(); } catch (_) { done(); return; }
      if (p && typeof p.then === 'function') {
        p.then(function () { notifyStart(); notifyChunkForAudio(a); }, function (err) {
          // 只有「自动播放被拦截」才等用户点击恢复；解码/网络失败直接跳过这一片
          if (!err || err.name !== 'NotAllowedError') { done(); return; }
          var resume = function () {
            try { document.removeEventListener('click', resume, true); } catch (_) {}
            try {
              var p2 = a.play();
              if (p2 && typeof p2.then === 'function') {
                p2.then(function () { notifyStart(); notifyChunkForAudio(a); }, done);
              } else { notifyStart(); }
            } catch (_) { done(); }
          };
          try { document.addEventListener('click', resume, true); } catch (_) { done(); }
        });
      } else {
        notifyStart();
        notifyChunkForAudio(a);
      }
    });
  }

  // 播放真正开始的那一刻回调 onChunk（记入「播报：…」副行）
  var _chunkSignaledFor = null;
  function notifyChunkForAudio(a) {
    var item = chunks[playIdx];
    if (!item || _chunkSignaledFor === item) return;
    _chunkSignaledFor = item;
    notifyChunk(item);
  }

  function speakWithBrowser(text) {
    return new Promise(function (resolve) {
      if (!window.speechSynthesis || typeof SpeechSynthesisUtterance === 'undefined') {
        resolve();
        return;
      }
      var settled = false;
      function finish() { if (settled) return; settled = true; resolve(); }
      var u = new SpeechSynthesisUtterance(text);
      u.lang = 'zh-CN';
      u.onend = finish;
      u.onerror = finish;
      try { window.speechSynthesis.speak(u); } catch (_) { finish(); }
    });
  }

  function playNext() {
    if (stopped || playing) return;
    if (playIdx >= chunks.length) {
      if (finished) notifyDone();
      return;
    }
    var item = chunks[playIdx];
    playing = true;
    prefetch();
    fetchChunk(item).then(function (blob) {
      if (stopped) { playing = false; return; }
      notifyStart();
      return playBlob(blob);
    }).catch(function () {
      if (stopped) { playing = false; return; }
      notifyStart();
      return speakWithBrowser(item.text);
    }).then(function () {
      playing = false;
      if (stopped) return;
      playIdx++;
      prefetch();
      playNext();
    });
  }

  function feed(fullText) {
    if (stopped) return;
    var t = String(fullText || '');
    // 流重启（新的一轮 / 工具调用后的新回答从 0 开始）→ 重新扫描
    if (t.length < consumed) consumed = 0;
    else if (consumed > 0 && lastFull && t.slice(0, consumed) !== lastFull.slice(0, consumed)) consumed = 0;
    lastFull = t;
    for (var guard = 0; guard < 1000; guard++) {
      var rest = t.slice(consumed);
      if (!rest) break;
      var cut = streamTtsFindCut(rest, false, maxChunk);
      if (cut <= 0) break;
      pushChunk(rest.slice(0, cut));
      consumed += cut;
    }
    prefetch();
    playNext();
  }

  function finish(finalText) {
    if (stopped) return;
    if (typeof finalText === 'string' && finalText.trim()) feed(finalText);
    var rest = lastFull.slice(consumed);
    if (rest.trim()) {
      pushChunk(rest);
      consumed = lastFull.length;
    }
    finished = true;
    prefetch();
    playNext();
    if (!chunks.length || playIdx >= chunks.length) notifyDone();
  }

  function stop() {
    if (stopped) return;
    stopped = true;
    var ws = pauseWaiters; pauseWaiters = [];
    for (var w = 0; w < ws.length; w++) { try { ws[w](); } catch (_) {} }
    for (var i = 0; i < chunks.length; i++) {
      var it = chunks[i];
      if (it.abort) { try { it.abort.abort(); } catch (_) {} }
    }
    cleanupAudio();
    if (window.speechSynthesis) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }
  }

  return {
    feed: feed,
    finish: finish,
    stop: stop,
    pause: pause,
    resume: resume,
    hasChunks: function () { return chunks.length > 0; },
    isDone: function () { return doneNotified; },
    pendingCount: function () { return Math.max(0, chunks.length - playIdx); }
  };
}

if (typeof window !== 'undefined') {
  window.StreamTts = { create: StreamTtsCreate };
}
