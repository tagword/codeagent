"""会话观测：per-call trace + list_sessions 的上下文占用读数 + list_agents description。"""
from __future__ import annotations

from pathlib import Path

from codeagent.runtime import agent_bootstrap
from codeagent.runtime import session_call as sc


def test_trace_append_writes_and_caps(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "_traces_dir", lambda agent_id: tmp_path)
    monkeypatch.setattr(sc, "MAX_TRACE_LINES", 2)
    rec = sc.CallRecord(call_id="sc-test0001", agent_id="default", caller_pid="", caller_sid="s1",
                        target_pid="", target_sid="s2")
    sc._trace_append(rec, "run_started")
    sc._trace_append(rec, "tool_start", tool="file_read")
    sc._trace_append(rec, "finished", status="done")  # 超出上限 → 不写
    lines = (tmp_path / "sc-test0001.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    assert '"tool_start"' in lines[1] and rec.trace_lines == 2


def test_list_sessions_includes_context_usage_readout(monkeypatch):
    fake_rows = [
        {"session_id": "s1", "project_id": "p1", "display_title": "t1", "updated_at": "2026-12-31",
         "message_count": 3, "preview": "hi",
         "context_usage": {"prompt_tokens": 800, "peak_prompt_tokens": 1000,
                           "context_limit": 4000, "compact_min_tokens": 3000}},
        {"session_id": "s2", "project_id": "p1", "display_title": "t2", "updated_at": "2026-12-31",
         "message_count": 0, "preview": ""},
    ]
    import seed.core.llm_sess as ls
    monkeypatch.setattr(ls, "list_stored_sessions_meta", lambda **kwargs: fake_rows)
    monkeypatch.setattr(sc, "_project_names", lambda agent_id: {"p1": "P1"})

    out = sc.list_sessions(("default", "", "me"), project_id="p1", limit=10)
    rows = {r["session_id"]: r for r in out["sessions"]}
    assert rows["s1"]["context_tokens"] == 1000
    assert rows["s1"]["context_limit"] == 4000
    assert rows["s1"]["context_pct"] == 25.0
    assert rows["s1"]["compact_min_tokens"] == 3000
    assert rows["s2"]["context_tokens"] == 0 and rows["s2"]["context_pct"] is None


def test_agent_description_from_identity(tmp_path, monkeypatch):
    persona = tmp_path / "persona"
    persona.mkdir()
    (persona / "identity.md").write_text("# Identity\n\n**你是谁**：**调度者** Agent — 派活方\n", encoding="utf-8")
    import seed.core.paths as sp
    monkeypatch.setattr(sp, "agent_home", lambda aid: tmp_path)
    desc = agent_bootstrap._agent_description("default")
    assert desc == "你是谁：调度者 Agent — 派活方"
    monkeypatch.setattr(sp, "agent_home", lambda aid: Path(tmp_path / "nope"))
    assert agent_bootstrap._agent_description("default") == ""
