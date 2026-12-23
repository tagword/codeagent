"""全双工语音轮次的输出风格注入（voice_mode）。

用户开车时用语音听回复，不看屏幕 —— 模型必须用口语短句，不能输出 Markdown/代码块/路径。
本文件锁定：指令内容、注入点（只进本轮 system 尾部，不落历史）、HTTP→chat_turn 的字段链路。
"""

from __future__ import annotations

import inspect

from codeagent.server import chat_turn as ct
from codeagent.server import app_factory as af


def test_voice_suffix_asks_for_spoken_style():
    s = ct.VOICE_MODE_SUFFIX
    assert "语音" in s and "口语" in s
    for banned in ("Markdown", "列表", "表格", "代码块", "路径"):
        assert banned in s, f"指令缺少对 {banned} 的约束"
    assert "3~5 句" in s or "简短" in s


def test_voice_mode_appended_to_ephemeral_skills_suffix():
    """追加到 _skills_suffix（每轮重建、不落历史）→ 打字轮次不会继承语音风格。"""
    src = inspect.getsource(ct.run_chat_turn)
    assert "voice_mode: bool = False" in src
    assert "if voice_mode:" in src and "VOICE_MODE_SUFFIX" in src
    assert "build_api_projection_messages(" in src


def test_api_chat_forwards_voice_mode():
    src = inspect.getsource(af)
    assert 'voice_mode=bool(body.get("voice_mode"))' in src
