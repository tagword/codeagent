"""会话间消息（session_message）测试。

覆盖：
- ``chat_ctx`` / ``session_call_chain`` ContextVar 语义（嵌套 turn 还原）
- session 工具注册与无上下文 / 无 bus 的拒绝
- ``call_session``：成功 / 不存在 / 防环（self·cycle·depth）/ busy / 超时 keep·cancel /
  并发上限 / 取消 / 后台完成后取回结果 / context 隔离
- ``get_status`` / ``cancel_call`` / ``list_sessions``
- ``CodeAgentSessionBus`` 适配器 + kill switch
"""
from __future__ import annotations

import asyncio
import json

import pytest

from codeagent.runtime import session_call as sc
from codeagent.runtime.session_bus import CodeAgentSessionBus

# ── 夹具 ────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    sc.reset_session_calls()
    monkeypatch.setattr(sc, "_audit", lambda rec: None)
    yield
    sc.reset_session_calls()


@pytest.fixture
def sessions_by_project(monkeypatch):
    """把 (project_id → {session_id: meta}) 伪装成 session_meta 索引。"""
    store: dict[str, dict[str, dict]] = {
        "__unassigned__": {"u1": {"session_id": "u1", "display_title": "未分类闲聊"}},
        "proj-a": {
            "s-a1": {"session_id": "s-a1", "display_title": "项目A主会话"},
            "s-a2": {"session_id": "s-a2", "display_title": "项目A副会话"},
        },
        "proj-b": {"s-b1": {"session_id": "s-b1", "display_title": "项目B会话"}},
    }
    projects = {"proj-a": {"id": "proj-a", "name": "项目A"}, "proj-b": {"id": "proj-b", "name": "项目B"}}

    import seed.core.proj_reg as pr

    monkeypatch.setattr(pr, "get_project", lambda aid, pid: projects.get(pid))
    monkeypatch.setattr(pr, "list_project_sessions_meta", lambda aid, pid: store.get(pid, {}))
    monkeypatch.setattr(
        pr, "list_projects", lambda aid, **kw: [{"id": k, "name": v["name"]} for k, v in projects.items()]
    )
    return store


@pytest.fixture
def stored_sessions(monkeypatch):
    """统一假造磁盘会话索引（list_stored_sessions_meta）。"""
    rows = [
        {"session_id": "s-a1", "display_title": "日志排查", "preview": "grep error",
         "updated_at": "2026-12-23T10:00:00", "message_count": 12, "project_id": "proj-a"},
        {"session_id": "s-a2", "display_title": "发布脚本", "preview": "deploy",
         "updated_at": "2026-12-22T10:00:00", "message_count": 3, "project_id": "proj-a"},
        {"session_id": "s-b1", "display_title": "项目B建站", "preview": "html",
         "updated_at": "2026-12-22T09:00:00", "message_count": 2, "project_id": "proj-b"},
        {"session_id": "u1", "display_title": "未分类闲聊", "preview": "",
         "updated_at": "2026-12-21", "message_count": 1, "project_id": "__unassigned__"},
    ]
    import seed.core.llm_sess as ls

    def _fake_list(**kw):
        out = list(rows)
        if kw.get("filter_by_project"):
            pid = kw.get("filter_project_id") or ""
            out = [r for r in out if (r["project_id"] or "").replace("__unassigned__", "") == pid]
        lim = kw.get("limit") or 100
        return out[:lim]

    monkeypatch.setattr(ls, "list_stored_sessions_meta", _fake_list)
    return rows


def _call_kwargs(**kw):
    base = dict(
        agent_id="default",
        caller_project_id="",
        caller_session_id="u1",
        project_id="proj-a",
        session_id="s-a1",
        message="帮我看看日志",
        wait_seconds=5,
        max_tool_rounds=6,
    )
    base.update(kw)
    return base


def _ok_turn():
    async def _run(**kwargs):
        if kwargs.get("broadcast_fn"):
            await kwargs["broadcast_fn"](
                kwargs["agent_id"], kwargs["session_id"], {"type": "run_started"}, kwargs["project_id"]
            )
            await kwargs["broadcast_fn"](
                kwargs["agent_id"],
                kwargs["session_id"],
                {"type": "tool_start", "tool": "grep", "event_id": "1"},
                kwargs["project_id"],
            )
        return {
            "reply": "看完了，一切正常",
            "tools_used": ["grep"],
            "tool_trace": [{"name": "grep"}],
            "token_usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "rounds": 2,
            "stopped_reason": "no_tool_calls",
            "cancelled": False,
        }

    return _run


