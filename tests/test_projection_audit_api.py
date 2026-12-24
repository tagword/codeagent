"""WebUI 快照保留策略 API + 统计 helper 单元测试。"""
from __future__ import annotations

from pathlib import Path

from codeagent.core.projection_audit_stats import audit_storage_stats


def test_audit_storage_stats_empty(tmp_path, monkeypatch):
    import codeagent.core.projection_audit_stats as mod

    monkeypatch.setattr(mod, "_audit_roots", lambda: [tmp_path / "nope"])
    st = audit_storage_stats()
    assert st["sessions"] == 0
    assert st["files"] == 0
    assert st["bytes"] == 0


def test_audit_storage_stats_counts(tmp_path, monkeypatch):
    import codeagent.core.projection_audit_stats as mod

    root = tmp_path / "_audit"
    (root / "sess-a").mkdir(parents=True)
    (root / "sess-a" / "00000001-chat-r001.json").write_text("x" * 10)
    (root / "sess-a" / "index.jsonl").write_text("{}\n")
    (root / "sess-b").mkdir()
    (root / "sess-b" / "00000001-chat-r001.json").write_text("y" * 20)
    monkeypatch.setattr(mod, "_audit_roots", lambda: [root])

    st = audit_storage_stats()
    assert st["sessions"] == 2
    assert st["files"] == 2
    assert st["bytes"] == 30


def test_routes_registered():
    from codeagent.server.webui_handlers_envllm import build_envllm_routes

    routes = build_envllm_routes(Path("/tmp"))
    paths = {r.path for r in routes}
    assert "/projection-audit" in paths
    assert "/projection-audit/prune" in paths
