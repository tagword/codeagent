"""宿主适配：把 codeagent 的 chat 管道接到 seed 的 session bus 注入点。

``seed`` / ``seed-tools`` 不能反向依赖 codeagent，因此由 ``app_factory``
的 lifespan 注册本适配器（``register_session_bus(CodeAgentSessionBus(...))``），
工具侧只认 ``seed.integrations.session_bus.get_session_bus()``。
"""
from __future__ import annotations

import logging
import os
from collections.abc import Awaitable
from typing import Any, Callable

logger = logging.getLogger(__name__)

_DISABLED_ENV = ("CODEAGENT_SESSION_CALL_DISABLED", "SEED_SESSION_CALL_DISABLED")


def session_calls_disabled() -> bool:
    return any(os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on") for name in _DISABLED_ENV)


class CodeAgentSessionBus:
    """seed SessionBus 协议的 codeagent 实现。"""

    def __init__(
        self,
        *,
        broadcast_fn: Callable[..., Awaitable[None]] | None = None,
        run_turn: Callable[..., Awaitable[dict]] | None = None,
    ) -> None:
        self._broadcast_fn = broadcast_fn
        self._run_turn = run_turn

    async def _broadcast(self, aid: str, sid: str, payload: dict, pid: str = "") -> None:
        if self._broadcast_fn is None:
            return
        await self._broadcast_fn(aid, sid, payload, pid)

    # ── SessionBus protocol ──

    def list_sessions(
        self,
        *,
        caller: tuple[str, str, str],
        project_id: str = "",
        query: str = "",
        limit: int = 30,
        include_archived: bool = False,
    ) -> dict[str, Any]:
        from codeagent.runtime.session_call import list_sessions

        return list_sessions(
            caller,
            project_id=project_id,
            query=query,
            limit=limit,
            include_archived=include_archived,
        )

    def archive_session(
        self,
        *,
        caller: tuple[str, str, str],
        session_id: str,
        project_id: str = "",
        archived: bool = True,
    ) -> dict[str, Any]:
        from codeagent.runtime.session_call import archive_session

        return archive_session(caller, session_id=session_id, project_id=project_id, archived=archived)

    def create_project(
        self,
        *,
        caller: tuple[str, str, str],
        name: str,
        path: str = "",
    ) -> dict[str, Any]:
        from codeagent.runtime.session_call import create_project

        return create_project(caller, name=name, path=path)

    def create_session(
        self,
        *,
        caller: tuple[str, str, str],
        project_id: str = "",
        title: str = "",
    ) -> dict[str, Any]:
        from codeagent.runtime.session_call import create_session

        return create_session(caller, project_id=project_id, title=title)

    async def call(
        self,
        *,
        caller: tuple[str, str, str],
        project_id: str,
        session_id: str,
        message: str,
        wait_seconds: int = 60,
        max_tool_rounds: int = 12,
        on_timeout: str = "keep",
        busy_policy: str = "reject",
        idempotency_key: str = "",
        result_contract: str = "default",
    ) -> dict[str, Any]:
        if session_calls_disabled():
            return {"status": "rejected", "error": "session_calls_disabled", "call_id": ""}
        from codeagent.runtime.session_call import call_session

        agent_id, caller_pid, caller_sid = caller
        return await call_session(
            agent_id=agent_id,
            caller_project_id=caller_pid,
            caller_session_id=caller_sid,
            project_id=project_id,
            session_id=session_id,
            message=message,
            wait_seconds=wait_seconds,
            max_tool_rounds=max_tool_rounds,
            on_timeout=on_timeout,
            busy_policy=busy_policy,
            idempotency_key=idempotency_key,
            result_contract=result_contract,
            broadcast_fn=self._broadcast if self._broadcast_fn is not None else None,
            run_turn=self._run_turn,
        )

    async def status(
        self,
        *,
        caller: tuple[str, str, str],
        call_id: str = "",
        project_id: str = "",
        session_id: str = "",
        wait_seconds: int = 0,
    ) -> dict[str, Any]:
        from codeagent.runtime.session_call import get_status

        return await get_status(
            caller,
            call_id=call_id,
            project_id=project_id,
            session_id=session_id,
            wait_seconds=wait_seconds,
        )

    async def cancel(
        self,
        *,
        caller: tuple[str, str, str],
        call_id: str,
        reason: str = "",
    ) -> dict[str, Any]:
        if session_calls_disabled():
            return {"call_id": call_id, "cancelled": False, "status": "rejected", "error": "session_calls_disabled"}
        from codeagent.runtime.session_call import cancel_call

        return await cancel_call(caller, call_id=call_id, reason=reason)