# ── ContextVar ──────────────────────────────────────────


def test_chat_ctx_set_and_nested_reset():
    from seed.core.agent_context import (
        get_active_chat_ctx,
        reset_active_chat_ctx,
        set_active_chat_ctx,
    )

    assert get_active_chat_ctx() is None
    t1 = set_active_chat_ctx("default", "__unassigned__", "sid-1")
    assert get_active_chat_ctx() == ("default", "", "sid-1")
    t2 = set_active_chat_ctx("default", "proj-a", "sid-2")
    assert get_active_chat_ctx() == ("default", "proj-a", "sid-2")
    reset_active_chat_ctx(t2)
    assert get_active_chat_ctx() == ("default", "", "sid-1")
    reset_active_chat_ctx(t1)
    assert get_active_chat_ctx() is None
    assert set_active_chat_ctx("default", "", "") is None  # 空 session → 不设置


def test_call_chain_contextvar_roundtrip():
    from seed.core.agent_context import (
        get_session_call_chain,
        reset_session_call_chain,
        set_session_call_chain,
    )

    assert get_session_call_chain() == ()
    tok = set_session_call_chain((("default", "", "a"),))
    assert get_session_call_chain() == (("default", "", "a"),)
    reset_session_call_chain(tok)
    assert get_session_call_chain() == ()


# ── 工具注册 / 拒绝路径 ──────────────────────────────────


def test_session_tools_registered():
    from seed_tools import setup_builtin_tools

    reg, _exe = setup_builtin_tools()
    for name in (
        "session_list", "session_message", "session_status", "session_cancel",
        "project_create", "session_create",
    ):
        assert reg.exists(name), name


@pytest.mark.asyncio
async def test_tools_reject_without_chat_ctx():
    from seed_tools import session_tools as st

    out = json.loads(await st.session_list())
    assert out["status"] == "rejected" and out["error"] == "no_active_chat_ctx"
    out = json.loads(await st.session_message("proj-a", "s-a1", "hi"))
    assert out["status"] == "rejected" and out["error"] == "no_active_chat_ctx"


@pytest.mark.asyncio
async def test_tools_reject_without_bus():
    from seed_tools import session_tools as st

    from seed.core.agent_context import reset_active_chat_ctx, set_active_chat_ctx
    from seed.integrations.session_bus import register_session_bus

    tok = set_active_chat_ctx("default", "proj-a", "s-a1")
    try:
        register_session_bus(None)
        out = json.loads(await st.session_message("proj-b", "s-b1", "hi"))
        assert out["error"] == "session_bus_unavailable"
    finally:
        reset_active_chat_ctx(tok)


@pytest.mark.asyncio
async def test_tool_roundtrip_with_bus(sessions_by_project, stored_sessions):
    from seed_tools import session_tools as st

    from seed.core.agent_context import reset_active_chat_ctx, set_active_chat_ctx
    from seed.integrations.session_bus import get_session_bus, register_session_bus

    bus = CodeAgentSessionBus(run_turn=_ok_turn())
    register_session_bus(bus)
    tok = set_active_chat_ctx("default", "proj-b", "s-b1")
    try:
        out = json.loads(
            await st.session_message("proj-a", "s-a1", "帮我看看", wait_seconds=5, max_tool_rounds=4)
        )
        assert out["status"] == "done"
        assert out["reply"] == "看完了，一切正常"
        assert out["usage"]["total_tokens"] == 15
        assert out["target"]["session_id"] == "s-a1"
        assert out["caller"]["session_id"] == "s-b1"
        assert get_session_bus() is bus

        lst = json.loads(await st.session_list(project_id="proj-a"))
        assert {r["session_id"] for r in lst["sessions"]} == {"s-a1", "s-a2"}
        assert lst["sessions"][0]["project_name"] == "项目A"
    finally:
        register_session_bus(None)
        reset_active_chat_ctx(tok)


