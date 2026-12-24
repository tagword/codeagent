// ── Token 用量更新（DeepSeek 精确计数） ─────────────────────────
let _tokenContextMax = 200000; // 默认 200k tokens
let _lastKnownPromptTokens = 0; // 末次有效分子，避免运行结束后被空 payload 清零

/** 从持久化/WS payload 取 API 分子（peak 优先于末轮 prompt_tokens） */
function pickContextUsageTokens(cu) {
  if (!cu || typeof cu !== 'object') return 0;
  var peak = Number(cu.peak_prompt_tokens) || 0;
  var pt = Number(cu.prompt_tokens) || 0;
  return Math.max(peak, pt);
}

function setTokenContextMax(maxTokens) {
  _tokenContextMax = maxTokens > 0 ? maxTokens : 200000;
}

function resetTokenUsageCache() {
  _lastKnownPromptTokens = 0;
}

/** 更新 token 用量指示器（仅 token 用量，不含费用）
 *  @param {number|Object} curOrUsage - {prompt_tokens, ...} 或 {total_tokens, ...}
 *  @param {number} [compactMinTokens] - 兼容旧格式的 min_tokens
 */
function updateTokenUsage(curOrUsage, compactMinTokens) {
  var el = document.getElementById('tokenUsage');
  if (!el) return;
  var segEls = el.querySelectorAll('.token-usage__seg');
  var pctEl = el.querySelector('.token-usage__pct');
  var curTokens = 0;
  var maxTokens = _tokenContextMax;
  if (typeof curOrUsage === 'object' && curOrUsage !== null) {
    var picked = pickContextUsageTokens(curOrUsage);
    if (picked > 0) {
      curTokens = picked;
    } else if (curOrUsage.total_tokens != null && Number(curOrUsage.total_tokens) > 0) {
      curTokens = Number(curOrUsage.total_tokens);
    }
    // 分母只用 compact 触发阈值；不用 context_limit（模型窗口）
    if (curOrUsage.compact_min_tokens != null && Number(curOrUsage.compact_min_tokens) > 0) {
      maxTokens = Number(curOrUsage.compact_min_tokens);
    }
  } else {
    curTokens = Math.round((curOrUsage || 0) / 4);
    if (compactMinTokens > 0) maxTokens = compactMinTokens;
  }
  if (curTokens <= 0) {
    // 无有效分子时不覆盖已有读数（运行结束后的空 WS/空 ctx 不应把指示器清零）
    if (_lastKnownPromptTokens > 0) return;
    el.style.display = 'inline-flex';
    for (var si = 0; si < segEls.length; si++) {
      segEls[si].classList.toggle('is-on', false);
    }
    if (pctEl) pctEl.textContent = '0%';
    el.setAttribute('aria-valuenow', '0');
    el.setAttribute('aria-valuetext', '0 / 5 档，0%');
    el.title = '上下文占用';
    el.classList.remove('is-warm', 'is-hot');
    return;
  }
  _lastKnownPromptTokens = curTokens;
  el.style.display = 'inline-flex';
  var pct = maxTokens > 0 ? Math.round(Math.min((curTokens / maxTokens) * 100, 100)) : 0;
  var filled = pct > 0 ? Math.min(5, Math.ceil((pct / 100) * 5)) : 0;
  for (var si = 0; si < segEls.length; si++) {
    segEls[si].classList.toggle('is-on', si < filled);
  }
  if (pctEl) pctEl.textContent = pct + '%';
  el.setAttribute('aria-valuenow', String(pct));
  el.setAttribute('aria-valuemax', '100');
  el.setAttribute('aria-valuetext', filled + ' / 5 档，' + pct + '%');
  var curLabel = curTokens >= 1000 ? (curTokens / 1000).toFixed(1) + 'k' : String(curTokens);
  var maxLabel = maxTokens >= 1000 ? (maxTokens / 1000).toFixed(0) + 'k' : String(maxTokens);
  el.title = '上下文 ' + curLabel + ' / ' + maxLabel + ' tokens（' + pct + '%）';
  el.classList.toggle('is-warm', pct >= 60 && pct < 85);
  el.classList.toggle('is-hot', pct >= 85);
}

/** 更新侧边栏费用汇总
 *  @param {Object} accUsage - accumulated_usage 对象（含 per_model, total_cost）
 */
