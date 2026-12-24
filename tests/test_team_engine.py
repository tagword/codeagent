"""Tests for codeagent.server.team_engine — team workflow execution.

Isolates runs/teams dirs via monkeypatch so nothing touches the real
~/.codeagent. Uses simulate=True for the engine tests (no LLM required) and
exercises the pure helper functions directly.
"""

from __future__ import annotations

import json

import pytest

import codeagent.server.team_engine as eng


@pytest.fixture(autouse=True)
def _join_run_threads():
    """Ensure no background run thread outlives a test.

    Critical for isolation: monkeypatch removes the tmp runs/teams dirs at
    teardown; a still-running daemon thread would then write to the real
    ~/.codeagent. Joining here makes teardown deterministic.
    """
    yield
    with eng._RUN_THREADS_LOCK:
        threads = list(eng._RUN_THREADS.values())
    for t in threads:
        t.join(timeout=10.0)
    eng.reset_run_threads()


def _patch_dirs(monkeypatch, tmp_path):
    # 与真实 _teams_dir/_runs_dir 一致：访问时 mkdir(parents=True)
    def _td():
        p = tmp_path / "teams"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _rd():
        p = tmp_path / "runs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    monkeypatch.setattr(eng, "_teams_dir", _td)
    monkeypatch.setattr(eng, "_runs_dir", _rd)