@pytest.mark.asyncio
async def test_bus_kill_switch(monkeypatch, sessions_by_project):
    monkeypatch.setenv("CODEAGENT_SESSION_CALL_DISABLED", "1")
    bus = CodeAgentSessionBus(run_turn=_ok_turn())
    out = await bus.call(
        caller=("default", "", "u1"), project_id="proj-a", session_id="s-a1", message="hi"
    )
    assert out["status"] == "rejected" and out["error"] == "session_calls_disabled"


# ── call_session ───────────────────────────────────────


@pytest.mark.asyncio
async def test_call_success_fields_and_marked_message(sessions_by_project):
    seen: dict = {}

    async def _run(**kw):
        seen.update(kw)
        return await _ok_turn()(**kw)

    res = await sc.call_session(**_call_kwargs(run_turn=_run))
    assert res["status"] == "done"
    assert res["reply"] == "看完了，一切正常"
    assert res["incomplete"] is False
    assert res["tools_used"] == ["grep"]
    assert res["rounds"] == 2
    assert res["usage"] == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    assert res["truncated"] is False
    assert res["call_id"].startswith("sc-")
    assert res["target"] == {"project_id": "proj-a", "session_id": "s-a1", "title": "项目A主会话"}
    assert res["caller"]["session_id"] == "u1"
    assert res["progress"] is None

    # 目标 turn 收到的 user 消息带调用方身份
    content = seen["user_msg"]["content"]
    assert "跨会话消息" in content and "u1" in content and res["call_id"] in content
    assert seen["user_msg"]["meta"]["session_call"]["call_id"] == res["call_id"]
    assert seen["if_busy"] == "skip"
    assert seen["refresh_title"] is False


@pytest.mark.asyncio
async def test_call_incomplete_when_round_budget_exhausted(sessions_by_project):
    async def _run(**kw):
        return {"reply": "半截", "tools_used": ["bash"], "rounds": 6, "stopped_reason": "max_tool_rounds"}

    res = await sc.call_session(**_call_kwargs(run_turn=_run))
    assert res["status"] == "done" and res["incomplete"] is True


@pytest.mark.asyncio
async def test_call_reply_truncated(sessions_by_project):
    async def _run(**kw):
        return {"reply": "x" * (sc.MAX_REPLY_CHARS + 100), "stopped_reason": "no_tool_calls"}

    res = await sc.call_session(**_call_kwargs(run_turn=_run))
    assert res["truncated"] is True
    assert len(res["reply"]) == sc.MAX_REPLY_CHARS
    assert res["reply_chars"] == sc.MAX_REPLY_CHARS


@pytest.mark.asyncio
async def test_call_validation_errors(sessions_by_project):
    async def _run(**kw):  # pragma: no cover - 不应被调用
        raise AssertionError("should not run")

    r = await sc.call_session(**_call_kwargs(session_id="../etc/passwd", run_turn=_run))
    assert r["status"] == "rejected" and r["error"] == "invalid_session_id"
    r = await sc.call_session(**_call_kwargs(message="   ", run_turn=_run))
    assert r["error"] == "empty_message"
    r = await sc.call_session(**_call_kwargs(message="y" * (sc.MAX_MESSAGE_CHARS + 1), run_turn=_run))
    assert r["error"] == "message_too_long"
    r = await sc.call_session(**_call_kwargs(project_id="proj-ghost", run_turn=_run))
    assert r["error"] == "project_not_found"
    r = await sc.call_session(**_call_kwargs(session_id="s-ghost", run_turn=_run))
    assert r["error"] == "session_not_found"


@pytest.mark.asyncio
async def test_call_unassigned_project_target(sessions_by_project):
    async def _run(**kw):
        assert kw["project_id"] == ""
        return {"reply": "ok", "stopped_reason": "no_tool_calls"}

    res = await sc.call_session(
        **_call_kwargs(project_id="__unassigned__", session_id="u1", caller_session_id="u2", run_turn=_run)
    )
    assert res["status"] == "done" and res["target"]["project_id"] == ""


