"""Inject project state into system prompt after compact.

两层状态都会注入：

1. **项目状态**（共享）：``agents/<id>/projects-data/<pid>/state``，
   由 state_write / state_read / state_list 读写，同项目内所有会话共享。
2. **项目内 agent 工作状态**（各 agent 独立）：
   ``<project_root>/.codeagent/<agent_id>/state.md``，
   相当于该 agent 在这个项目里的「工作目录状态」，多 agent 同项目协作时互不覆盖。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_STATE_BLOCK_RE = re.compile(
    r"\n+<<<STATE>>>\n.*?\n<<<END_STATE>>>\n?",
    re.DOTALL,
)

EMPTY_HINT = (
    "（本项目暂无会话状态。）用 `state_write` 记录当前进度/交接信息，"
    "用 `state_read(session_id)` / `state_list` 读同项目其它会话的状态。"
)

AGENT_STATE_HINT = (
    "（本 Agent 尚未在该项目写入 `.codeagent/<agent_id>/state.md`。）"
)


def _read_agent_work_state(agent_id: str, project_id: str) -> str:
    """Read ``<project_root>/.codeagent/<agent_id>/state.md`` (project 内该 agent 的工作状态)."""
    root = ""
    if project_id:
        try:
            from seed.core.proj_reg import resolve_project_path

            root = resolve_project_path(agent_id, project_id) or ""
        except Exception:
            root = ""
    try:
        from codeagent.core.paths import read_state_file

        txt = read_state_file(agent_id, Path(root)) if root else read_state_file(agent_id)
    except Exception:
        return ""
    return (txt or "").strip()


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

    agent_state = _read_agent_work_state(agent_id, project_id) or AGENT_STATE_HINT

    sys_msg = api_msgs[0]
    content = str(sys_msg.get("content") or "")
    content = _STATE_BLOCK_RE.sub("\n", content).strip()
    sys_msg["content"] = (
        content
        + "\n\n<<<STATE>>>\n"
        "## 当前项目状态\n\n"
        f"{state_text}\n\n"
        f"## 本 Agent 在该项目的工作状态（.codeagent/{agent_id}/state.md）\n\n"
        f"{agent_state}\n"
        "<<<END_STATE>>>"
    )
