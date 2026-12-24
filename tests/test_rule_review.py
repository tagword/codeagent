"""规则复审（codeagent.server.rule_review）测试。"""

from __future__ import annotations

import json

import codeagent.server.rule_review as rr

SAMPLE = """# Project rules

## 证书管理

- 所有域名证书统一为一张 SAN 多域名证书
- 新增子域名：往 certbot-expand.sh 加 -d 行

## nginx

- 主配置是挂载文件
- 主配置是挂载文件
"""


def test_parse_rules_extracts_items_and_sections():
    rules = rr.parse_rules(SAMPLE, scope="global")
    assert [r.rule_id for r in rules] == ["global-1", "global-2", "global-3", "global-4"]
    assert rules[0].section == "证书管理"
    assert rules[2].section == "nginx"
    assert rules[0].line_no == 5


def test_parse_rules_handles_numbered_and_star():
    rules = rr.parse_rules("* a\n1. b\n2) c\n")
    assert [r.text for r in rules] == ["a", "b", "c"]


def test_parse_rules_ignores_plain_paragraphs():
    rules = rr.parse_rules("## 标题\n\n一段说明文字，不是规则。\n\n- 真规则\n")
    assert [r.text for r in rules] == ["真规则"]


def test_review_detects_duplicates():
    rules = rr.parse_rules(SAMPLE)
    review = rr.review_rules(rules)
    assert review.duplicate == ["global-4"]
    assert review.stale == []  # 无 hits 数据 → 不判陈旧


def test_review_detects_stale_by_last_hit():
    rules = rr.parse_rules(SAMPLE)
    now = 1_800_000_000
    hits = {
        "global-1": {"count": 2, "last_hit": now - 10 * 86400},
        "global-2": {"count": 1, "last_hit": now - 200 * 86400},
    }
    review = rr.review_rules(rules, hits=hits, stale_days=90, now=now)
    assert review.stale == ["global-2"]
    assert review.to_dict()["rule_count"] == 4


def test_record_hit_accumulates(tmp_path, monkeypatch):
    monkeypatch.setattr(rr, "_review_dir", lambda aid: tmp_path)
    rr.record_hit("default", "global-1", now=100)
    rr.record_hit("default", "global-1", now=200)
    hits = rr.load_hits("default")
    assert hits["global-1"] == {"count": 2, "last_hit": 200}


def test_load_hits_tolerates_corrupt_file(tmp_path, monkeypatch):
    monkeypatch.setattr(rr, "_review_dir", lambda aid: tmp_path)
    (tmp_path / "hits.json").write_text("{not json", encoding="utf-8")
    assert rr.load_hits("default") == {}


def test_review_agent_rules_writes_report(tmp_path, monkeypatch):
    monkeypatch.setattr(rr, "_review_dir", lambda aid: tmp_path)
    monkeypatch.setattr("codeagent.core.paths.read_global_rules", lambda *a, **k: SAMPLE)
    monkeypatch.setattr("codeagent.core.paths.read_agent_rules", lambda *a, **k: "")
    review = rr.review_agent_rules("default", write=True)
    assert len(review.rules) == 4
    saved = json.loads((tmp_path / "last_review.json").read_text(encoding="utf-8"))
    assert saved["rule_count"] == 4 and saved["duplicate"] == ["global-4"]
