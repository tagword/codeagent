"""规则复审 — 防止 rules.md 只增不减（Gas Town 教训）。

为什么需要
----------
Steve Yegge 的 Gas Town 教训之一：**垃圾山来自决策记录**。
每句话都被记成长期规则、只增不减，最后 2000 项待办里"没有一件事被允许做"。

本模块给 ``.codeagent/rules.md`` 与 ``.codeagent/{agent_id}/rules.md``
做**可审计的复审**：
- 每条规则有唯一 id、命中次数（hit_count）、最近命中时间；
- 长期未命中的规则标记 ``stale``，由人工确认后归档（不自动删除）；
- 复审结果落盘 ``<agent>/rule_review/last_review.json``，可追溯。

设计原则
--------
- **只读规则文件**：本模块绝不改写 rules.md，只产出建议（归档清单）。
- **零侵入**：纯新增模块，不改 chat 主循环 / seed 内核。
- **可测试**：核心是纯函数（parse_rules / review_rules），不依赖 LLM。
"""

from __future__ import annotations

import contextlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 规则条目：以 "- " 或 "* " 或 "1. " 开头的行（markdown 列表项）
_RULE_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?P<body>.+?)\s*$")
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(?P<title>.+?)\s*$")

# 复审阈值：超过这么多天没被命中 → 建议归档
DEFAULT_STALE_DAYS = 90


@dataclass
class Rule:
    """一条规则条目。"""

    rule_id: str          # 稳定 id（文件内序号，如 "global-3"）
    text: str             # 规则正文
    scope: str = "global"  # global | agent
    section: str = ""     # 所属小节标题
    line_no: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "text": self.text,
            "scope": self.scope,
            "section": self.section,
            "line_no": self.line_no,
        }


@dataclass
class RuleReview:
    """一次复审的结果。"""

    rules: list[Rule] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)      # 建议归档的 rule_id
    duplicate: list[str] = field(default_factory=list)  # 重复的 rule_id（保留首次出现）
    generated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "rule_count": len(self.rules),
            "stale": self.stale,
            "duplicate": self.duplicate,
            "rules": [r.to_dict() for r in self.rules],
        }


def parse_rules(text: str, *, scope: str = "global") -> list[Rule]:
    """把 markdown 规则文本解析成 Rule 列表（只认列表项，忽略标题/空行）。"""
    rules: list[Rule] = []
    section = ""
    for i, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if not line.strip():
            continue
        m = _HEADING_RE.match(line)
        if m:
            section = m.group("title").strip()
            continue
        m = _RULE_RE.match(line)
        if not m:
            continue
        body = m.group("body").strip()
        if not body:
            continue
        rules.append(
            Rule(
                rule_id=f"{scope}-{len(rules) + 1}",
                text=body,
                scope=scope,
                section=section,
                line_no=i,
            )
        )
    return rules


def _norm(text: str) -> str:
    """归一化用于查重：去掉空白与标点差异。"""
    return re.sub(r"[\s`*_~，。、；：！？,.;:!?（）()\[\]【】]+", "", text).lower()


def review_rules(
    rules: list[Rule],
    *,
    hits: dict[str, dict[str, Any]] | None = None,
    stale_days: int = DEFAULT_STALE_DAYS,
    now: float | None = None,
) -> RuleReview:
    """复审规则：找出重复项与长期未命中的陈旧项。

    ``hits`` 形如 ``{rule_id: {"count": 3, "last_hit": 1700000000}}``；
    未提供时全部规则视为"未命中过"（仅做查重，不判陈旧——没有数据不下结论）。
    """
    now = time.time() if now is None else now
    review = RuleReview(
        rules=list(rules),
        generated_at=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)),
    )

    seen: dict[str, str] = {}
    for r in rules:
        key = _norm(r.text)
        if key in seen:
            review.duplicate.append(r.rule_id)
        else:
            seen[key] = r.rule_id

    if hits is not None:
        cutoff = now - stale_days * 86400
        for r in rules:
            h = hits.get(r.rule_id)
            last_hit = (h or {}).get("last_hit") or 0
            if last_hit and last_hit < cutoff:
                review.stale.append(r.rule_id)
    return review


# ── 落盘 ────────────────────────────────────────────────────────


def _review_dir(agent_id: str) -> Path:
    from seed.core.paths import agent_home

    d = agent_home(agent_id) / "rule_review"
    d.mkdir(parents=True, exist_ok=True)
    return d


def hits_path(agent_id: str) -> Path:
    return _review_dir(agent_id) / "hits.json"


def load_hits(agent_id: str) -> dict[str, dict[str, Any]]:
    p = hits_path(agent_id)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def record_hit(agent_id: str, rule_id: str, *, now: float | None = None) -> None:
    """记录一条规则被命中（供后续复审判断是否陈旧）。"""
    hits = load_hits(agent_id)
    cur = hits.get(rule_id) or {}
    hits[rule_id] = {
        "count": int(cur.get("count") or 0) + 1,
        "last_hit": int(now if now is not None else time.time()),
    }
    with contextlib.suppress(Exception):
        hits_path(agent_id).write_text(
            json.dumps(hits, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def review_agent_rules(
    agent_id: str,
    *,
    stale_days: int = DEFAULT_STALE_DAYS,
    write: bool = True,
) -> RuleReview:
    """读 global + agent 两份 rules.md 并复审；结果写 last_review.json。"""
    from codeagent.core.paths import read_agent_rules, read_global_rules

    rules = parse_rules(read_global_rules(), scope="global")
    rules += parse_rules(read_agent_rules(agent_id), scope="agent")
    review = review_rules(rules, hits=load_hits(agent_id), stale_days=stale_days)
    if write:
        with contextlib.suppress(Exception):
            (_review_dir(agent_id) / "last_review.json").write_text(
                json.dumps(review.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    return review