@pytest.mark.asyncio
async def test_call_self_cycle_and_depth(sessions_by_project):
    async def _run(**kw):  # pragma: no cover
        raise AssertionError("should not run")

    r = await sc.call_session(**_call_kwargs(project_id="", session_id="u1", run_turn=_run))
    assert r["error"] == "self_call"

    from seed.core.agent_context import reset_session_call_chain, set_session_call_chain

    # 链上已有目标（且不是自己） → cycle
    tok = set_session_call_chain((("default", "", "x0"), ("default", "proj-a", "s-a1")))
    try:
        r = await sc.call_session(**_call_kwargs(project_id="proj-a", session_id="s-a1", run_turn=_run))
        assert r["error"] == "cycle"
        r = await sc.call_session(**_call_kwargs(project_id="proj-b", session_id="s-b1", run_turn=_run))
        assert r["error"] == "max_depth"
    finally:
        reset_session_call_chain(tok)


@pytest.mark.asyncio
async def test_call_busy_when_target_running(sessions_by_project):
    from codeagent.server import _running_add, _running_discard

    mkey = sc._memkey("default", "s-a1", "proj-a")
    _running_add(mkey)
    try:
        async def _run(**kw):  # pragma: no cover
            raise AssertionError("should not run")

        r = await sc.call_session(**_call_kwargs(run_turn=_run))
        assert r["status"] == "busy" and r["error"] == "target_busy"
    finally:
        _running_discard(mkey)


@pytest.mark.asyncio
async def test_call_error_from_turn(sessions_by_project):
    async def _run(**kw):
        raise RuntimeError("boom")

    r = await sc.call_session(**_call_kwargs(run_turn=_run))
    assert r["status"] == "error" and "boom" in r["error"]
    assert r["call_id"] in sc.SESSION_CALLS
    assert sc.SESSION_CALLS[r["call_id"]].status == "error"


# ── 超时 / 后台完成 / 取回结果 ───────────────────────────


@pytest.mark.asyncio
async def test_timeout_keep_then_fetch_result(sessions_by_project):
    gate = asyncio.Event()

    async def _run(**kw):
        await gate.wait()
        return {"reply": "后台跑完了", "tools_used": ["grep"], "stopped_reason": "no_tool_calls"}

    r = await sc.call_session(**_call_kwargs(wait_seconds=1, run_turn=_run))
    assert r["status"] == "timeout"
    assert r["reply"] == ""
    assert r["progress"] is not None
    call_id = r["call_id"]

    # 目标仍在跑 → 查会话状态可见 active_call_id
    st = await sc.get_status(("default", "", "u1"), project_id="proj-a", session_id="s-a1")
    assert st["status"] == "running"
    assert st["active_call_id"] == call_id

    gate.set()
    # 续等拿结果
    st = await sc.get_status(("default", "", "u1"), call_id=call_id, wait_seconds=3)
    assert st["status"] == "done" and st["running"] is False
    assert st["result"]["reply"] == "后台跑完了"

    # 非发起会话查结果 → 拒绝
    st2 = await sc.get_status(("default", "proj-a", "s-a2"), call_id=call_id)
    assert st2["status"] == "rejected" and st2["error"] == "not_owner"


@pytest.mark.asyncio
async def test_wait_seconds_zero_returns_running(sessions_by_project):
    gate = asyncio.Event()

    async def _run(**kw):
        await gate.wait()
        return {"reply": "done later", "stopped_reason": "no_tool_calls"}

    r = await sc.call_session(**_call_kwargs(wait_seconds=0, run_turn=_run))
    assert r["status"] == "running" and r["call_id"]
    gate.set()
    st = await sc.get_status(("default", "", "u1"), call_id=r["call_id"], wait_seconds=3)
    assert st["result"]["reply"] == "done later"


@pytest.mark.asyncio
async def test_timeout_cancel_stops_target(sessions_by_project):
    import threading

    started = asyncio.Event()
    stop_ev = None

    async def _run(**kw):
        nonlocal stop_ev
        from codeagent.server import ACTIVE_CHAT_CANCELS

        stop_ev = ACTIVE_CHAT_CANCELS.setdefault(
            sc._memkey("default", "s-a1", "proj-a"), threading.Event()
        )
        started.set()
        while not stop_ev.is_set():
            await asyncio.sleep(0.01)
        return {"reply": "", "cancelled": True, "stopped_reason": "cancelled"}

    r = await sc.call_session(**_call_kwargs(wait_seconds=1, on_timeout="cancel", run_turn=_run))
    assert started.is_set()
    assert r["status"] == "timeout"
    assert stop_ev.is_set(), "超时 cancel 必须通知目标会话停止"
    rec = sc.SESSION_CALLS[r["call_id"]]
    assert rec.status == "cancelled"