function updateSidebarCost(accUsage) {
  var el = document.getElementById('sidebarCost');
  if (!el) return;
  var body = el.querySelector('.sidebar-cost__body');
  if (!accUsage || !accUsage.per_model) { el.style.display = 'none'; return; }
  el.style.display = '';
  var totalCost = typeof accUsage.total_cost === 'number' ? accUsage.total_cost : 0;
  var lines = [];
  for (var model in accUsage.per_model) {
    var md = accUsage.per_model[model];
    var tok = md.total_tokens || 0;
    var cost = typeof md.cost === 'number' ? md.cost : 0;
    if (typeof accUsage.total_cost !== 'number') totalCost += cost;
    var modelLabel = model.replace(/^deepseek-/, 'DS ');
    var tokStr = tok >= 1000 ? (tok / 1000).toFixed(1) + 'k' : String(tok);
    var costStr = cost < 0.01 ? '\u00A5' + cost.toFixed(4) : (cost < 1 ? '\u00A5' + cost.toFixed(3) : '\u00A5' + cost.toFixed(2));
    lines.push({ model: modelLabel, tokens: tokStr, cost: costStr });
  }
  var html = '<div class="cost__list">';
  for (var i = 0; i < lines.length; i++) {
    var l = lines[i];
    html += '<div class="cost__row"><span class="cost__model">' + l.model + '</span>'
      + '<span class="cost__tokens">' + l.tokens + '</span>'
      + '<span class="cost__amount">' + l.cost + '</span></div>';
  }
  if (lines.length > 1) {
    var totalStr = totalCost < 0.01 ? '\u00A5' + totalCost.toFixed(4) : (totalCost < 1 ? '\u00A5' + totalCost.toFixed(3) : '\u00A5' + totalCost.toFixed(2));
    html += '<div class="cost__row cost__row--total"><span class="cost__model">\u5408\u8BA1</span><span class="cost__tokens"></span><span class="cost__amount">' + totalStr + '</span></div>';
  }
  html += '</div>';
  if (body) body.innerHTML = html;
  else el.innerHTML = '<div class="sidebar-cost__title">\u8FD0\u884C\u8D39\u7528</div>' + html;
}

/** 从 DOM 中所有气泡内容重新估算 token 用量（WS/API 不可用时的 fallback）
 *  使用 DeepSeek 公式：中文 0.6 token/char，英文 0.3 token/char
 */
function recalcTokenUsageFromDom() {
  var totalTokens = 0;
  var bubbles = document.querySelectorAll('.bubble');
  bubbles.forEach(function (b) {
    var text = b.textContent || '';
    var cn = 0, en = 0;
    for (var i = 0; i < text.length; i++) {
      var code = text.charCodeAt(i);
      if ((code >= 0x4E00 && code <= 0x9FFF) ||
          (code >= 0x3400 && code <= 0x4DBF) ||
          (code >= 0x20000 && code <= 0x2A6DF)) {
        cn++;
      } else {
        en++;
      }
    }
    totalTokens += Math.round(cn * 0.6 + en * 0.3);
  });
  // 每条消息系统开销（role 标记等）
  totalTokens += bubbles.length * 4;
  updateTokenUsage({ total_tokens: totalTokens });
}

function connectWs() {
  if (wsReconnectTimer) { clearTimeout(wsReconnectTimer); wsReconnectTimer = null; }
  // 主动重建连接时，旧 socket 的 onclose 仍会异步触发并挂上 2s 重连定时器，
  // 导致「重连 → 再重连」风暴（实测切 project 后 10s 内重建 5 次）。
  // 先把旧 socket 的 onclose 摘掉，再 close。
  if (ws) {
    try { ws.onclose = null; } catch (e) {}
    try { ws.close(); } catch (e) {}
    ws = undefined;
  }
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  var wsTokQs = '';
  try {
    var wst = tryGetSS(STORAGE_KEYS.WS_TOKEN);
    if (wst) wsTokQs = '&webui_token=' + encodeURIComponent(wst);
  } catch (_) {}
  const sock = new WebSocket(
    proto + '//' + location.host +
    '/ws?session_id=' + encodeURIComponent(sessionId) +
    '&agent_id=' + encodeURIComponent(agentId) +
    '&project_id=' + encodeURIComponent(projectId || '') +
    wsTokQs
  );
  ws = sock;
  sock.onopen = () => {
    // WS 重连后从后端恢复正在运行中的会话状态（断连期间 run_started/run_finished 事件已丢失）
    if (typeof restoreRunningSessions === 'function') restoreRunningSessions();
  };
  sock.onmessage = (ev) => {
    try {
      const j = JSON.parse(ev.data);
      const handler = WS_HANDLERS[j.type];
      if (handler) { handler(j); return; }
      if (j.type === 'reply') handleWsReply(j);
    } catch (_) {}
  };
  sock.onclose = () => {
    // 只处理「当前」socket 的关闭：旧 socket 被 connectWs 主动关闭时不应触发重连
    if (sock !== ws) return;
    if (pauseWsReconnect) return;
    wsReconnectTimer = setTimeout(connectWs, 2000);
  };
}

// ---- WS message dispatcher (data-driven) -------------------------------

