"""未分类会话（__unassigned__）WS 事件对齐回归测试。

历史 bug：
    前端在「未分类」项目下用 ``project_id=__unassigned__`` 注册 WS，
    服务端 ``chat_turn`` 广播用的是归一化后的 ``project_id=""``，
    两侧 ``_memkey`` 不同（``aid::__unassigned__::sid`` vs ``aid::sid``），
    未分类会话收不到任何 text_delta / run_started / run_finished 事件
    （流式输出、运行状态、停止按钮全部失灵）。

修复：WS 注册侧与广播侧统一走 ``normalize_session_project_id``。
"""
from __future__ import annotations

import inspect

from codeagent.server import _memkey
from codeagent.server.app_factory import create_app, normalize_session_project_id


def test_normalize_maps_unassigned_to_empty():
    assert normalize_session_project_id("__unassigned__") == ""
    assert normalize_session_project_id("  __unassigned__  ") == ""


def test_normalize_passes_through_real_projects():
    assert normalize_session_project_id("proj-A") == "proj-A"
    assert normalize_session_project_id("") == ""
    assert normalize_session_project_id(None) == ""
    assert normalize_session_project_id("   ") == ""


def test_ws_key_matches_broadcast_key_for_unassigned():
    """未分类：前端 __unassigned__ 注册 key 必须等于服务端广播 key。"""
    reg_key = _memkey("default", "sid-1", normalize_session_project_id("__unassigned__"))
    cast_key = _memkey("default", "sid-1", normalize_session_project_id(""))
    assert reg_key == cast_key == "default::sid-1"

    # 项目会话：真实 project_id 原样透传，不归一化
    assert _memkey("default", "sid-1", normalize_session_project_id("proj-A")) == "default::proj-A::sid-1"
    # 未分类 key 不能与项目 key 相同（防串台）
    assert reg_key != _memkey("default", "sid-1", "proj-A")


def test_websocket_endpoint_normalizes_project_id():
    """守卫：websocket_chat 注册 WS 前必须归一化 project_id。"""
    src = inspect.getsource(create_app)
    assert 'normalize_session_project_id(websocket.query_params.get("project_id"))' in src, (
        "websocket_chat 必须归一化 project_id，否则未分类会话收不到 WS 事件"
    )


def test_broadcast_normalizes_project_id():
    """守卫：广播侧同样归一化，任一侧传入 __unassigned__ 都能对上。"""
    src = inspect.getsource(create_app)
    assert "normalize_session_project_id(pid)" in src, (
        "_broadcast_session_event 必须归一化 project_id"
    )