@pytest.mark.asyncio
async def test_cancel_call_by_owner_and_foreigner(sessions_by_project):
    gate = asyncio.Event()

    async def _run(**kw):
        await gate.wait()
        return {"reply": "never", "stopped_reason": "no_tool_calls"}

    r = await sc.call_session(**_call_kwargs(wait_seconds=0, run_turn=_run))
    cid = r["call_id"]

    bad = await sc.cancel_call(("default", "proj-b", "s-b1"), call_id=cid)
    assert bad["status"] == "rejected" and bad["error"] == "not_owner"

    ok = await sc.cancel_call(("default", "", "u1"), call_id=cid, reason="user changed mind")
    assert ok["cancelled"] is True and ok["status"] == "cancelled"
    gate.set()


@pytest.mark.asyncio
async def test_concurrency_limit(sessions_by_project):
    gate = asyncio.Event()

    async def _run(**kw):
        await gate.wait()
        return {"reply": "late", "stopped_reason": "no_tool_calls"}

    r1 = await sc.call_session(**_call_kwargs(wait_seconds=0, run_turn=_run))
    r2 = await sc.call_session(**_call_kwargs(session_id="s-a2", wait_seconds=0, run_turn=_run))
    assert r1["status"] == "running" and r2["status"] == "running"

    r3 = await sc.call_session(
        **_call_kwargs(project_id="proj-b", session_id="s-b1", wait_seconds=0, run_turn=_run)
    )
    assert r3["status"] == "rejected" and r3["error"] == "too_many_running"
    gate.set()
    await sc.get_status(("default", "", "u1"), call_id=r1["call_id"], wait_seconds=3)
    await sc.get_status(("default", "", "u1"), call_id=r2["call_id"], wait_seconds=3)


# ── context 隔离 ───────────────────────────────────────


@pytest.mark.asyncio
async def test_nested_turn_context_is_isolated(sessions_by_project):
    """子 turn 清空 ContextVar 不能污染调用方（run_chat_turn finally 的真实行为）。"""
    from seed.core.agent_context import (
        clear_active_agent_id,
        get_active_chat_ctx,
        get_active_llm_session,
        get_session_call_chain,
        reset_active_chat_ctx,
        set_active_chat_ctx,
        set_active_llm_session,
    )

    outer_tok = set_active_chat_ctx("default", "", "u1")
    set_active_llm_session("default::u1")
    try:
        seen: dict = {}

        async def _run(**kw):
            from seed.core.agent_context import set_active_chat_ctx as _set

            # 模拟子 turn 进入
            inner_tok = _set("default", "proj-a", "s-a1")
            seen["ctx"] = get_active_chat_ctx()
            seen["chain"] = get_session_call_chain()
            seen["inherited_llm_session"] = get_active_llm_session()
            try:
                return {"reply": "ok", "stopped_reason": "no_tool_calls"}
            finally:
                # 模拟 run_chat_turn finally 的粗暴清零
                set_active_llm_session(None)
                clear_active_agent_id()
                reset_active_chat_ctx(inner_tok)

        res = await sc.call_session(**_call_kwargs(run_turn=_run))
        assert res["status"] == "done"
        assert seen["ctx"] == ("default", "proj-a", "s-a1")
        assert seen["chain"] == (("default", "", "u1"), ("default", "proj-a", "s-a1"))
        # 外层上下文未被污染
        assert get_active_chat_ctx() == ("default", "", "u1")
        assert get_active_llm_session() == "default::u1"
        assert get_session_call_chain() == ()
    finally:
        set_active_llm_session(None)
        reset_active_chat_ctx(outer_tok)


