"""会话级调用引擎（session → session 的消息 + 结构化结果）。

语义对齐 ``call_agent``，但目标是**同一 agent 的另一个会话**
``(project_id, session_id)``：复用目标会话历史，在目标会话自己的
``run_chat_turn`` 里跑（→ running 状态 / WS 流式 / 可停止 / 压缩持久化
全部沿用），并返回结构化结果：

    status = done | error | timeout | cancelled | busy | rejected
    reply / error / tools_used / rounds / usage / duration_ms / incomplete / call_id

取回结果的三种方式：
1. ``call_session(wait_seconds=N)`` 同步等待，返回时带完整结果；
2. 超时后拿 ``call_id`` → ``get_status(call_id, wait_seconds=N)`` 续等 / 取回；
3. ``session_status(project_id, session_id)`` 看目标是否在跑 + 实时进度。

关键实现点（见 docs/session-messaging.md §7）：
- 嵌套 turn 的 context 隔离：子任务用 ``contextvars.copy_context()``
  建独立 context —— ``run_chat_turn`` 的 finally 会 ``set(None)`` 清空
  workspace / llm session / episodic，不清隔离就会污染外层调用方；
- 防环：``session_call_chain`` ContextVar + 自调用拒绝 + ``MAX_DEPTH``；
- 超时 keep 不能用 ``asyncio.wait_for``（会取消内层 task），用
  ``asyncio.wait({task}, timeout=...)``；
- 外层被停止 → 级联停止内层（设 cancel event，兜底 task.cancel()）。
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import re
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from codeagent.runtime.session_scope import UNASSIGNED, normalize_session_project_id
from seed.core.agent_context import (
    get_session_call_chain,
    set_session_call_chain,
)

logger = logging.getLogger(__name__)

# ── 预算 / 校验常量 ──
MAX_REPLY_CHARS = 8000
MAX_MESSAGE_CHARS = 8000
DEFAULT_WAIT_SECONDS = 60
MAX_WAIT_SECONDS = 600
DEFAULT_TOOL_ROUNDS = 12
MAX_TOOL_ROUNDS_LIMIT = 32
MAX_DEPTH = 2                 # 允许 A→B→C，禁止再往下
MAX_CONCURRENT_PER_AGENT = 2  # 每 agent 同时 running 的 session call 上限
MAX_STORED_RECORDS = 200      # 已完成调用记录保留条数（内存 LRU）
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")
MAX_IDEMPOTENCY_KEY_CHARS = 128
MAX_TRACE_LINES = 300         # 每次调用最多记录多少条 trace 事件
CONTRACT_MODES = ("default", "none")
CONTRACT_FIELDS = ("files_changed", "verified", "artifacts", "unfinished")
CONTRACT_BLOCK = (
    "\n\n[结果契约] 回复的最后必须附一个 ```json 代码块，恰好包含这四个字段：\n"
    '{"files_changed": ["改动/新建的文件路径"], "verified": true, '
    '"artifacts": ["产物路径（日志/截图/报告）"], "unfinished": ["未完成事项"]}\n'
    "verified 是 boolean（是否已自测/验收通过）；没有的内容给空数组 / false；"
    "字段缺失会被判为契约不满足。\n"
)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL)


@dataclass
class CallRecord:
    """一次 session_message 调用的状态与结果（进程内）。"""

    call_id: str
    agent_id: str
    caller_pid: str
    caller_sid: str
    caller_title: str = ""
    target_pid: str = ""
    target_sid: str = ""
    target_title: str = ""
    status: str = "running"
    reply: str = ""
    truncated: bool = False
    error: str = ""
    tools_used: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    rounds: int = 0
    incomplete: bool = False
    duration_ms: int = 0
    cancel_reason: str = ""
    created_at: str = ""
    target_mkey: str = ""
    progress: dict[str, Any] = field(default_factory=dict)
    idempotency_key: str = ""
    contract: str = ""
    structured: dict[str, Any] | None = None
    contract_ok: bool = False
    contract_error: str = ""
    idempotent_replay: bool = False
    trace_lines: int = 0
    task: asyncio.Task | None = None
    done_event: asyncio.Event | None = None


SESSION_CALLS: OrderedDict[str, CallRecord] = OrderedDict()
ACTIVE_CALLS_BY_TARGET: dict[str, str] = {}
IDEMPOTENCY_INDEX: dict[tuple[str, str], str] = {}


# ── 小工具 ─────────────────────────────────────────────


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _memkey(agent_id: str, session_id: str, project_id: str) -> str:
    from seed.core._session_cache import _memkey as _mk

    return _mk(agent_id, session_id, project_id or "")


def _is_running(mkey: str) -> bool:
    try:
        from codeagent.server import _running_contains

        return bool(_running_contains(mkey))
    except Exception:
        return False


def _get_cancel_event(mkey: str):
    try:
        from codeagent.server import ACTIVE_CHAT_CANCELS

        return ACTIVE_CHAT_CANCELS.get(mkey)
    except Exception:
        return None


def _int_clamp(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(n, hi))


def reset_session_calls() -> None:
    """测试辅助：清空进程内调用登记。"""
    SESSION_CALLS.clear()
    ACTIVE_CALLS_BY_TARGET.clear()
    IDEMPOTENCY_INDEX.clear()


# ── 会话定位 ───────────────────────────────────────────


def _project_exists(agent_id: str, pid: str) -> bool:
    if not pid:
        return True  # 未分类永远存在
    try:
        from seed.core.proj_reg import get_project

        return get_project(agent_id, pid) is not None
    except Exception:
        return False


def _find_session_meta(agent_id: str, pid: str, sid: str) -> dict[str, Any] | None:
    """在指定项目下查会话元信息；不存在返回 None（绝不创建）。"""
    try:
        from seed.core.proj_reg import UNASSIGNED_PROJECT_ID, list_project_sessions_meta

        meta_map = list_project_sessions_meta(agent_id, pid or UNASSIGNED_PROJECT_ID)
        row = meta_map.get(sid)
        if row is not None:
            return dict(row)
    except Exception:
        logger.debug("list_project_sessions_meta failed", exc_info=True)
    # 兜底：registry 缓存缺失时走磁盘索引
    try:
        from seed.core.llm_sess import list_stored_sessions_meta

        for r in list_stored_sessions_meta(
            limit=500,
            agent_id=agent_id,
            filter_by_project=True,
            filter_project_id=pid or "",
        ):
            if str(r.get("session_id") or "") == sid:
                return dict(r)
    except Exception:
        logger.debug("list_stored_sessions_meta fallback failed", exc_info=True)
    return None


def _project_names(agent_id: str) -> dict[str, str]:
    try:
        from seed.core.proj_reg import list_projects

        return {
            str(p.get("id") or ""): str(p.get("name") or "")
            for p in list_projects(agent_id)
        }
    except Exception:
        return {}


def _title_of(meta: dict[str, Any] | None, fallback: str = "") -> str:
    if not meta:
        return fallback
    t = meta.get("display_title") or meta.get("title") or ""
    return str(t)[:80]


# ── session_list ───────────────────────────────────────


def list_sessions(
    caller: tuple[str, str, str],
    *,
    project_id: str = "",
    query: str = "",
    limit: int = 30,
    include_archived: bool = False,
) -> dict[str, Any]:
    """列出会话（只读，不加载历史）。"""
    agent_id = (caller[0] if caller else "").strip() or "default"
    lim = _int_clamp(limit, 30, 1, 100)
    raw_pid = str(project_id or "").strip()
    q = str(query or "").strip().lower()

    from seed.core.llm_sess import list_stored_sessions_meta

    if raw_pid and raw_pid != UNASSIGNED:
        pid = normalize_session_project_id(raw_pid)
        rows = list_stored_sessions_meta(
            limit=lim, agent_id=agent_id, filter_by_project=True, filter_project_id=pid
        )
    elif raw_pid == UNASSIGNED:
        rows = list_stored_sessions_meta(
            limit=lim, agent_id=agent_id, filter_by_project=True, filter_project_id=""
        )
    else:
        rows = list_stored_sessions_meta(
            limit=min(500, max(lim * 4, 200)),
            agent_id=agent_id,
            filter_by_project=False,
        )

    names = _project_names(agent_id)
    out: list[dict[str, Any]] = []
    for r in rows:
        rpid = normalize_session_project_id(r.get("project_id"))
        sid = str(r.get("session_id") or "")
        title = str(r.get("display_title") or r.get("title") or "未命名对话")[:80]
        preview = str(r.get("preview") or "")[:120]
        if q and q not in (title + " " + preview).lower():
            continue
        arch = bool(r.get("archived"))
        if arch and not include_archived:
            continue
        cu = r.get("context_usage") or {}
        ctx_tokens = 0
        ctx_limit = 0
        if isinstance(cu, dict):
            ctx_tokens = max(int(cu.get("prompt_tokens") or 0), int(cu.get("peak_prompt_tokens") or 0))
            ctx_limit = int(cu.get("context_limit") or 0)
        ctx_pct = round(ctx_tokens / ctx_limit * 100, 1) if ctx_limit > 0 else None
        out.append({
            "project_id": rpid,
            "project_name": names.get(rpid or UNASSIGNED, "未分类" if not rpid else ""),
            "session_id": sid,
            "title": title,
            "updated_at": str(r.get("updated_at") or ""),
            "message_count": int(r.get("message_count") or 0),
            "busy": _is_running(_memkey(agent_id, sid, rpid)),
            "preview": preview,
            "context_tokens": ctx_tokens,
            "context_limit": ctx_limit,
            "context_pct": ctx_pct,
            "compact_min_tokens": int((cu or {}).get("compact_min_tokens") or 0) if isinstance(cu, dict) else 0,
            "archived": arch,
        })
        if len(out) >= lim:
            break
    return {"sessions": out, "total": len(out)}


# ── project_create / session_create ────────────────────

MAX_PROJECT_NAME_CHARS = 120
MAX_SESSION_TITLE_CHARS = 80


def create_project(
    caller: tuple[str, str, str],
    *,
    name: str,
    path: str = "",
) -> dict[str, Any]:
    """新建项目（同一 agent 下），供 session_create / session_message 使用。"""
    agent_id = (caller[0] if caller else "").strip() or "default"
    nm = str(name or "").strip()
    if not nm:
        return {"status": "rejected", "error": "empty_name"}
    if len(nm) > MAX_PROJECT_NAME_CHARS:
        return {"status": "rejected", "error": "name_too_long", "detail": f"len={len(nm)} > {MAX_PROJECT_NAME_CHARS}"}
    p = str(path or "").strip()
    if p:
        p = str(Path(p).expanduser())
    try:
        from seed.core.proj_reg import create_project as _create_project

        row = _create_project(agent_id, nm, path=p)
    except Exception as exc:  # noqa: BLE001
        logger.exception("create_project failed")
        return {"status": "error", "error": f"create_project_failed: {exc}"}
    return {"status": "ok", "project": row}


def create_session(
    caller: tuple[str, str, str],
    *,
    project_id: str = "",
    title: str = "",
) -> dict[str, Any]:
    """新建空会话并注册到项目（默认调用方所在项目；无则未分类）。"""
    agent_id = (caller[0] if caller else "").strip() or "default"
    caller_pid = normalize_session_project_id(caller[1] if len(caller) > 1 else "")
    raw_pid = str(project_id or "").strip()
    if raw_pid == UNASSIGNED:
        pid = ""
    elif raw_pid:
        pid = normalize_session_project_id(raw_pid)
    else:
        pid = caller_pid
    if pid and not _project_exists(agent_id, pid):
        return {"status": "rejected", "error": "project_not_found", "project_id": pid}
    ttl = str(title or "").strip()[:MAX_SESSION_TITLE_CHARS]
    sid = uuid.uuid4().hex
    try:
        from seed.core.llm_sess import load_or_create_chat_session, persist_chat_session

        sess = load_or_create_chat_session(sid, agent_id, pid or None)
        md = sess.metadata if isinstance(sess.metadata, dict) else {}
        if ttl:
            md["display_title"] = ttl
        sess.metadata = md
        persist_chat_session(sess, agent_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("create_session failed")
        return {"status": "error", "error": f"create_session_failed: {exc}"}
    names = _project_names(agent_id)
    return {
        "status": "ok",
        "agent_id": agent_id,
        "project_id": pid or UNASSIGNED,
        "project_name": names.get(pid or UNASSIGNED, "未分类" if not pid else ""),
        "session_id": sid,
        "title": ttl or "未命名对话",
    }


# ── 结果组装 ───────────────────────────────────────────


def _as_str_list(value: Any, *, limit: int = 50) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in list(value)[:limit] if str(v).strip()]
    return [str(value)]


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes", "y", "passed", "ok", "是", "通过")


def archive_session(
    caller: tuple[str, str, str],
    *,
    session_id: str,
    project_id: str = "",
    archived: bool = True,
) -> dict[str, Any]:
    """归档 / 取消归档一个会话（软删除：归档后 session_list 默认不再返回）。"""
    agent_id = (caller[0] if caller else "").strip() or "default"
    sid = str(session_id or "").strip()
    if not sid or not SESSION_ID_RE.match(sid):
        return {"status": "rejected", "error": "invalid_session_id"}
    raw_pid = str(project_id or "").strip() or (caller[1] if len(caller) > 1 else "")
    pid = normalize_session_project_id(raw_pid) or ""
    if not pid:
        return {"status": "rejected", "error": "missing_project_id"}

    from seed.core.proj_reg import archive_session as _archive
    from seed.core.proj_reg import unarchive_session as _unarchive

    fn = _unarchive if not archived else _archive
    found = bool(fn(agent_id, pid, sid))
    return {
        "status": "ok",
        "session_id": sid,
        "project_id": pid,
        "archived": bool(archived),
        "found": found,
    }


def _parse_contract(reply: str) -> tuple[dict[str, Any] | None, bool, str]:
    """从回复里解析结果契约 JSON 块 → (structured, contract_ok, contract_error)。"""
    text = str(reply or "")
    if not text.strip():
        return None, False, "no_reply"
    obj: dict[str, Any] | None = None
    for raw in reversed(_JSON_FENCE_RE.findall(text)):
        try:
            cand = json.loads(raw.strip())
        except Exception:  # noqa: BLE001
            continue
        if isinstance(cand, dict):
            obj = cand
            break
    if obj is None:
        try:
            cand = json.loads(text.strip())
        except Exception:  # noqa: BLE001
            cand = None
        if isinstance(cand, dict):
            obj = cand
    if obj is None:
        return None, False, "no_json_block"
    missing = [k for k in CONTRACT_FIELDS if k not in obj]
    structured = {
        "files_changed": _as_str_list(obj.get("files_changed")),
        "verified": _as_bool(obj.get("verified")),
        "artifacts": _as_str_list(obj.get("artifacts")),
        "unfinished": _as_str_list(obj.get("unfinished")),
    }
    if missing:
        return structured, False, "missing_fields: " + ",".join(missing)
    return structured, True, ""


def _result_payload(
    rec: CallRecord,
    *,
    status_override: str = "",
    include_reply: bool = True,
) -> dict[str, Any]:
    status = status_override or rec.status
    alive = rec.task is not None and not rec.task.done()
    reply = rec.reply if include_reply else ""
    return {
        "call_id": rec.call_id,
        "status": status,
        "incomplete": bool(rec.incomplete),
        "target": {
            "project_id": rec.target_pid,
            "session_id": rec.target_sid,
            "title": rec.target_title,
        },
        "caller": {
            "project_id": rec.caller_pid,
            "session_id": rec.caller_sid,
            "title": rec.caller_title,
        },
        "reply": reply,
        "reply_chars": len(reply),
        "truncated": bool(rec.truncated),
        "error": rec.error,
        "tools_used": list(rec.tools_used),
        "rounds": int(rec.rounds),
        "usage": dict(rec.usage),
        "duration_ms": int(rec.duration_ms),
        "progress": dict(rec.progress) if alive else None,
        "structured": dict(rec.structured) if isinstance(rec.structured, dict) else None,
        "contract_ok": bool(rec.contract_ok),
        "contract_error": rec.contract_error,
        "idempotency_key": rec.idempotency_key,
        "idempotent_replay": bool(rec.idempotent_replay),
    }


def _apply_turn_result(rec: CallRecord, res: Any) -> None:
    """把 run_chat_turn 的返回值映射到 CallRecord。"""
    if not isinstance(res, dict):
        rec.status = "error"
        rec.error = "bad_turn_result"
        return
    if res.get("skipped"):
        rec.status = "busy"
        rec.error = "target_busy"
        return
    if res.get("queued"):
        rec.status = "error"
        rec.error = "unexpected_queued"
        return
    rec.status = "cancelled" if res.get("cancelled") else "done"
    reply = str(res.get("reply") or "")
    rec.truncated = len(reply) > MAX_REPLY_CHARS
    if rec.contract != "none":
        # 契约从**完整回复**里解析（截断可能把尾部 json 块切掉）
        rec.structured, rec.contract_ok, rec.contract_error = _parse_contract(reply)
    rec.reply = reply[:MAX_REPLY_CHARS]
    rec.tools_used = [str(t) for t in (res.get("tools_used") or [])][:64]
    usage = res.get("token_usage") or {}
    if isinstance(usage, dict):
        rec.usage = {
            str(k): int(v)
            for k, v in usage.items()
            if isinstance(v, (int, float)) and str(k).endswith("tokens")
        }
    stopped = str(res.get("stopped_reason") or "")
    rounds = res.get("rounds")
    if rounds is None:
        rounds = len(res.get("tool_trace") or [])
    rec.rounds = int(rounds or 0)
    rec.incomplete = stopped == "max_tool_rounds"


# ── 审计 ───────────────────────────────────────────────


def _runs_log_path(agent_id: str) -> Path:
    from seed.core.paths import agent_home

    d = agent_home(agent_id) / "session_calls"
    d.mkdir(parents=True, exist_ok=True)
    return d / "runs.jsonl"


def _audit(rec: CallRecord) -> None:
    try:
        row = {
            "ts": _now_iso(),
            "call_id": rec.call_id,
            "caller": {"project_id": rec.caller_pid, "session_id": rec.caller_sid},
            "target": {"project_id": rec.target_pid, "session_id": rec.target_sid},
            "status": rec.status,
            "duration_ms": rec.duration_ms,
            "total_tokens": int(rec.usage.get("total_tokens") or 0),
            "rounds": rec.rounds,
            "error": (rec.error or "")[:200],
            "cancel_reason": rec.cancel_reason,
        }
        with _runs_log_path(rec.agent_id).open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        logger.debug("session call audit log failed", exc_info=True)


MAX_INBOX_ROWS = 200


def _inbox_dir(agent_id: str) -> Path:
    from seed.core.paths import agent_home

    d = agent_home(agent_id) / "session_calls" / "inbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _notify_caller(rec: CallRecord) -> None:
    """调用结束 → 给发起方会话写一条完成通知（session_inbox 可读）。"""
    try:
        caller_sid = str(rec.caller_sid or "").strip()
        if not caller_sid or not SESSION_ID_RE.match(caller_sid):
            return
        path = _inbox_dir(rec.agent_id) / f"{caller_sid}.jsonl"
        row = {
            "ts": _now_iso(),
            "call_id": rec.call_id,
            "caller_session_id": caller_sid,
            "target": {
                "project_id": rec.target_pid,
                "session_id": rec.target_sid,
                "title": rec.target_title,
            },
            "status": rec.status,
            "rounds": rec.rounds,
            "total_tokens": int(rec.usage.get("total_tokens") or 0),
            "duration_ms": rec.duration_ms,
            "error": (rec.error or "")[:200],
            "reply_preview": (rec.reply or "")[:200],
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        lines = path.read_text(encoding="utf-8").splitlines()
        if len(lines) > MAX_INBOX_ROWS:
            path.write_text("\n".join(lines[-MAX_INBOX_ROWS:]) + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        logger.debug("session call inbox write failed", exc_info=True)


def _traces_dir(agent_id: str) -> Path:
    from seed.core.paths import agent_home

    d = agent_home(agent_id) / "session_calls" / "traces"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _trace_append(rec: CallRecord, kind: str, **fields: Any) -> None:
    """追一条 per-call trace 事件到 session_calls/traces/<call_id>.jsonl（有上限）。"""
    try:
        if rec.trace_lines >= MAX_TRACE_LINES:
            return
        row = {"ts": _now_iso(), "type": kind, **fields}
        with (_traces_dir(rec.agent_id) / f"{rec.call_id}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        rec.trace_lines += 1
    except Exception:  # noqa: BLE001
        logger.debug("session call trace append failed", exc_info=True)


def _trim_records() -> None:
    if len(SESSION_CALLS) <= MAX_STORED_RECORDS + 20:
        return
    for cid in list(SESSION_CALLS.keys()):
        if len(SESSION_CALLS) <= MAX_STORED_RECORDS:
            break
        if SESSION_CALLS[cid].status != "running":
            SESSION_CALLS.pop(cid, None)


def _active_calls_for_agent(agent_id: str) -> int:
    return sum(
        1
        for r in SESSION_CALLS.values()
        if r.agent_id == agent_id and r.status == "running"
    )


# ── 进度捕获（包装 broadcast_fn） ──────────────────────


def _update_progress(rec: CallRecord, payload: dict[str, Any]) -> None:
    try:
        t = str(payload.get("type") or "")
        p = rec.progress
        if t == "run_started":
            p["phase"] = "running"
            _trace_append(rec, "run_started")
        elif t == "text_delta":
            txt = payload.get("text")
            if isinstance(txt, str) and txt:
                p["last_text"] = txt[-200:]
        elif t == "text_done" or t == "reply":
            p["phase"] = "finalizing"
        elif t == "tool_start":
            tool = str(payload.get("tool") or "")
            if tool:
                p["last_tool"] = tool
                p["tool_calls"] = int(p.get("tool_calls") or 0) + 1
                _trace_append(rec, "tool_start", tool=tool, round=p.get("rounds"))
        elif t in ("context_usage", "context_compact"):
            n = payload.get("rounds")
            if isinstance(n, int) and n >= 0:
                p["rounds"] = n
            _trace_append(
                rec, t, rounds=n if isinstance(n, int) else None,
                prompt_tokens=payload.get("prompt_tokens") or payload.get("tokens"),
            )
        p["updated_at"] = _now_iso()
    except Exception:  # noqa: BLE001
        logger.debug("update progress failed", exc_info=True)


def _stopped_payload(rec: CallRecord, status: str, error: str, **extra: Any) -> dict[str, Any]:
    out = {
        "call_id": "",
        "status": status,
        "incomplete": False,
        "target": {"project_id": rec.target_pid, "session_id": rec.target_sid, "title": rec.target_title},
        "caller": {"project_id": rec.caller_pid, "session_id": rec.caller_sid, "title": rec.caller_title},
        "reply": "",
        "reply_chars": 0,
        "truncated": False,
        "error": error,
        "tools_used": [],
        "rounds": 0,
        "usage": {},
        "duration_ms": 0,
        "progress": None,
    }
    out.update(extra)
    return out


def _reject(error: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "status": "rejected",
        "call_id": "",
        "error": error,
        "reply": "",
        "incomplete": False,
        "truncated": False,
        "error_detail": "",
        "tools_used": [],
        "rounds": 0,
        "usage": {},
        "duration_ms": 0,
        "progress": None,
    }
    out.update(extra)
    return out


# ── 停止内层 ───────────────────────────────────────────


async def _stop_inner(rec: CallRecord, *, wait_s: float = 5.0) -> None:
    """请求内层 turn 停止（优雅 cancel event 优先，兜底 task.cancel()）。"""
    ev = _get_cancel_event(rec.target_mkey)
    if ev is None:
        # 内层可能还没登记 cancel event：短暂轮询（最多 1s）
        for _ in range(20):
            await asyncio.sleep(0.05)
            ev = _get_cancel_event(rec.target_mkey)
            if ev is not None:
                break
    if ev is not None:
        with contextlib.suppress(Exception):
            ev.set()
    task = rec.task
    if task is None or task.done():
        return
    try:
        await asyncio.wait({task}, timeout=wait_s)
    except Exception:  # noqa: BLE001
        logger.debug("wait inner stop failed", exc_info=True)
    if not task.done():
        with contextlib.suppress(Exception):
            task.cancel()
        with contextlib.suppress(Exception):
            await asyncio.wait({task}, timeout=2.0)


async def _replay_existing(rec: CallRecord, wait_s: int) -> dict[str, Any]:
    """幂等重放：同 key 的既有调用——还在跑就续等，跑完就直接复用结果。"""
    task = rec.task
    if task is not None and not task.done() and wait_s > 0:
        with contextlib.suppress(Exception):
            await asyncio.wait({task}, timeout=wait_s)
    alive = rec.status == "running" and task is not None and not task.done()
    if alive:
        status_override = "timeout" if wait_s > 0 else "running"
        payload = _result_payload(rec, status_override=status_override, include_reply=False)
        payload["idempotent_replay"] = True
        if wait_s > 0:
            payload["error"] = payload["error"] or (
                f"still running after {wait_s}s; call session_status with call_id to wait/fetch"
            )
        return payload
    payload = _result_payload(rec)
    payload["idempotent_replay"] = True
    return payload


# ── 核心：call_session ─────────────────────────────────


async def call_session(
    *,
    agent_id: str,
    caller_project_id: str,
    caller_session_id: str,
    project_id: str,
    session_id: str,
    message: str,
    wait_seconds: int = DEFAULT_WAIT_SECONDS,
    max_tool_rounds: int = DEFAULT_TOOL_ROUNDS,
    on_timeout: str = "keep",
    busy_policy: str = "reject",
    idempotency_key: str = "",
    result_contract: str = "default",
    broadcast_fn: Callable[..., Awaitable[None]] | None = None,
    run_turn: Callable[..., Awaitable[dict]] | None = None,
) -> dict[str, Any]:
    """向目标会话发一条消息，等它这一轮跑完并返回结构化结果。

    ``run_turn`` / ``broadcast_fn`` 由宿主（session_bus）注入，默认走
    ``codeagent.server.chat_turn.run_chat_turn``。
    """
    agent_id = (agent_id or "").strip() or "default"
    caller_pid = normalize_session_project_id(caller_project_id)
    caller_sid = str(caller_session_id or "").strip()
    target_pid = normalize_session_project_id(project_id)
    target_sid = str(session_id or "").strip()

    # ── 参数校验 ──
    if not caller_sid:
        return _reject("no_caller_session")
    if not target_sid or not SESSION_ID_RE.match(target_sid):
        return _reject("invalid_session_id", detail="session_id must match [A-Za-z0-9_.:-]{1,128}")
    msg = str(message or "").strip()
    if not msg:
        return _reject("empty_message")
    if len(msg) > MAX_MESSAGE_CHARS:
        return _reject("message_too_long", detail=f"len={len(msg)} > {MAX_MESSAGE_CHARS}")
    ikey = str(idempotency_key or "").strip()
    if ikey and (len(ikey) > MAX_IDEMPOTENCY_KEY_CHARS or not SESSION_ID_RE.match(ikey)):
        return _reject("invalid_idempotency_key", detail="1..128 chars of [A-Za-z0-9_.:-]")
    contract = str(result_contract or "default").strip().lower() or "default"
    if contract not in CONTRACT_MODES:
        return _reject("invalid_result_contract", detail="use 'default' or 'none'")
    wait_s = _int_clamp(wait_seconds, DEFAULT_WAIT_SECONDS, 0, MAX_WAIT_SECONDS)
    rounds_budget = _int_clamp(max_tool_rounds, DEFAULT_TOOL_ROUNDS, 1, MAX_TOOL_ROUNDS_LIMIT)
    timeout_action = "cancel" if str(on_timeout or "").strip().lower() == "cancel" else "keep"
    _ = busy_policy  # v1 仅 reject（忙 → busy），保留参数位

    # ── 幂等 key：同 key 同目标不重复执行 ──
    if ikey:
        prior = SESSION_CALLS.get(IDEMPOTENCY_INDEX.get((agent_id, ikey), ""))
        if prior is not None:
            if (prior.target_pid, prior.target_sid) != (target_pid, target_sid):
                return _reject(
                    "idempotency_conflict",
                    detail="idempotency_key already used for another target session",
                    call_id=prior.call_id,
                )
            return await _replay_existing(prior, wait_s)

    # ── 防环 / 深度 ──
    caller = (agent_id, caller_pid, caller_sid)
    chain = get_session_call_chain()
    eff_chain = chain if (chain and chain[-1] == caller) else chain + (caller,)
    target = (agent_id, target_pid, target_sid)
    if target == caller:
        return _reject("self_call", detail="cannot message the session you are running in")
    if target in eff_chain:
        return _reject("cycle", detail="->".join(f"{c[1] or '__unassigned__'}/{c[2]}" for c in (*eff_chain, target)))
    if len(eff_chain) - 1 >= MAX_DEPTH:
        return _reject("max_depth", detail=f"depth limit {MAX_DEPTH} reached")

    # ── 并发上限 ──
    if _active_calls_for_agent(agent_id) >= MAX_CONCURRENT_PER_AGENT:
        return _reject(
            "too_many_running",
            detail=f"at most {MAX_CONCURRENT_PER_AGENT} concurrent session calls per agent",
        )

    # ── 目标存在性 / 归属 ──
    if target_pid and not _project_exists(agent_id, target_pid):
        return _reject("project_not_found", target={"project_id": target_pid, "session_id": target_sid, "title": ""})
    target_meta = _find_session_meta(agent_id, target_pid, target_sid)
    if target_meta is None:
        return _reject(
            "session_not_found",
            detail="session does not exist in that project; use session_list to find session_id",
            target={"project_id": target_pid, "session_id": target_sid, "title": ""},
        )
    caller_meta = _find_session_meta(agent_id, caller_pid, caller_sid)

    # ── 目标正忙 ──
    target_mkey = _memkey(agent_id, target_sid, target_pid)
    if _is_running(target_mkey):
        return _stopped_payload(
            CallRecord(
                call_id="", agent_id=agent_id, caller_pid=caller_pid, caller_sid=caller_sid,
                target_pid=target_pid, target_sid=target_sid,
            ),
            "busy", "target_busy",
        )

    # ── 建记录 ──
    call_id = f"sc-{uuid.uuid4().hex[:8]}"
    rec = CallRecord(
        call_id=call_id,
        agent_id=agent_id,
        caller_pid=caller_pid,
        caller_sid=caller_sid,
        caller_title=_title_of(caller_meta, caller_sid),
        target_pid=target_pid,
        target_sid=target_sid,
        target_title=_title_of(target_meta, target_sid),
        created_at=_now_iso(),
        target_mkey=target_mkey,
        progress={"phase": "queued", "updated_at": _now_iso()},
        idempotency_key=ikey,
        contract=contract,
    )
    rec.done_event = asyncio.Event()
    SESSION_CALLS[call_id] = rec
    ACTIVE_CALLS_BY_TARGET[target_mkey] = call_id
    if ikey:
        IDEMPOTENCY_INDEX[(agent_id, ikey)] = call_id

    # ── 注入到目标会话的 user 消息 ──
    names = _project_names(agent_id)
    caller_proj = names.get(caller_pid or UNASSIGNED, "未分类" if not caller_pid else "")
    marked = (
        f"[跨会话消息] 来自「{caller_proj or '未分类'} / {rec.caller_title}」"
        f"（project={caller_pid or '__unassigned__'}, session={caller_sid}, call_id={call_id}）\n"
        "发起方正在等待你的最终回复；请完成下面请求，并用简洁结论作为回复：\n\n"
        f"{msg}"
    )
    if contract == "default":
        marked += CONTRACT_BLOCK
    user_msg: dict[str, Any] = {
        "role": "user",
        "content": marked,
        "ts": _now_iso(),
        "meta": {
            "session_call": {
                "call_id": call_id,
                "from_project": caller_pid,
                "from_session": caller_sid,
            }
        },
    }

    if run_turn is None:
        from codeagent.server.chat_turn import run_chat_turn as _rct

        _run_turn = _rct
    else:
        _run_turn = run_turn

    async def _wrapped_broadcast(aid: str, sid: str, payload: dict, pid: str = "") -> None:
        _update_progress(rec, payload if isinstance(payload, dict) else {})
        if broadcast_fn is not None:
            await broadcast_fn(aid, sid, payload, pid or target_pid)

    def _finish() -> None:
        rec.duration_ms = int((time.monotonic() - _t0) * 1000)
        rec.progress["phase"] = "finished"
        rec.progress["updated_at"] = _now_iso()
        if ACTIVE_CALLS_BY_TARGET.get(rec.target_mkey) == rec.call_id:
            ACTIVE_CALLS_BY_TARGET.pop(rec.target_mkey, None)
        if rec.done_event is not None:
            rec.done_event.set()
        _trim_records()
        _trace_append(
            rec, "finished", status=rec.status, rounds=rec.rounds,
            total_tokens=int(rec.usage.get("total_tokens") or 0),
            duration_ms=rec.duration_ms, error=(rec.error or "")[:200],
        )
        _notify_caller(rec)
        _audit(rec)

    _t0 = time.monotonic()

    async def _run_target() -> None:
        try:
            res = await _run_turn(
                agent_id=agent_id,
                session_id=target_sid,
                user_msg=user_msg,
                project_id=target_pid,
                max_tool_rounds=rounds_budget,
                refresh_title=False,
                emit_ws=bool(broadcast_fn),
                broadcast_fn=_wrapped_broadcast if broadcast_fn is not None else None,
                if_busy="skip",
                source="session_call",
                extra_metadata={
                    "session_call": {
                        "call_id": call_id,
                        "from_project": caller_pid,
                        "from_session": caller_sid,
                    }
                },
            )
        except asyncio.CancelledError:
            if rec.status == "running":
                rec.status = "cancelled"
            rec.error = rec.error or "cancelled"
            raise
        except Exception as exc:  # noqa: BLE001
            rec.status = "error"
            rec.error = f"{type(exc).__name__}: {exc}"[:2000]
            logger.warning("session call %s failed: %s", call_id, exc)
        else:
            _apply_turn_result(rec, res)
        finally:
            _finish()

    # ── context 隔离：copy_context + 打上调用链 + 独立 task ──
    ctx = contextvars.copy_context()
    ctx.run(set_session_call_chain, eff_chain + (target,))
    task = ctx.run(asyncio.create_task, _run_target())
    rec.task = task

    # ── 等待（asyncio.wait 超时不取消内层 task） ──
    try:
        done: set = set()
        if wait_s <= 0:
            if task.done():
                done = {task}
        else:
            done, _pending = await asyncio.wait({task}, timeout=wait_s)
    except asyncio.CancelledError:
        # 外层会话被停止 → 级联停止内层，避免后台继续烧 token
        rec.cancel_reason = rec.cancel_reason or "caller_cancelled"
        with contextlib.suppress(Exception):
            await _stop_inner(rec, wait_s=5.0)
        if rec.status == "running":
            rec.status = "cancelled"
            rec.error = rec.error or "caller_cancelled"
        raise

    if task.done() or task in done:
        return _result_payload(rec)

    # ── 未完成（超时 / 立即返回） ──
    if timeout_action == "cancel" and wait_s > 0:
        rec.cancel_reason = "on_timeout"
        await _stop_inner(rec, wait_s=5.0)
        if rec.status == "running":
            rec.status = "cancelled"
        payload = _result_payload(rec, status_override="timeout", include_reply=rec.status in ("done", "cancelled"))
        payload["error"] = payload["error"] or "timeout; cancelled target"
        return payload

    status_override = "timeout" if wait_s > 0 else "running"
    payload = _result_payload(rec, status_override=status_override, include_reply=False)
    if status_override == "timeout":
        payload["error"] = payload["error"] or f"still running after {wait_s}s; call session_status with call_id to wait/fetch"
    return payload


# ── session_status ─────────────────────────────────────


async def get_status(
    caller: tuple[str, str, str],
    *,
    call_id: str = "",
    project_id: str = "",
    session_id: str = "",
    wait_seconds: int = 0,
) -> dict[str, Any]:
    """查某次调用结果（可续等）或某会话此刻状态。"""
    agent_id = (caller[0] if caller else "").strip() or "default"
    caller_pid = normalize_session_project_id(caller[1] if len(caller) > 1 else "")
    caller_sid = str(caller[2] if len(caller) > 2 else "").strip()
    wait_s = _int_clamp(wait_seconds, 0, 0, MAX_WAIT_SECONDS)

    cid = str(call_id or "").strip()
    if cid:
        rec = SESSION_CALLS.get(cid)
        if rec is None:
            return {"call_id": cid, "status": "not_found", "error": "call_not_found"}
        if rec.agent_id != agent_id or rec.caller_sid != caller_sid or rec.caller_pid != caller_pid:
            return {"call_id": cid, "status": "rejected", "error": "not_owner"}
        if wait_s > 0 and rec.task is not None and not rec.task.done():
            with contextlib.suppress(Exception):
                await asyncio.wait({rec.task}, timeout=wait_s)
        running = rec.status == "running" and (rec.task is not None and not rec.task.done())
        out: dict[str, Any] = {
            "call_id": cid,
            "status": rec.status,
            "running": bool(running),
            "active_call_id": cid if running else None,
            "progress": dict(rec.progress) if running else None,
        }
        if not running:
            out["result"] = _result_payload(rec)
        return out

    tpid = normalize_session_project_id(project_id)
    tsid = str(session_id or "").strip()
    if not tsid:
        return {"status": "rejected", "error": "call_id_or_session_required"}
    mkey = _memkey(agent_id, tsid, tpid)
    running = _is_running(mkey)
    active_cid = ACTIVE_CALLS_BY_TARGET.get(mkey)
    rec = SESSION_CALLS.get(active_cid) if active_cid else None
    if rec is not None and (rec.caller_sid != caller_sid or rec.caller_pid != caller_pid):
        rec = None  # 别人发起的调用不对外暴露
    if rec is not None and wait_s > 0 and rec.task is not None and not rec.task.done():
        with contextlib.suppress(Exception):
            await asyncio.wait({rec.task}, timeout=wait_s)
    if rec is not None:
        rec_running = rec.status == "running" and rec.task is not None and not rec.task.done()
        out = {
            "status": rec.status,
            "running": bool(running or rec_running),
            "active_call_id": rec.call_id if rec_running else None,
            "progress": dict(rec.progress) if rec_running else None,
        }
        if not rec_running:
            out["result"] = _result_payload(rec)
        return out
    return {
        "status": "running" if running else "idle",
        "running": bool(running),
        "active_call_id": None,
        "progress": None,
    }


# ── session_cancel ─────────────────────────────────────


async def cancel_call(
    caller: tuple[str, str, str],
    *,
    call_id: str,
    reason: str = "",
) -> dict[str, Any]:
    agent_id = (caller[0] if caller else "").strip() or "default"
    caller_pid = normalize_session_project_id(caller[1] if len(caller) > 1 else "")
    caller_sid = str(caller[2] if len(caller) > 2 else "").strip()
    cid = str(call_id or "").strip()
    rec = SESSION_CALLS.get(cid)
    if rec is None:
        return {"call_id": cid, "cancelled": False, "status": "not_found", "error": "call_not_found"}
    if rec.agent_id != agent_id or rec.caller_sid != caller_sid or rec.caller_pid != caller_pid:
        return {"call_id": cid, "cancelled": False, "status": "rejected", "error": "not_owner"}
    if rec.status != "running":
        return {"call_id": cid, "cancelled": False, "status": rec.status}
    rec.cancel_reason = str(reason or "")[:200]
    await _stop_inner(rec, wait_s=5.0)
    if rec.status == "running":
        rec.status = "cancelled"
    return {"call_id": cid, "cancelled": True, "status": rec.status}
