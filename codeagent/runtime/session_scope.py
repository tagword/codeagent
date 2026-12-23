"""会话归属 project_id 的归一化（runtime / server 共用）。

「未分类」在磁盘与内存里都是空串 ``""``；前端/接口有时传
``__unassigned__``。WS 注册 key、会话缓存 key、session 调用目标定位
必须使用同一套归一化，否则同一条消息会落到不同 key 上。
"""
from __future__ import annotations

from typing import Any

UNASSIGNED = "__unassigned__"


def normalize_session_project_id(raw: Any) -> str:
    """归一化 project_id：``__unassigned__`` → ``""``，其余原样（去空白）。"""
    pid = str(raw or "").strip()
    if not pid:
        return ""
    try:
        from codeagent.server.webui_api_app import _resolve_project_id

        return _resolve_project_id(pid)
    except Exception:
        return "" if pid == UNASSIGNED else pid
