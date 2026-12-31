"""codeagent.runtime.compact_state 单元测试。

覆盖 inject_state_into_system：项目级会话状态注入 system prompt 的格式、
旧 block 替换、空状态给提示。状态文本用 monkeypatch 隔离。
"""
import codeagent.runtime.compact_state as cs


def _patch_state(monkeypatch, text=""):
    monkeypatch.setattr(
        "seed.core.project_state.compose_state_text",
        lambda agent_id, project_id="", session_id="", **kw: text,
    )


def test_empty_messages_noop(monkeypatch):
    _patch_state(monkeypatch, "some state")
    msgs = []
    cs.inject_state_into_system(msgs, "copy1")
    assert msgs == []


def test_no_state_injects_hint(monkeypatch):
    _patch_state(monkeypatch, "")
    msgs = [{"role": "system", "content": "原始提示"}]
    cs.inject_state_into_system(msgs, "copy1", "p1", "s1")
    content = msgs[0]["content"]
    assert content.startswith("原始提示")
    assert "<<<STATE>>>" in content and cs.EMPTY_HINT in content


def test_inject_appends_state_block(monkeypatch):
    _patch_state(monkeypatch, "当前进度：第 5 步")
    msgs = [{"role": "system", "content": "原始提示"}]
    cs.inject_state_into_system(msgs, "copy1")
    content = msgs[0]["content"]
    assert content.startswith("原始提示")
    assert "<<<STATE>>>" in content
    assert "<<<END_STATE>>>" in content
    assert "当前进度：第 5 步" in content


def test_inject_replaces_old_state_block(monkeypatch):
    old = "原始提示\n\n<<<STATE>>>\n旧状态\n<<<END_STATE>>>"
    _patch_state(monkeypatch, "新状态")
    msgs = [{"role": "system", "content": old}]
    cs.inject_state_into_system(msgs, "copy1")
    content = msgs[0]["content"]
    assert "旧状态" not in content
    assert "新状态" in content
    assert content.count("<<<STATE>>>") == 1
    assert content.count("<<<END_STATE>>>") == 1


def test_inject_first_msg_is_system(monkeypatch):
    _patch_state(monkeypatch, "state-x")
    msgs = [{"role": "system", "content": "提示"}, {"role": "user", "content": "hi"}]
    cs.inject_state_into_system(msgs, "copy1")
    assert "<<<STATE>>>" in msgs[0]["content"]
    assert "<<<STATE>>>" not in str(msgs[1].get("content") or "")


def test_inject_passes_project_and_session(monkeypatch):
    seen = {}

    def fake(agent_id, project_id="", session_id="", **kw):
        seen.update(agent_id=agent_id, project_id=project_id, session_id=session_id)
        return "st"

    monkeypatch.setattr("seed.core.project_state.compose_state_text", fake)
    msgs = [{"role": "system", "content": "p"}]
    cs.inject_state_into_system(msgs, "default", "proj1", "sess1")
    assert seen == {"agent_id": "default", "project_id": "proj1", "session_id": "sess1"}


def test_inject_state_with_special_chars(monkeypatch):
    _patch_state(monkeypatch, "含 <<<STATE>>> 字面量也不该破坏")
    msgs = [{"role": "system", "content": "p"}]
    cs.inject_state_into_system(msgs, "copy1")
    assert "<<<STATE>>>" in msgs[0]["content"]


def test_inject_includes_project_agent_work_state(monkeypatch, tmp_path):
    """两层状态都注入：项目状态 + 项目内该 agent 的工作状态。"""
    _patch_state(monkeypatch, "项目状态内容")
    (tmp_path / ".codeagent" / "copy1").mkdir(parents=True)
    (tmp_path / ".codeagent" / "copy1" / "state.md").write_text("agent 工作进度-42", encoding="utf-8")
    monkeypatch.setattr("seed.core.proj_reg.resolve_project_path", lambda aid, pid: str(tmp_path))

    msgs = [{"role": "system", "content": "提示"}]
    cs.inject_state_into_system(msgs, "copy1", "p1", "s1")
    content = msgs[0]["content"]
    assert "项目状态内容" in content
    assert "agent 工作进度-42" in content
    assert ".codeagent/copy1/state.md" in content


def test_inject_agent_state_hint_when_missing(monkeypatch, tmp_path):
    _patch_state(monkeypatch, "项目状态内容")
    monkeypatch.setattr("seed.core.proj_reg.resolve_project_path", lambda aid, pid: str(tmp_path))

    msgs = [{"role": "system", "content": "提示"}]
    cs.inject_state_into_system(msgs, "copy1", "p1", "s1")
    assert cs.AGENT_STATE_HINT in msgs[0]["content"]