@pytest.mark.asyncio
async def test_progress_tracked_from_events(sessions_by_project):
    gate = asyncio.Event()

    async def _run(**kw):
        cb = kw.get("broadcast_fn")
        await cb("default", "s-a1", {"type": "run_started"}, "proj-a")
        await cb("default", "s-a1", {"type": "tool_start", "tool": "grep"}, "proj-a")
        await cb("default", "s-a1", {"type": "text_delta", "text": "正在看日志…"}, "proj-a")
        await gate.wait()
        return {"reply": "ok", "stopped_reason": "no_tool_calls"}

    async def _noop_broadcast(*a, **k):
        return None

    r = await sc.call_session(**_call_kwargs(wait_seconds=1, broadcast_fn=_noop_broadcast, run_turn=_run))
    assert r["status"] == "timeout"
    prog = r["progress"]
    assert prog["last_tool"] == "grep"
    assert prog["last_text"] == "正在看日志…"
    assert prog["tool_calls"] == 1
    assert prog["phase"] in ("running", "finalizing")
    gate.set()


# ── list_sessions ──────────────────────────────────────


def test_list_sessions_filters_and_busy(sessions_by_project, stored_sessions):
    from codeagent.server import _running_add, _running_discard

    mkey = sc._memkey("default", "s-a1", "proj-a")
    _running_add(mkey)
    try:
        out = sc.list_sessions(("default", "", "u1"), project_id="proj-a")
        by_id = {r["session_id"]: r for r in out["sessions"]}
        assert by_id["s-a1"]["busy"] is True and by_id["s-a2"]["busy"] is False
        assert by_id["s-a1"]["project_name"] == "项目A"

        out = sc.list_sessions(("default", "", "u1"), query="日志")
        assert [r["session_id"] for r in out["sessions"]] == ["s-a1"]

        out = sc.list_sessions(("default", "", "u1"))
        assert {r["project_id"] for r in out["sessions"]} == {"proj-a", "proj-b", ""}
        unassigned = [r for r in out["sessions"] if r["session_id"] == "u1"][0]
        assert unassigned["project_id"] == "" and unassigned["project_name"] == "未分类"

        out = sc.list_sessions(("default", "", "u1"), limit=1)
        assert len(out["sessions"]) == 1
    finally:
        _running_discard(mkey)


def test_get_status_by_session_idle(sessions_by_project):
    st = asyncio.run(sc.get_status(("default", "", "u1"), project_id="proj-a", session_id="s-a1"))
    assert st == {"status": "idle", "running": False, "active_call_id": None, "progress": None}


# ── project_create / session_create ─────────────────────


@pytest.mark.asyncio
async def test_create_project_and_session_tools(monkeypatch, sessions_by_project):
    import re
    from pathlib import Path

    from seed_tools import session_tools as st

    import seed.core.llm_sess as ls
    import seed.core.proj_reg as pr
    from seed.core.agent_context import reset_active_chat_ctx, set_active_chat_ctx
    from seed.integrations.session_bus import register_session_bus

    created: dict = {}

    def _fake_create(aid, name, path=""):
        row = {"id": "proj-new", "name": name, "path": path,
               "created_at": "t", "updated_at": "t"}
        created["project"] = row
        return row

    persisted: list = []

    def _fake_persist(sess, agent_id=None):
        persisted.append((sess, agent_id))
        return Path("/nonexistent/fake.json")

    monkeypatch.setattr(pr, "create_project", _fake_create)
    monkeypatch.setattr(ls, "persist_chat_session", _fake_persist)

    bus = CodeAgentSessionBus(run_turn=_ok_turn())
    register_session_bus(bus)
    tok = set_active_chat_ctx("default", "proj-a", "s-a1")
    try:
        out = json.loads(await st.project_create("新项目", "/tmp/newproj"))
        assert out["status"] == "ok"
        assert out["project"]["name"] == "新项目"
        assert out["project"]["path"] == "/tmp/newproj"
        assert created["project"]["id"] == "proj-new"

        out = json.loads(await st.session_create(project_id="proj-a", title="子任务"))
        assert out["status"] == "ok"
        assert out["project_id"] == "proj-a"
        assert out["project_name"] == "项目A"
        assert out["title"] == "子任务"
        assert re.match(r"^[A-Za-z0-9_.:-]{1,128}$", out["session_id"])
        sess, aid = persisted[-1]
        assert aid == "default"
        assert (sess.metadata or {}).get("display_title") == "子任务"
        assert (sess.metadata or {}).get("project_id") == "proj-a"

        # 不传 project_id → 默认调用方所在项目
        out = json.loads(await st.session_create(title="默认归属"))
        assert out["status"] == "ok" and out["project_id"] == "proj-a"

        # 未分类
        out = json.loads(await st.session_create(project_id="__unassigned__"))
        assert out["status"] == "ok" and out["project_id"] == "__unassigned__"

        # 项目不存在 → 拒绝
        out = json.loads(await st.session_create(project_id="nope"))
        assert out["status"] == "rejected" and out["error"] == "project_not_found"

        # 空名 → 拒绝
        out = json.loads(await st.project_create("   "))
        assert out["status"] == "rejected" and out["error"] == "empty_name"

        # 名太长 → 拒绝
        out = json.loads(await st.project_create("x" * 200))
        assert out["status"] == "rejected" and out["error"] == "name_too_long"
    finally:
        register_session_bus(None)
        reset_active_chat_ctx(tok)