def _mk_team(monkeypatch, tmp_path, team_id="t1", **overrides):
    _patch_dirs(monkeypatch, tmp_path)
    td = tmp_path / "teams"
    td.mkdir(parents=True, exist_ok=True)
    data = {
        "name": team_id,
        "members": ["default", "default"],
        "mode": "sequential",
        "error_policy": "stop",
        "timeout_seconds": 60,
    }
    data.update(overrides)
    (td / f"{team_id}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def _wait_done(run_id, timeout=30.0):
    """Wait for a run's background thread to finish, then return the final run.

    Joins the actual worker thread (race-free) instead of polling, so the run
    file is guaranteed final when this returns — this eliminates the flake where
    monkeypatch teardown removed the tmp dir while a daemon thread was still
    writing to it.
    """
    eng.wait_for_run(run_id, timeout=timeout)
    return eng.get_run(run_id)


# ── helper: _member_agent_id ─────────────────────────────────────

def test_member_agent_id_str():
    assert eng._member_agent_id("ag_1") == "ag_1"


def test_member_agent_id_dict():
    assert eng._member_agent_id({"id": "ag_1"}) == "ag_1"
    assert eng._member_agent_id({"agent_id": "ag_2"}) == "ag_2"
    assert eng._member_agent_id({"role": "PM"}) == "PM"


def test_member_agent_id_empty():
    assert eng._member_agent_id({}) == ""
    assert eng._member_agent_id("") == ""


# ── helper: _split_subtasks ──────────────────────────────────────

def test_split_subtasks_simple_lines():
    out = "1. 写登录 API\n2. 写注册 API\n3. 测试"
    parts = eng._split_subtasks(out, 3)
    assert parts == ["写登录 API", "写注册 API", "测试"]


def test_split_subtasks_dash_and_bullet():
    out = "- 前端页面\n- 后端接口\n- 联调"
    parts = eng._split_subtasks(out, 3)
    assert parts == ["前端页面", "后端接口", "联调"]


def test_split_subtasks_fewer_lines_than_n_pads():
    parts = eng._split_subtasks("只拆出一个任务", 3)
    assert len(parts) == 3
    assert parts[0] == "只拆出一个任务"


def test_split_subtasks_more_lines_than_n_buckets():
    out = "\n".join(f"{i}. 子任务{i}" for i in range(1, 6))
    parts = eng._split_subtasks(out, 2)
    assert len(parts) == 2
    assert "子任务1" in parts[0]
    assert "子任务5" in parts[1]


def test_split_subtasks_empty_output():
    parts = eng._split_subtasks("", 2)
    assert parts == []


def test_split_subtasks_zero_workers_no_crash():
    # n<=0 不应抛 ZeroDivisionError —— 退化为单桶（全部行并到一个子任务）
    assert eng._split_subtasks("1. a\n2. b", 0) == ["a\nb"]
    assert eng._split_subtasks("1. a", 0) == ["a"]


# ── run_team: simulate=True 全流程 ───────────────────────────────

def test_run_team_team_not_found(tmp_path, monkeypatch):
    _patch_dirs(monkeypatch, tmp_path)
    with pytest.raises(ValueError):
        eng.run_team("missing", "hi")


def test_run_team_sequential_simulate_done(tmp_path, monkeypatch):
    _mk_team(monkeypatch, tmp_path, mode="sequential", members=["a1", "a2"])
    run = eng.run_team("t1", "hello", simulate=True)
    assert run["status"] == "running"  # 立即返回，后台执行
    final = _wait_done(run["id"])
    assert final["status"] == "done"
    steps = final["steps"]
    assert len(steps) == 2
    assert all(s["type"] == "sequential" for s in steps)
    assert all(s["status"] == "done" for s in steps)
    assert "[模拟]" in steps[0]["output"]


def test_run_team_parallel_simulate_done(tmp_path, monkeypatch):
    _mk_team(monkeypatch, tmp_path, mode="parallel", members=["a1", "a2", "a3"])
    run = eng.run_team("t1", "hello", simulate=True)
    final = _wait_done(run["id"])
    assert final["status"] == "done"
    assert len(final["steps"]) == 3
    assert all(s["type"] == "parallel" for s in final["steps"])


def test_run_team_manager_simulate_done(tmp_path, monkeypatch):
    _mk_team(monkeypatch, tmp_path, mode="manager", members=["pm", "w1", "w2"], manager_id="pm")
    run = eng.run_team("t1", "hello", simulate=True)
    final = _wait_done(run["id"])
    assert final["status"] == "done"
    types = [s["type"] for s in final["steps"]]
    assert types.count("manager-pm") == 1
    assert types.count("manager-worker") == 2


def test_run_team_manager_no_workers_simulate(tmp_path, monkeypatch):
    # 只有 PM 一个成员 —— worker 为空，run 仍应 done
    _mk_team(monkeypatch, tmp_path, mode="manager", members=["solo"], manager_id="solo")
    run = eng.run_team("t1", "hello", simulate=True)
    final = _wait_done(run["id"])
    assert final["status"] == "done"


def test_run_team_unknown_mode_fails_immediately(tmp_path, monkeypatch):
    _mk_team(monkeypatch, tmp_path, mode="bogus", members=["a1"])
    run = eng.run_team("t1", "hello", simulate=True)
    assert run["status"] == "failed"
    assert "Unknown mode" in run.get("error", "")


# ── run/step 持久化辅助 ──────────────────────────────────────────

def test_create_and_update_run(tmp_path, monkeypatch):
    _patch_dirs(monkeypatch, tmp_path)
    run = eng.create_run("t1", "input")
    assert run["status"] == "pending"
    updated = eng.update_run(run["id"], {"status": "running"})
    assert updated["status"] == "running"
    got = eng.get_run(run["id"])
    assert got["team_id"] == "t1"


def test_add_and_update_step(tmp_path, monkeypatch):
    _patch_dirs(monkeypatch, tmp_path)
    run = eng.create_run("t1", "input")
    step = eng.add_step(run["id"], "agent1", "sequential")
    assert step["status"] == "pending"
    eng.update_step(run["id"], step["step_id"], {"status": "done", "output": "out"})
    final = eng.get_run(run["id"])
    assert final["steps"][0]["status"] == "done"
    assert final["steps"][0]["output"] == "out"


# ── role_prompt 真实化（A 形态角色扮演打通） ─────────────────────

def test_member_role_prompt_helper():
    assert eng._member_role_prompt("plain") == ""          # str 无 role
    assert eng._member_role_prompt({"id": "a1"}) == ""     # dict 无 role
    assert eng._member_role_prompt({"id": "a1", "role": "PM"}) == ""  # role 字段不用作 prompt
    assert eng._member_role_prompt({"id": "a1", "system_prompt": "你是前端"}) == "你是前端"
    assert eng._member_role_prompt({"id": "a1", "role_prompt": "你是后端"}) == "你是后端"


def test_real_sequential_passes_role_prompt(tmp_path, monkeypatch):
    """dict member 的 system_prompt 应传入 run_member_step_meta 的 role_prompt。"""
    from codeagent.server import team_worker as tw

    captured = {}
    def fake_step(*, agent_id, task, role_prompt="", **kw):
        captured[agent_id] = {"task": task, "role_prompt": role_prompt}
        return f"out-{agent_id}", {"total_tokens": 10}
    monkeypatch.setattr(tw, "run_member_step_meta", fake_step)

    _patch_dirs(monkeypatch, tmp_path)
    run = eng.create_run("t1", "hi")
    rid = run["id"]
    members = [
        {"id": "fe", "system_prompt": "你是前端工程师"},
        {"id": "be", "role_prompt": "你是后端工程师"},
    ]
    eng._real_sequential(rid, members, "做个功能", "stop", 60)
    assert captured["fe"]["role_prompt"] == "你是前端工程师"
    assert captured["be"]["role_prompt"] == "你是后端工程师"
    # context 传递：be 的 task 是 fe 的 output
    assert "out-fe" in captured["be"]["task"]
    # usage 应记录到 step
    final = eng.get_run(rid)
    assert final["steps"][0].get("usage", {}).get("total_tokens") == 10


def test_real_manager_passes_worker_role_prompt(tmp_path, monkeypatch):
    """manager 模式 worker 的 role_prompt 应传入。"""
    from codeagent.server import team_worker as tw

    captured = {}
    def fake_step(*, agent_id, task, role_prompt="", **kw):
        captured[agent_id] = {"task": task, "role_prompt": role_prompt}
        if agent_id == "pm":
            return "1. 子任务A\n2. 子任务B", {"total_tokens": 5}
        return f"out-{agent_id}", {"total_tokens": 7}
    monkeypatch.setattr(tw, "run_member_step_meta", fake_step)

    _patch_dirs(monkeypatch, tmp_path)
    run = eng.create_run("t1", "hi")
    rid = run["id"]
    members = [
        {"id": "pm", "system_prompt": "你是技术负责人"},
        {"id": "w1", "role_prompt": "你是测试"},
        {"id": "w2", "role_prompt": "你是文档"},
    ]
    eng._real_manager(rid, members, "做个项目", "stop", 60, manager_id="pm")
    assert captured["pm"]["role_prompt"] == "你是技术负责人"
    assert captured["w1"]["role_prompt"] == "你是测试"
    assert captured["w2"]["role_prompt"] == "你是文档"
    assert "子任务A" in captured["w1"]["task"]


# ── rerun_run（失败 run 恢复重跑） ────────────────────────

def test_rerun_run_reexecutes_and_clears_steps(tmp_path, monkeypatch):
    """rerun_run 应清空旧步骤、重置为 running、后台重跑同团队同输入。"""
    _patch_dirs(monkeypatch, tmp_path)
    # 建团队文件
    td = eng._teams_dir()
    td.mkdir(parents=True, exist_ok=True)
    (td / "t1.json").write_text(json.dumps({"name": "t1", "members": ["a1", "a2"], "mode": "sequential"}), encoding="utf-8")
    # 手动造一个 failed run（带旧步骤）
    run = eng.create_run("t1", "input")
    rid = run["id"]
    eng.update_run(rid, {"status": "failed", "error": "boom", "steps": [{"step_id": "old", "status": "failed", "output": "x"}]})
    # rerun（simulate 模式，不调真实 LLM）
    updated = eng.rerun_run(rid, simulate=True)
    assert updated["status"] == "running"
    assert not updated.get("error")
    # 旧步骤已清。注意：后台线程可能已抢先写入新步骤，所以不能断言 steps==[]；
    # 只能断言「旧的 step_id='old' 不再存在」——这才是 rerun 的语义契约。
    assert all(s.get("step_id") != "old" for s in updated["steps"])
    # 等待后台线程跑完
    done = _wait_done(rid)
    assert done["status"] == "done"
    assert len(done["steps"]) == 2  # 两个成员各一步（simulate）


# ── sweep_stale_runs（卡死 run 惰性清理） ────────────────────

def test_sweep_stale_runs_marks_old_running_as_timeout(tmp_path, monkeypatch):
    """running 且长时间无进展的 run 应被标记 timeout；新 running 不动。"""
    _patch_dirs(monkeypatch, tmp_path)
    # 建团队（timeout 默认 300）
    td = eng._teams_dir()
    td.mkdir(parents=True, exist_ok=True)
    (td / "t1.json").write_text(json.dumps({"name": "t1", "members": ["a1"], "mode": "sequential"}), encoding="utf-8")

    # 一条 running 但 updated_at 很旧（模拟线程挂死）
    stale = eng.create_run("t1", "in")
    eng.update_run(stale["id"], {"status": "running"})
    # 直接把 updated_at 拨回 1 小时前
    import time as _t
    eng.update_run(stale["id"], {"status": "running"})
    f = eng._runs_dir() / (stale["id"] + ".json")
    data = json.loads(f.read_text(encoding="utf-8"))
    data["updated_at"] = _t.time() - 3600
    f.write_text(json.dumps(data), encoding="utf-8")

    # 一条 running 但刚更新（健康）
    fresh = eng.create_run("t1", "in2")
    eng.update_run(fresh["id"], {"status": "running"})

    cleared = eng.sweep_stale_runs()
    assert cleared == 1
    assert eng.get_run(stale["id"])["status"] == "timeout"
    assert eng.get_run(fresh["id"])["status"] == "running"


# ── cancel_run（手动停止 running run） ─────────────────────

def test_cancel_run_stops_running(tmp_path, monkeypatch):
    """cancel_run 把 running run 标 timeout；done/failed 不受影响。"""
    _patch_dirs(monkeypatch, tmp_path)
    td = eng._teams_dir()
    td.mkdir(parents=True, exist_ok=True)
    (td / "t1.json").write_text(json.dumps({"name": "t1", "members": ["a1"], "mode": "sequential"}), encoding="utf-8")
    run = eng.create_run("t1", "in")
    eng.update_run(run["id"], {"status": "running"})
    stopped = eng.cancel_run(run["id"])
    assert stopped["status"] == "timeout"
    assert "手动" in stopped.get("error", "")
    # done run 不应被取消
    d = eng.create_run("t1", "in2")
    eng.update_run(d["id"], {"status": "done"})
    assert eng.cancel_run(d["id"])["status"] == "done"
    # 不存在返回 None
    assert eng.cancel_run("nope") is None


# ── 健壮性：成员校验 / 并发上限 / usage 提取 ─────────────────

def test_validate_members_rules(tmp_path, monkeypatch):
    """成员校验：空/缺失/重复/PM 不在成员中 都应拒绝。"""
    _patch_dirs(monkeypatch, tmp_path)
    # 隔离 agents 根目录（避免污染真实 ~/.codeagent/agents）
    agents_root = tmp_path / "agents"
    agents_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(eng, "_agents_root", lambda: agents_root)
    (agents_root / "realagent" / "persona").mkdir(parents=True, exist_ok=True)

    # 空成员
    with pytest.raises(ValueError, match="至少需要 1 个成员"):
        eng.validate_members([], "")
    # 成员不存在
    with pytest.raises(ValueError, match="不存在"):
        eng.validate_members(["ghost"], "")
    # 重复
    with pytest.raises(ValueError, match="重复"):
        eng.validate_members(["realagent", "realagent"], "")
    # PM 不在成员中
    with pytest.raises(ValueError, match="不在团队成员"):
        eng.validate_members(["realagent"], "other")
    # 合法通过
    eng.validate_members(["realagent"], "realagent")
    # dict 成员
    eng.validate_members([{"id": "realagent", "role_prompt": "x"}], "realagent")


def test_parallel_workers_cap():
    """并行线程数应被 _PARALLEL_MAX_WORKERS 封顶。"""
    assert eng._parallel_workers(0) == 1
    assert eng._parallel_workers(1) == 1
    assert eng._parallel_workers(3) == 3
    assert eng._parallel_workers(100) == eng._PARALLEL_MAX_WORKERS
    assert eng._parallel_workers(100) <= 6


def test_extract_usage_robust():
    """usage 提取应容错缺省字段。"""
    from codeagent.server.team_worker import _extract_usage
    assert _extract_usage({"usage": {"prompt_tokens": 10, "completion_tokens": 5}})["total_tokens"] == 15
    assert _extract_usage({"usage": {"total_tokens": 99}})["total_tokens"] == 99
    assert _extract_usage(None)["total_tokens"] == 0
    assert _extract_usage({})["total_tokens"] == 0
    assert _extract_usage({"usage": "bad"})["total_tokens"] == 0


# ── 团队健壮性收尾：超时生效 / agent-loop usage / 写入期校验 ──────────


def test_run_member_timeout_enforced(tmp_path, monkeypatch):
    """成员步超过 timeout 应抛 TimeoutError（而不是无限挂住 run）。"""
    import time as _time

    from codeagent.server import team_worker as tw

    def slow_step(*, agent_id, task, role_prompt="", **kw):
        _time.sleep(2.0)
        return "late", {"total_tokens": 1}

    monkeypatch.setattr(tw, "run_member_step_meta", slow_step)
    with pytest.raises(TimeoutError):
        eng._run_member({"id": "fe"}, task="hi", timeout=0.2)


def test_run_member_no_timeout_when_none(tmp_path, monkeypatch):
    """timeout=None → 不套超时壳，直接返回 worker 结果。"""
    from codeagent.server import team_worker as tw

    monkeypatch.setattr(
        tw, "run_member_step_meta",
        lambda *, agent_id, task, role_prompt="", **kw: ("ok", {"total_tokens": 3}),
    )
    out, usage = eng._run_member({"id": "fe"}, task="hi")
    assert out == "ok" and usage["total_tokens"] == 3


def test_real_sequential_timeout_marks_step_failed(tmp_path, monkeypatch):
    """sequential 模式里成员超时 → step 记 failed，error_policy=continue 不中断。"""
    import time as _time

    from codeagent.server import team_worker as tw

    def slow_step(*, agent_id, task, role_prompt="", **kw):
        if agent_id == "a":
            _time.sleep(1.5)
        return f"out-{agent_id}", {"total_tokens": 2}

    monkeypatch.setattr(tw, "run_member_step_meta", slow_step)
    _patch_dirs(monkeypatch, tmp_path)
    run = eng.create_run("t1", "hi")
    eng._real_sequential(run["id"], [{"id": "a"}, {"id": "b"}], "go", "continue", 0.2)
    final = eng.get_run(run["id"])
    assert final["steps"][0]["status"] == eng.STEP_STATUS_FAILED
    assert "超时" in final["steps"][0]["output"]
    assert final["steps"][1]["status"] == eng.STEP_STATUS_DONE


def test_agent_loop_member_returns_usage(tmp_path, monkeypatch):
    """use_agent_loop 成员也应返回 usage（不再固定 {}）。"""
    from codeagent.server import team_worker as tw

    monkeypatch.setattr(
        tw, "run_member_step_meta",
        lambda *, agent_id, task, role_prompt="", use_agent_loop=False, **kw: ("loop-out", {"total_tokens": 42}),
    )
    out, usage = eng._run_member({"id": "fe", "use_agent_loop": True}, task="hi")
    assert out == "loop-out"
    assert usage["total_tokens"] == 42


def test_normalize_agent_loop_usage():
    from codeagent.server.team_worker import _normalize_agent_loop_usage

    u = _normalize_agent_loop_usage({"prompt_tokens": 7, "completion_tokens": 3})
    assert u["total_tokens"] == 10 and u["prompt_tokens"] == 7
    assert _normalize_agent_loop_usage(None) == {}


def test_agent_handle_run_task_includes_usage():
    """LLMWorkerHandle.run_task 的返回 dict 应带 usage（供团队成本统计）。"""
    from codeagent.runtime.agent_handle import LLMWorkerHandle

    class _FakeWorker:
        def run(self, **kw):
            return "hi", {"usage_summary": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}}

    h = LLMWorkerHandle(agent_id="default")
    h._worker = _FakeWorker()
    out = h.run_task("do it")
    assert out["success"] is True
    assert out["usage"]["total_tokens"] == 7


