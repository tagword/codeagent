"""Inject project state into system prompt after compact.

状态来源是**项目级**会话状态（``agents/<id>/projects-data/<pid>/state``，
工具侧 state_write / state_read / state_list 写入），而不是旧的 agent 级
``state.md``：同项目内的会话共享，不同项目互不干扰。
"""

from __future__ import annotations

import re
from typing import Any

_STATE_BLOCK_RE = re.compile(
    r"\n+<<<STATE>>>\n.*?\n<<<END_STATE>>>\n?",
    re.DOTALL,
)

EMPTY_HINT = (
    "（本项目暂无会话状态。）用 `state_write` 记录当前进度/交接信息，"
    "用 `state_read(session_id)` / `state_list` 读同项目其它会话的状态。"
)


def inject_state_into_system(
    api_msgs: list[dict[str, Any]],
    agent_id: str,
    project_id: str = "",
    session_id: str = "",
) -> None:
    """After compact, inject the current project's session state into ``api_msgs[0]``."""
    if not api_msgs:
        return

    try:
        from seed.core.project_state import compose_state_text

        state_text = compose_state_text(agent_id, project_id, session_id)
    except Exception:
        return
    if not state_text:
        state_text = EMPTY_HINT

    sys_msg = api_msgs[0]
    content = str(sys_msg.get("content") or "")
    content = _STATE_BLOCK_RE.sub("\n", content).strip()
    sys_msg["content"] = (
        content
        + "\n\n<<<STATE>>>\n"
        "## 当前项目状态\n\n"
        f"{state_text}\n"
        "<<<END_STATE>>>"
    )