@pytest.mark.asyncio
async def test_create_tools_reject_without_ctx_or_bus(sessions_by_project):
    from seed_tools import session_tools as st

    from seed.core.agent_context import reset_active_chat_ctx, set_active_chat_ctx
    from seed.integrations.session_bus import register_session_bus

    out = json.loads(await st.project_create("x"))
    assert out["status"] == "rejected" and out["error"] == "no_active_chat_ctx"
    out = json.loads(await st.session_create())
    assert out["status"] == "rejected" and out["error"] == "no_active_chat_ctx"

    tok = set_active_chat_ctx("default", "proj-a", "s-a1")
    try:
        register_session_bus(None)
        out = json.loads(await st.project_create("x"))
        assert out["error"] == "session_bus_unavailable"
        out = json.loads(await st.session_create())
        assert out["error"] == "session_bus_unavailable"
    finally:
        reset_active_chat_ctx(tok)


# ── 结果契约 / 幂等 key ────────────────────────────────


def _contract_reply(body: str, payload: dict | None = None) -> str:
    if payload is None:
        payload = {
            "files_changed": ["a.py"],
            "verified": True,
            "artifacts": ["logs/x.log"],
            "unfinished": ["补测试"],
        }
    return body + "\n\n```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"


@pytest.mark.asyncio
async def test_call_contract_injected_and_parsed(sessions_by_project):
    seen: dict = {}

    async def _run(**kw):
        seen.update(kw)
        return {"reply": _contract_reply("做完了"), "tools_used": ["file_edit"], "stopped_reason": "no_tool_calls"}

    res = await sc.call_session(**_call_kwargs(run_turn=_run))
    assert res["status"] == "done"
    assert res["contract_ok"] is True and res["contract_error"] == ""
    assert res["structured"] == {
        "files_changed": ["a.py"],
        "verified": True,
        "artifacts": ["logs/x.log"],
        "unfinished": ["补测试"],
    }
    assert "[结果契约]" in seen["user_msg"]["content"]


@pytest.mark.asyncio
async def test_call_contract_missing_fields_and_none_mode(sessions_by_project):
    seen: dict = {}

    async def _run(**kw):
        seen.update(kw)
        return {
            "reply": _contract_reply("做完了", {"files_changed": ["a.py"]}),
            "stopped_reason": "no_tool_calls",
        }

    res = await sc.call_session(**_call_kwargs(run_turn=_run))
    assert res["contract_ok"] is False
    assert res["contract_error"] == "missing_fields: verified,artifacts,unfinished"
    assert res["structured"] == {
        "files_changed": ["a.py"],
        "verified": False,
        "artifacts": [],
        "unfinished": [],
    }

    res2 = await sc.call_session(
        **_call_kwargs(session_id="s-a2", run_turn=_run, result_contract="none")
    )
    assert res2["structured"] is None and res2["contract_ok"] is False
    assert "[结果契约]" not in seen["user_msg"]["content"]


@pytest.mark.asyncio
async def test_call_contract_no_json_block(sessions_by_project):
    async def _run(**kw):
        return {"reply": "就是一段自然语言", "stopped_reason": "no_tool_calls"}

    res = await sc.call_session(**_call_kwargs(run_turn=_run))
    assert res["structured"] is None
    assert res["contract_ok"] is False and res["contract_error"] == "no_json_block"


@pytest.mark.asyncio
async def test_call_contract_parsed_from_full_reply_before_truncation(sessions_by_project):
    async def _run(**kw):
        return {"reply": "长" * 9000 + "\n" + _contract_reply(""), "stopped_reason": "no_tool_calls"}

    res = await sc.call_session(**_call_kwargs(run_turn=_run))
    assert res["truncated"] is True and len(res["reply"]) == sc.MAX_REPLY_CHARS
    assert res["contract_ok"] is True
    assert res["structured"]["verified"] is True