/** 派发表：j.type → handler。handler 必须容忍字段缺失；sessionId 匹配在主循环中已确认。 */
const WS_HANDLERS = {
  tool_start:   handleProgressEvent,
  tool_output:  handleProgressEvent,
  tool_end:     handleProgressEvent,
  chat_stop_requested: function (j) {
    // 停止提示的唯一出口：后端 api_chat_stop 广播此事件，
    // 前端 stopActiveChat 不再重复提示（否则出现两条相同提示）。
    if (j.session_id === sessionId) systemMsg('info', '⏳ 正在完成本轮回答…');
  },
  chat_cancelled: function (j) {
    if (j.session_id) setSessionRunning(j.session_id, false);
    if (j.session_id === sessionId) systemMsg('info', '✅ 已停止。');
    if (webuiSessionsEnabled) refreshSessionList().catch(function() {});
  },
  run_started: function (j) {
    if (j.session_id) setSessionRunning(j.session_id, true);
    if (webuiSessionsEnabled) refreshSessionList().catch(function() {});
    if (j.session_id === sessionId) {
      try { window.dispatchEvent(new CustomEvent('ca:run-started', {
        detail: { sessionId: j.session_id, origin: (window.__chatTurnOrigin || 'typed') }
      })); } catch (_) {}
    }
  },
  run_finished: function (j) {
    // 段数上限用完仍被 max_tool_rounds 截断 → 明确告知用户任务未完成
    // （此前是静默停止，用户体感「做着做着就断了，没有任何反馈」）
    if (j.session_id === sessionId && j.auto_continue_exhausted) {
      systemMsg('warn', '⚠️ 自动续跑已用尽分段上限，任务可能未完成。发送「继续」可接着做。');
    }
    if (j.session_id) {
      setSessionRunning(j.session_id, false);
      // 标记 completed（绿色），除非用户手动清除过
      var k = String(j.session_id);
      if (!_userClearedCompletedSids[k]) {
        chatCompletedBySid[k] = true;
        persistCompletedSessions();
        if (typeof applySessionCompletedState === 'function') applySessionCompletedState(k);
      }
    }
    if (webuiSessionsEnabled) refreshSessionList().catch(function() {});
    if (j.session_id === sessionId) {
      try {
        window.dispatchEvent(new CustomEvent('ca:run-finished', {
          detail: { sessionId: j.session_id, cancelled: !!j.cancelled,
                    stopped_reason: j.stopped_reason || '',
                    auto_continue_exhausted: !!j.auto_continue_exhausted,
                    origin: (window.__chatTurnOrigin || 'typed') }
        }));
      } catch (_) {}
    }
  },
  context_compact: handleWsContextCompact,
  context_usage:  handleWsContextUsage,
  text_delta:     handleWsTextDelta,
  text_done:      handleWsTextDone,
};

function handleWsContextCompact(j) {
  if (j.session_id !== sessionId) return;
  systemMsg('info', '上下文已压缩（compact）：丢弃 ' + (j.dropped_messages || 0)
    + ' 条历史消息，保留最近 ' + (j.kept_user_rounds || 0) + ' 轮。');
  if (j.prompt_tokens_after != null && Number(j.prompt_tokens_after) > 0) {
    updateTokenUsage({
      prompt_tokens: Number(j.prompt_tokens_after),
      compact_min_tokens: j.compact_min_tokens,
    });
  }
}

/** context_usage：统一入口（prompt_tokens 来自 LLM API，最精确） */
function handleWsContextUsage(j) {
  if (j.session_id && j.session_id !== sessionId) return;
  var cu = { compact_min_tokens: j.compact_min_tokens };
  var picked = pickContextUsageTokens(j);
  if (picked > 0) {
    cu.prompt_tokens = picked;
    if (j.peak_prompt_tokens != null && Number(j.peak_prompt_tokens) > 0) {
      cu.peak_prompt_tokens = Number(j.peak_prompt_tokens);
    }
  } else if (j.token_usage && typeof j.token_usage === 'object') {
    var tu = Object.assign({}, j.token_usage, { compact_min_tokens: j.compact_min_tokens });
    var tuPt = pickContextUsageTokens(tu) || Number(tu.total_tokens) || 0;
    if (tuPt > 0) updateTokenUsage(Object.assign({}, tu, { prompt_tokens: tuPt }));
    if (j.accumulated_usage && typeof updateSidebarCost === 'function') {
      updateSidebarCost(j.accumulated_usage);
    }
    return;
  } else {
    if (j.accumulated_usage && typeof updateSidebarCost === 'function') {
      updateSidebarCost(j.accumulated_usage);
    }
    return;
  }
  updateTokenUsage(cu);
  if (j.accumulated_usage && typeof updateSidebarCost === 'function') {
    updateSidebarCost(j.accumulated_usage);
  }
}

