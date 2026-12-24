"""任务派发器 — 让主 Agent 把活派给副本，自己只做调度与验收。

为什么需要（Gas Town 教训，2026-11-25 演讲）
--------------------------------------------
Steve Yegge 把"Agent 管 Agent"的软件工厂用到真实产品上，暴露三个问题：
1. **编排系统本身变成怪物** —— 他前两次搭编排都造出难以维护的单体；
2. **每日 50-100 个功能，用户跟不上** —— 产能过剩，路线图失控；
3. **垃圾山来自决策记录** —— 每句话都被记成长期规则，只增不减，
   最后 2000 项待办里"没有一件事被允许做"。

对本项目的映射：
- 编排层必须**薄**：一个派发器 + 一个 worker，不做工作流引擎；
- 产能必须有**闸门**：批量上限（max_tasks）+ 成本上限（max_tokens）；
- 规则必须有**复审**：见 ``codeagent/server/rule_review.py``。

设计原则
--------
- **零侵入**：不改 chat 主循环，不改 seed 内核；纯新增模块。
- **隔离**：副本走独立 session（``delegate-<agent>-<seq>``），不污染主对话。
- **可验收**：每个任务返回结构化结果（status / reply / tools / usage），
  主 Agent 据此判断"活干完没有"，而不是靠猜。
- **可审计**：每次派发写一行 JSONL 到 ``<agent>/dispatch/runs.jsonl``。

与 ``LLMWorkerHandle`` 的关系
-----------------------------
``LLMWorkerHandle``（``runtime/agent_handle.py``）是给 seed 的
``AgentRegistry`` 用的"同进程 agent 句柄"，供 ``call_agent`` / ``dispatch``
工具调用；本模块是**宿主侧**的派发器，额外负责：批量闸门、成本累计、
结果落盘、并行执行。两者共用 ``LLMWorker`` 作为执行载体。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ── 默认闸门（可用环境变量覆盖，见 env.py）──────────────────────
DEFAULT_MAX_TASKS = 5          # 单次派发最多几个任务
DEFAULT_MAX_TOKENS = 400_000   # 单次派发累计 token 上限（防失控烧钱）
DEFAULT_MAX_ROUNDS = 16        # 单任务工具轮数预算
DEFAULT_TIMEOUT_SEC = 900      # 单任务超时


@dataclass
class DispatchTask:
    """一个待派发的子任务。"""

    title: str
    prompt: str
    project_id: str = ""
    max_tool_rounds: int = DEFAULT_MAX_ROUNDS


@dataclass
class DispatchResult:
    """一个子任务的执行结果（结构化，供主 Agent 验收）。"""

    title: str
    status: str = "ok"            # ok | failed | timeout | skipped
    reply: str = ""
    error: str = ""
    tools_used: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    duration_ms: int = 0
    session_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "status": self.status,
            "reply": self.reply,
            "error": self.error,
            "tools_used": self.tools_used,
            "usage": self.usage,
            "duration_ms": self.duration_ms,
            "session_id": self.session_id,
        }


@dataclass
class DispatchReport:
    """一次批量派发的汇总。"""

    results: list[DispatchResult] = field(default_factory=list)
    total_tokens: int = 0
    stopped_reason: str = ""      # "" | "max_tasks" | "budget"
    duration_ms: int = 0

    @property
    def ok_count(self) -> int:
        return sum(1 for r in self.results if r.status == "ok")

    @property
    def failed_count(self) -> int:
        return sum(1 for r in self.results if r.status in ("failed", "timeout"))

    def summary(self) -> str:
        """给主 Agent 看的一行摘要（不是全量输出，防 token 爆炸）。"""
        parts = [f"派发 {len(self.results)} 个任务：成功 {self.ok_count}"]
        if self.failed_count:
            parts.append(f"失败 {self.failed_count}")
        parts.append(f"消耗 {self.total_tokens} tokens")
        if self.stopped_reason == "budget":
            parts.append("（预算耗尽提前停止）")
        elif self.stopped_reason == "max_tasks":
            parts.append("（超出批量上限，剩余任务未派发）")
        return "；".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary(),
            "results": [r.to_dict() for r in self.results],
            "total_tokens": self.total_tokens,
            "stopped_reason": self.stopped_reason,
            "duration_ms": self.duration_ms,
        }


def _runs_path(agent_id: str) -> Path:
    """派发审计日志路径：``<agent>/dispatch/runs.jsonl``。"""
    from seed.core.paths import agent_home

    d = agent_home(agent_id) / "dispatch"
    d.mkdir(parents=True, exist_ok=True)
    return d / "runs.jsonl"


def _append_run_log(agent_id: str, row: dict[str, Any]) -> None:
    """追加一行审计记录；失败不影响主流程。"""
    try:
        with _runs_path(agent_id).open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        logger.debug("dispatch audit log failed", exc_info=True)


def _run_one_sync(
    agent_id: str,
    task: DispatchTask,
    session_id: str,
) -> tuple[str, dict[str, Any]]:
    """同步执行单个任务（在线程里跑，避免阻塞事件循环）。"""
    from codeagent.runtime.llm_worker import LLMWorker

    worker = LLMWorker(agent_id=agent_id, project_id=task.project_id)
    return worker.run(
        session_id=session_id,
        user_text=task.prompt,
        max_tool_rounds=task.max_tool_rounds,
    )


async def _run_one(
    agent_id: str,
    task: DispatchTask,
    seq: int,
    timeout_sec: int,
) -> DispatchResult:
    """异步执行单个任务：超时保护 + 异常兜底 + 结构化结果。"""
    session_id = f"delegate-{agent_id}-{int(time.time())}-{seq}"
    t0 = time.monotonic()
    res = DispatchResult(title=task.title, session_id=session_id)
    try:
        reply, meta = await asyncio.wait_for(
            asyncio.to_thread(_run_one_sync, agent_id, task, session_id),
            timeout=timeout_sec,
        )
        res.reply = reply or ""
        meta = meta or {}
        res.tools_used = list(meta.get("tools_used") or [])
        usage = meta.get("usage_summary") or meta.get("usage") or {}
        if isinstance(usage, dict):
            res.usage = {
                k: int(v) for k, v in usage.items()
                if isinstance(v, (int, float)) and k.endswith("tokens")
            }
        err = meta.get("error")
        if err:
            res.status = "failed"
            res.error = str(err)
        elif meta.get("stopped_reason") == "max_tool_rounds":
            # 轮数用尽 ≠ 失败，但活可能没干完 → 显式标记，主 Agent 决定是否续派
            res.status = "ok"
            res.error = "max_tool_rounds reached (task may be incomplete)"
    except asyncio.TimeoutError:
        res.status = "timeout"
        res.error = f"exceeded {timeout_sec}s"
    except Exception as e:  # noqa: BLE001
        logger.exception("dispatch task failed: %s", task.title)
        res.status = "failed"
        res.error = str(e)
    res.duration_ms = int((time.monotonic() - t0) * 1000)
    return res


def _total_tokens(results: list[DispatchResult]) -> int:
    return sum(int(r.usage.get("total_tokens") or 0) for r in results)


async def dispatch_tasks(
    agent_id: str,
    tasks: list[DispatchTask],
    *,
    max_tasks: int = DEFAULT_MAX_TASKS,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    timeout_sec: int = DEFAULT_TIMEOUT_SEC,
    parallel: bool = False,
) -> DispatchReport:
    """批量派发任务给副本执行，返回结构化汇总。

    闸门（Gas Town 教训：产能必须可控）
    -----------------------------------
    - ``max_tasks``：超出部分**不派发**，``stopped_reason="max_tasks"``
    - ``max_tokens``：累计 token 超限后停止派发剩余任务，``stopped_reason="budget"``
      （串行模式下精确生效；并行模式下在批次结束后检查）

    Args:
        agent_id: 副本使用的 agent 身份（persona / tools / memory 作用域）。
        tasks: 子任务列表。
        max_tasks: 单次最多派发数。
        max_tokens: 累计 token 预算。
        timeout_sec: 单任务超时。
        parallel: True 并发执行（快但成本不可控），False 串行（可逐任务控预算）。
    """
    t0 = time.monotonic()
    report = DispatchReport()

    accepted = tasks[:max_tasks]
    if len(tasks) > len(accepted):
        report.stopped_reason = "max_tasks"

    if parallel:
        results = await asyncio.gather(
            *(_run_one(agent_id, t, i, timeout_sec) for i, t in enumerate(accepted))
        )
        report.results = list(results)
        report.total_tokens = _total_tokens(report.results)
        if report.total_tokens > max_tokens and not report.stopped_reason:
            report.stopped_reason = "budget"
    else:
        for i, t in enumerate(accepted):
            if _total_tokens(report.results) >= max_tokens:
                report.stopped_reason = "budget"
                break
            report.results.append(await _run_one(agent_id, t, i, timeout_sec))
        report.total_tokens = _total_tokens(report.results)

    report.duration_ms = int((time.monotonic() - t0) * 1000)
    _append_run_log(
        agent_id,
        {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "agent_id": agent_id,
            "parallel": parallel,
            "summary": report.summary(),
            "total_tokens": report.total_tokens,
            "stopped_reason": report.stopped_reason,
            "tasks": [
                {"title": r.title, "status": r.status, "error": r.error[:200]}
                for r in report.results
            ],
        },
    )
    return report


def dispatch_tasks_sync(agent_id: str, tasks: list[DispatchTask], **kwargs: Any) -> DispatchReport:
    """``dispatch_tasks`` 的同步包装（供工具层 / CLI / cron 调用）。"""
    try:
        asyncio.get_running_loop()
        in_loop = True
    except RuntimeError:
        in_loop = False
    if not in_loop:
        return asyncio.run(dispatch_tasks(agent_id, tasks, **kwargs))

    # 已在事件循环内（WebUI 工具调用场景）→ 丢到独立线程跑自己的 loop
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(
            lambda: asyncio.run(dispatch_tasks(agent_id, tasks, **kwargs))
        ).result()