@pytest.mark.asyncio
async def test_idempotency_key_replays_finished_call(sessions_by_project):
    calls = {"n": 0}

    async def _run(**kw):
        calls["n"] += 1
        return {"reply": "只跑一次", "stopped_reason": "no_tool_calls"}

    first = await sc.call_session(**_call_kwargs(run_turn=_run, idempotency_key="task-1"))
    assert first["status"] == "done" and first["idempotent_replay"] is False
    again = await sc.call_session(**_call_kwargs(run_turn=_run, idempotency_key="task-1"))
    assert calls["n"] == 1
    assert again["call_id"] == first["call_id"]
    assert again["status"] == "done" and again["reply"] == "只跑一次"
    assert again["idempotent_replay"] is True

    conflict = await sc.call_session(**_call_kwargs(session_id="s-a2", run_turn=_run, idempotency_key="task-1"))
    assert conflict["status"] == "rejected" and conflict["error"] == "idempotency_conflict"


@pytest.mark.asyncio
async def test_idempotency_key_joins_running_call(sessions_by_project):
    gate = asyncio.Event()
    calls = {"n": 0}

    async def _run(**kw):
        calls["n"] += 1
        await gate.wait()
        return {"reply": "后台完成", "stopped_reason": "no_tool_calls"}

    r1 = await sc.call_session(**_call_kwargs(wait_seconds=0, run_turn=_run, idempotency_key="k-run"))
    assert r1["status"] == "running"
    await asyncio.sleep(0.01)  # 让内层 turn 真正跑起来
    assert calls["n"] == 1
    r2 = await sc.call_session(**_call_kwargs(wait_seconds=0, run_turn=_run, idempotency_key="k-run"))
    assert r2["call_id"] == r1["call_id"] and r2["status"] == "running"
    assert r2["idempotent_replay"] is True
    assert calls["n"] == 1

    gate.set()
    r3 = await sc.call_session(**_call_kwargs(wait_seconds=3, run_turn=_run, idempotency_key="k-run"))
    assert r3["status"] == "done" and r3["reply"] == "后台完成"
    assert r3["idempotent_replay"] is True and calls["n"] == 1


@pytest.mark.asyncio
async def test_idempotency_key_and_contract_validation(sessions_by_project):
    async def _run(**kw):
        return {"reply": "ok", "stopped_reason": "no_tool_calls"}

    bad_key = await sc.call_session(**_call_kwargs(run_turn=_run, idempotency_key="has space!"))
    assert bad_key["status"] == "rejected" and bad_key["error"] == "invalid_idempotency_key"
    bad_contract = await sc.call_session(**_call_kwargs(run_turn=_run, result_contract="weird"))
    assert bad_contract["status"] == "rejected" and bad_contract["error"] == "invalid_result_contract"


@pytest.mark.asyncio
async def test_tool_passes_idempotency_and_contract(sessions_by_project):
    from seed_tools import session_tools as st

    from seed.core.agent_context import reset_active_chat_ctx, set_active_chat_ctx
    from seed.integrations.session_bus import register_session_bus

    calls = {"n": 0}

    async def _run(**kw):
        calls["n"] += 1
        return {"reply": _contract_reply("ok"), "stopped_reason": "no_tool_calls"}

    bus = CodeAgentSessionBus(run_turn=_run)
    register_session_bus(bus)
    tok = set_active_chat_ctx("default", "proj-b", "s-b1")
    try:
        a = json.loads(
            await st.session_message("proj-a", "s-a1", "干活", wait_seconds=5, idempotency_key="tool-key-1")
        )
        b = json.loads(
            await st.session_message("proj-a", "s-a1", "干活", wait_seconds=5, idempotency_key="tool-key-1")
        )
        assert a["status"] == "done" and a["contract_ok"] is True
        assert a["structured"]["files_changed"] == ["a.py"]
        assert b["call_id"] == a["call_id"] and b["idempotent_replay"] is True
        assert calls["n"] == 1
    finally:
        register_session_bus(None)
        reset_active_chat_ctx(tok)