function handleWsTextDelta(j) {
  if (j.session_id !== sessionId) return;
  updateStreamBubbleText(j.text || '');
  if (typeof markLiveProgressSeen === 'function') markLiveProgressSeen(sessionId);
  // 流式朗读（06g）：把累计全文喂给朗读控制器，边生成边播报
  try {
    window.dispatchEvent(new CustomEvent('ca:text-delta', {
      detail: { sessionId: j.session_id, text: j.text || '',
                origin: (window.__chatTurnOrigin || 'typed') }
    }));
  } catch (_) {}
}

function handleWsTextDone(j) {
  if (j.session_id !== sessionId) return;
  var finalized = finalizeStreamBubble(j.text || '');
  if (!finalized) {
    var remainingText = '';
    if (typeof _streamUnconsumedSuffix === 'function') {
      remainingText = _streamUnconsumedSuffix(j.text || '');
    } else if (typeof _streamDeltaText === 'function') {
      remainingText = _streamDeltaText(j.text || '');
    }
    if (remainingText && typeof bubbleAgentWithSplitToolTrace === 'function') {
      bubbleAgentWithSplitToolTrace(remainingText, [], { at: Date.now(), skipScroll: true });
    }
  }
  if (typeof _advanceStreamConsumedLen === 'function') _advanceStreamConsumedLen(j.text || '');
  if (typeof syncLiveToolsFromToolTrace === 'function') syncLiveToolsFromToolTrace(j.tool_trace || []);
  // Remember this reply so the subsequent WS 'reply' event is deduped.
  if (typeof rememberLocalAgentReply === 'function') rememberLocalAgentReply(j.text || '');
  if (typeof markWsTextDone === 'function') markWsTextDone(sessionId);
  if (typeof markLiveProgressSeen === 'function') markLiveProgressSeen(sessionId);
  if (webuiSessionsEnabled) refreshSessionList().catch(function() {});
}

function handleWsReply(j) {
  if (isSessionRunning(sessionId)) return;
  const t = normReply(j.text);
  if (!t) return;
  // 15s 内已收到相同正文（streaming 'text_done' 已写过）→ 去重
  if (t === lastLocalAgentReplyNorm && (Date.now() - lastLocalAgentReplyAt) < 15000) return;
  if (typeof bubbleAgentWithSplitToolTrace === 'function') {
    bubbleAgentWithSplitToolTrace(j.text || '', j.tool_trace || [], { at: Date.now() });
  } else {
    bubble('agent', j.text || '', { at: Date.now(), toolTrace: j.tool_trace || [] });
  }
  if (webuiSessionsEnabled) refreshSessionList().catch(function() {});
}

function reconnectWsForSession() {
  resetTokenUsageCache();
  pauseWsReconnect = true;
  if (wsReconnectTimer) { clearTimeout(wsReconnectTimer); wsReconnectTimer = null; }
  if (ws) { try { ws.close(); } catch (e) {} ws = undefined; }
  pauseWsReconnect = false;
  connectWs();
}

// Optional WS connection, gated by /api/ui/flags.ws_enabled
try {
  fetch('/api/ui/flags?agent_id=' + encodeURIComponent(agentId)).then(async (r) => {
    if (!r.ok) return { ws_enabled: false };
    return await r.json();
  }).then(f => {
    if (f && f.ws_enabled === false) return;
    connectWs();
  }).catch(_ => {});
} catch (_) {}

// ── Compact 阈值输入框（tokens） ────────────────────────────
function initCompactMinInput() {
  var inp = document.getElementById('inpCompactMinBytes');
  if (!inp) return;
  // 加载当前值
  fetch('/api/ui/compact-config').then(r => r.json()).then(d => {
    if (d.compact_min_tokens > 0) {
      inp.value = d.compact_min_tokens;
      setTokenContextMax(d.compact_min_tokens);
    }
  }).catch(_ => {});
  // 变更时保存
  inp.addEventListener('change', function() {
    var val = parseInt(this.value, 10) || 0;
    setTokenContextMax(val);
    fetch('/api/ui/compact-config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ compact_min_tokens: val }),
      credentials: 'same-origin',
    }).catch(_ => {});
  });
}
// 页面加载完成后初始化
if (document.readyState === 'complete' || document.readyState === 'interactive') {
  setTimeout(initCompactMinInput, 500);
} else {
  document.addEventListener('DOMContentLoaded', function() { setTimeout(initCompactMinInput, 500); });
}
// 立即初始化 _tokenContextMax（不等 DOM，避免 restore 时用 200000 默认值）
fetch('/api/ui/compact-config').then(r => r.json()).then(d => {
  if (d.compact_min_tokens > 0) setTokenContextMax(d.compact_min_tokens);
}).catch(_ => {});