def test_validate_team_payload_rejects_unknown_member(monkeypatch):
    """创建/更新团队时应在写入期校验成员（不存在的 agent 直接 400）。"""
    from codeagent.server import webui_handlers_teams as wt

    monkeypatch.setattr(eng, "_agent_exists", lambda aid: aid == "default")
    err = wt._validate_team_payload({"members": ["nope"], "manager_id": ""})
    assert "不存在" in err
    assert wt._validate_team_payload({"members": ["default"], "manager_id": ""}) == ""


# ── 成本可观测：run 级 usage 聚合 ──────────────────────────────


def test_run_usage_total_aggregates_steps(tmp_path, monkeypatch):
    """_run_usage_total 应把各 step 的 usage 汇总成 run 级用量。"""
    _patch_dirs(monkeypatch, tmp_path)
    run = eng.create_run("t1", "hi")
    assert run["usage"] == {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    s1 = eng.add_step(run["id"], "a", "sequential")
    s2 = eng.add_step(run["id"], "b", "sequential")
    eng.update_step(run["id"], s1["step_id"], {"usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})
    eng.update_step(run["id"], s2["step_id"], {"usage": {"prompt_tokens": 20, "completion_tokens": 7, "total_tokens": 27}})
    assert eng._run_usage_total(run["id"]) == {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42}


def test_run_usage_total_tolerates_bad_usage(tmp_path, monkeypatch):
    """缺失/非数字 usage 不应让聚合抛异常。"""
    _patch_dirs(monkeypatch, tmp_path)
    run = eng.create_run("t1", "hi")
    s1 = eng.add_step(run["id"], "a", "sequential")
    eng.update_step(run["id"], s1["step_id"], {"usage": {"total_tokens": "bad"}})
    s2 = eng.add_step(run["id"], "b", "sequential")
    eng.update_step(run["id"], s2["step_id"], {"usage": None})
    assert eng._run_usage_total(run["id"])["total_tokens"] == 0


def test_execute_real_writes_run_usage(tmp_path, monkeypatch):
    """真实执行结束后 run 记录应带 usage 汇总。"""
    from codeagent.server import team_worker as tw

    monkeypatch.setattr(
        tw, "run_member_step_meta",
        lambda *, agent_id, task, role_prompt="", **kw: ("out", {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}),
    )
    _patch_dirs(monkeypatch, tmp_path)
    run = eng.create_run("t1", "hi")
    eng._execute_real(run["id"], {"mode": "sequential", "members": [{"id": "a"}, {"id": "b"}]}, "go", False)
    final = eng.get_run(run["id"])
    assert final["status"] == eng.RUN_STATUS_DONE
    assert final["usage"]["total_tokens"] == 10
    assert final["usage"]["prompt_tokens"] == 6


def test_cancel_run_writes_usage(tmp_path, monkeypatch):
    """手动停止 run 时也应写入 usage 汇总。"""
    _patch_dirs(monkeypatch, tmp_path)
    run = eng.create_run("t1", "hi")
    eng.update_run(run["id"], {"status": eng.RUN_STATUS_RUNNING})
    s1 = eng.add_step(run["id"], "a", "sequential")
    eng.update_step(run["id"], s1["step_id"], {"usage": {"total_tokens": 9}})
    out = eng.cancel_run(run["id"])
    assert out["status"] == eng.RUN_STATUS_TIMEOUT
    assert out["usage"]["total_tokens"] == 9
