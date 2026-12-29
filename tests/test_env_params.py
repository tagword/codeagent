"""配置页「全部参数」注册表与 API 路由单元测试。"""
from __future__ import annotations

from pathlib import Path

from codeagent.core.env_params import (
    GROUPS,
    MASK,
    PARAMS,
    PARAMS_BY_KEY,
    coerce_value,
    mask_value,
    params_payload,
)


def test_registry_unique_keys():
    keys = [p.key for p in PARAMS]
    assert len(keys) == len(set(keys))


def test_registry_groups_valid():
    gids = {g["id"] for g in GROUPS}
    assert gids == {"user", "system"}
    assert {p.group for p in PARAMS} <= gids
    # 两组都要有参数
    assert any(p.group == "user" for p in PARAMS)
    assert any(p.group == "system" for p in PARAMS)


def test_registry_nonempty_fields():
    for p in PARAMS:
        assert p.label and p.desc and p.key


def test_mask_value_secret():
    sec = next(p for p in PARAMS if p.type == "secret")
    assert mask_value(sec, "sk-123") == MASK
    assert mask_value(sec, "") == ""
    plain = next(p for p in PARAMS if p.type == "str")
    assert mask_value(plain, "abc") == "abc"


def test_params_payload_shape():
    out = params_payload({})
    assert len(out) == len(PARAMS)
    row = out[0]
    for k in ("key", "group", "label", "desc", "default", "type", "restart", "value"):
        assert k in row
    sec_rows = [r for r in out if r["type"] == "secret"]
    assert all(r["value"] in ("", MASK) for r in sec_rows)


def test_coerce_value():
    b = PARAMS_BY_KEY["CODEAGENT_CHAT_AUTO_CONTINUE_ON_LIMIT"]
    assert coerce_value(b, "true") == "1"
    assert coerce_value(b, "0") == "0"
    assert coerce_value(b, "") == "0"
    i = PARAMS_BY_KEY["CODEAGENT_CHAT_MAX_TOOL_ROUNDS_DEFAULT"]
    assert coerce_value(i, " 20 ") == "20"
    assert coerce_value(i, "") == ""
    try:
        coerce_value(i, "abc")
        raise AssertionError("should raise")
    except ValueError:
        pass


def test_routes_registered():
    from codeagent.server.webui_handlers_envllm import build_envllm_routes

    routes = build_envllm_routes(Path("/tmp"))
    paths = {r.path for r in routes}
    assert "/env/params" in paths


def test_frontend_fieldset_present():
    body = (Path(__file__).resolve().parents[1] / "codeagent/web/static/body.html").read_text(encoding="utf-8")
    assert 'id="fieldsetEnvParams"' in body
    js = (Path(__file__).resolve().parents[1] / "codeagent/web/static/01h-env-params.js").read_text(encoding="utf-8")
    assert "/api/ui/env/params" in js


def test_system_params_hidden_behind_showall_toggle():
    """默认只显示终端用户参数；系统与调试参数需打开「显示全部参数」开关才显示。"""
    root = Path(__file__).resolve().parents[1]
    body = (root / "codeagent/web/static/body.html").read_text(encoding="utf-8")
    js = (root / "codeagent/web/static/01h-env-params.js").read_text(encoding="utf-8")
    css = (root / "codeagent/web/static/18-env-params.css").read_text(encoding="utf-8")
    # 开关存在
    assert 'id="btnEnvParamsShowAll"' in body
    assert 'id="chkEnvParamsShowAll"' in body
    # 系统组默认隐藏（不再是默认展开展示的 details）
    assert 'id="envParamsSystemGroup" style="display:none;"' in body
    assert '<details class="env-params-group" id="envParamsSystemGroup"' not in body
    # JS：开关切换 + localStorage 记忆 + 过滤时跳过隐藏组
    assert "ca.envParams.showAll" in js
    assert "chkEnvParamsShowAll" in js
    assert "closest('#envParamsSystemGroup')" in js
    assert "btnEnvParamsShowAll" in js
    # 样式
    assert ".env-showall" in css


def _call_params_get(root: Path):
    import asyncio

    from codeagent.server.webui_handlers_envllm import build_envllm_routes

    route = next(
        r for r in build_envllm_routes(root)
        if r.path == "/env/params" and "GET" in (r.methods or set())
    )
    return asyncio.run(route.endpoint(None))


def test_env_params_module_hidden_by_default(tmp_path, monkeypatch):
    """未在 config/env 设置 CODEAGENT_ENV_PARAMS_SHOW_ALL → 整个模块 404（终端用户看不到）。"""
    monkeypatch.delenv("CODEAGENT_ENV_PARAMS_SHOW_ALL", raising=False)
    root = tmp_path / "proj"
    (root / "config").mkdir(parents=True)
    resp = _call_params_get(root)
    assert resp.status_code == 404
    assert "CODEAGENT_ENV_PARAMS_SHOW_ALL" not in resp.body.decode("utf-8")


def test_env_params_module_enabled_by_env_file(tmp_path, monkeypatch):
    """config/env 里 CODEAGENT_ENV_PARAMS_SHOW_ALL=1 → 模块开放。"""
    monkeypatch.delenv("CODEAGENT_ENV_PARAMS_SHOW_ALL", raising=False)
    root = tmp_path / "proj"
    (root / "config").mkdir(parents=True)
    (root / "config" / "env").write_text("CODEAGENT_ENV_PARAMS_SHOW_ALL=1\n", encoding="utf-8")
    resp = _call_params_get(root)
    assert resp.status_code == 200
    import json
    data = json.loads(resp.body.decode("utf-8"))
    keys = {p["key"] for p in data["params"]}
    assert "CODEAGENT_ENV_PARAMS_SHOW_ALL" in keys


def test_env_params_module_gate_helper():
    from codeagent.core.env_params import env_params_module_enabled

    assert env_params_module_enabled(None) is False
    assert env_params_module_enabled("") is False
    assert env_params_module_enabled("0") is False
    for v in ("1", "true", "YES", " on "):
        assert env_params_module_enabled(v) is True


def test_frontend_env_params_hidden_until_api_allows():
    root = Path(__file__).resolve().parents[1]
    body = (root / "codeagent/web/static/body.html").read_text(encoding="utf-8")
    js = (root / "codeagent/web/static/01h-env-params.js").read_text(encoding="utf-8")
    assert 'id="fieldsetEnvParams" hidden' in body
    assert "function hideModule()" in js
    assert "r.status === 404" in js
    assert "fs.hidden = false" in js
