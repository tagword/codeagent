"""Web UI env + LLM preset endpoints — split out of ``webui_api_app``.

Mounted at ``/api/ui``. Handlers need ``project_root`` (via factory). Pure env
helpers defined in ``webui_api_app`` (``_env_chat_specs``, ``_env_chat_view``,
``_env_view_from_specs``, ``_llm_probe_response``, ``_write_env_file_merge``)
are imported lazily inside each handler to avoid a circular import.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from codeagent.core.default_presets import (
    SLOTS as DEFAULT_PRESET_SLOTS,
)
from codeagent.core.default_presets import (
    get_default_preset_ids,
    set_default_preset_id_for_slot,
)
from seed.core.llm_presets import (
    _validate_preset,
    get_default_preset_id,
    load_presets,
    save_presets,
    set_default_preset_id,
)
from seed.integrations.env_config import ENV_FILENAME

logger = logging.getLogger(__name__)


def build_envllm_routes(project_root: Path) -> list[Route]:
    """Return the env + LLM-preset routes for ``webui_api_app``."""

    async def api_env_chat_get(_: Request) -> JSONResponse:
        from codeagent.server.webui_api_app import _env_chat_view
        return JSONResponse(_env_chat_view(project_root))

    def _env_mcp_specs() -> list[tuple[tuple[str, ...], str]]:
        from seed.core.env_access import MCP_CALL_TIMEOUT, MCP_ENABLED, MCP_REGISTER_TOOLS

        return [
            (MCP_ENABLED, "1"),
            (MCP_REGISTER_TOOLS, "1"),
            (MCP_CALL_TIMEOUT, "120"),
        ]

    def _env_mcp_view(root: Path) -> dict[str, str]:
        from codeagent.server.webui_api_app import _env_view_from_specs

        return _env_view_from_specs(root, _env_mcp_specs())

    async def api_env_mcp_get(_: Request) -> JSONResponse:
        return JSONResponse(_env_mcp_view(project_root))

    async def api_env_mcp_post(request: Request) -> JSONResponse:
        from codeagent.server.webui_api_app import _write_env_file_merge
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"detail": "invalid json"}, status_code=400)
        updates: dict[str, str] = {}
        for keys, _default in _env_mcp_specs():
            canonical = keys[0]
            for k in keys:
                if k in body:
                    updates[canonical] = str(body[k])
                    break
        if not updates:
            return JSONResponse({"detail": "no known keys"}, status_code=400)
        from seed.integrations.env_config import ENV_FILENAME

        _write_env_file_merge(project_root / "config" / ENV_FILENAME, updates)
        for k, v in updates.items():
            if v:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        from codeagent.core.seed_bridge import bridge_codeagent_env_to_seed

        bridge_codeagent_env_to_seed()
        from codeagent.tools.agent_tools import reset_agent_tools_cache
        from seed.integrations.mcp_client import reset_mcp_manager

        reset_mcp_manager()
        reset_agent_tools_cache()
        return JSONResponse({"ok": True, "hint": "已写入 config/env；重启服务后 MCP 开关完全生效。"})

    async def api_env_chat_post(request: Request) -> JSONResponse:
        from codeagent.server.webui_api_app import _env_chat_specs, _write_env_file_merge
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"detail": "invalid json"}, status_code=400)
        updates: dict[str, str] = {}
        for keys, _default in _env_chat_specs():
            canonical = keys[0]
            for k in keys:
                if k in body:
                    updates[canonical] = str(body[k])
                    break
        if not updates:
            return JSONResponse({"detail": "no known keys"}, status_code=400)
        p = project_root / "config" / ENV_FILENAME
        _write_env_file_merge(p, updates)
        for k, v in updates.items():
            if v:
                os.environ[k] = v
            else:
                # 空值表示"取消设置"，避免下游 pick_default("262144", ...) 读到空串 -> int('') 崩溃
                os.environ.pop(k, None)
        from codeagent.core.seed_bridge import bridge_codeagent_env_to_seed

        bridge_codeagent_env_to_seed()
        # bridge 只设 SEED_* 未定义的情况；显式保存时强制覆盖
        for k, v in updates.items():
            sk = "SEED_" + k[len("CODEAGENT_") :] if k.startswith("CODEAGENT_") else None
            if sk:
                if v:
                    os.environ[sk] = v
                else:
                    os.environ.pop(sk, None)
        return JSONResponse({"ok": True, "hint": "已写入 config/env；内核项已同步 SEED_*。"})

    async def api_projection_audit_get(_: Request) -> JSONResponse:
        """GET /api/ui/projection-audit — 快照占用统计 + 当前保留策略。"""
        from codeagent.core.projection_audit_stats import audit_storage_stats
        from seed.core.projection_audit import (
            projection_audit_enabled,
            projection_audit_max_days,
        )

        return JSONResponse({
            "enabled": projection_audit_enabled(),
            "max_days": projection_audit_max_days(),
            "stats": audit_storage_stats(),
        })

    async def api_projection_audit_post(request: Request) -> JSONResponse:
        """POST /api/ui/projection-audit — 保存保留策略（写入 config/env 并即时生效）。"""
        from codeagent.core import env as ca_env
        from codeagent.server.webui_api_app import _write_env_file_merge

        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"detail": "invalid json"}, status_code=400)
        updates: dict[str, str] = {}
        if "max_days" in body:
            try:
                days = int(body["max_days"])
            except (TypeError, ValueError):
                return JSONResponse({"detail": "max_days must be integer"}, status_code=400)
            if days < 0:
                return JSONResponse({"detail": "max_days must be >= 0"}, status_code=400)
            updates[ca_env.LLM_PROJECTION_AUDIT_MAX_DAYS] = str(days)
        if not updates:
            return JSONResponse({"detail": "no known keys"}, status_code=400)

        env_path = project_root / "config" / ENV_FILENAME
        # 只改 canonical CODEAGENT_* 键；内核读的是 SEED_*，同步写到 env 文件
        _write_env_file_merge(env_path, updates)
        seed_updates = {
            "SEED_" + k[len("CODEAGENT_"):]: v for k, v in updates.items()
        }
        _write_env_file_merge(env_path, seed_updates)
        for k, v in updates.items():
            os.environ[k] = v
        for k, v in seed_updates.items():
            os.environ[k] = v
        return JSONResponse({"ok": True, "hint": "已保存；下次写入快照时按新策略清理。"})

    async def api_projection_audit_prune(request: Request) -> JSONResponse:
        """POST /api/ui/projection-audit/prune — 立即按当前策略清理旧快照。"""
        from seed.core.projection_audit import prune_projection_audit_all

        try:
            body = await request.json()
        except Exception:
            body = {}
        dry_run = bool(body.get("dry_run")) if isinstance(body, dict) else False
        max_days = body.get("max_days") if isinstance(body, dict) else None
        try:
            max_days = int(max_days) if max_days is not None else None
        except (TypeError, ValueError):
            return JSONResponse({"detail": "max_days must be integer"}, status_code=400)
        stats = prune_projection_audit_all(max_days=max_days, dry_run=dry_run)
        return JSONResponse({"ok": True, "dry_run": dry_run, **stats})

    async def api_tts_options(_: Request) -> JSONResponse:
        from codeagent.core.speech_synth import minimax_tts_configured
        from codeagent.core.tts_voices import tts_options_payload
        from codeagent.core.volc_tts import volc_tts_configured

        return JSONResponse(
            tts_options_payload(
                configured=minimax_tts_configured(project_root),
                volc_configured=volc_tts_configured(),
            )
        )

    async def api_llm_presets_get(_: Request) -> JSONResponse:
        from seed_model_providers import enrich_presets_for_ui, list_provider_catalog

        default_ids = get_default_preset_ids()
        return JSONResponse(
            {
                "presets": enrich_presets_for_ui(load_presets()),
                # New: per-slot default map (slot → preset_id)
                "default_preset_ids": default_ids,
                "default_slots": list(DEFAULT_PRESET_SLOTS),
                # Legacy: kept so older UI code still gets the chat default
                "default_id": default_ids.get("chat", get_default_preset_id()),
                "providers": list_provider_catalog(),
            }
        )

    async def api_llm_providers_get(_: Request) -> JSONResponse:
        from seed_model_providers import list_provider_catalog

        return JSONResponse({"providers": list_provider_catalog()})

    async def api_llm_presets_post(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"detail": "invalid json"}, status_code=400)
        from seed_model_providers import materialize_preset_from_form, provider_requires_api_key

        body = materialize_preset_from_form(body)
        err = _validate_preset(body)
        if err:
            return JSONResponse({"detail": err}, status_code=400)
        prov = str(body.get("provider") or "").strip()
        if provider_requires_api_key(prov) and not str(body.get("api_key") or "").strip():
            return JSONResponse({"detail": "该服务商需要填写 API Key"}, status_code=400)
        pid = str(body.get("id") or "").strip()
        presets = load_presets()
        replaced = False
        for i, p in enumerate(presets):
            if str(p.get("id") or "").strip() == pid:
                presets[i] = body
                replaced = True
                break
        if not replaced:
            presets.append(body)
        save_presets(presets)
        return JSONResponse({"ok": True, "preset_id": pid})

    async def api_llm_presets_default(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"detail": "invalid json"}, status_code=400)
        pid = str(body.get("preset_id") or "").strip()
        use_type = str(body.get("use_type") or "chat").strip() or "chat"
        if use_type == "image":
            use_type = "image_gen"  # 能力 key → 槽位名（历史命名）
        if use_type not in DEFAULT_PRESET_SLOTS:
            return JSONResponse(
                {"detail": f"use_type must be one of {list(DEFAULT_PRESET_SLOTS)}"},
                status_code=400,
            )
        set_default_preset_id_for_slot(use_type, pid)
        # Multi-capability presets: a preset that supports several capabilities
        # (e.g. chat + vision) can be set as default for each of them in one go.
        extra_slots: list[str] = []
        if pid:
            from codeagent.core.default_presets import slot_capability
            from seed_model_providers import preset_capabilities
            for p in load_presets():
                if str(p.get("id") or "").strip() != pid:
                    continue
                for ck in preset_capabilities(p):
                    slot = slot_capability(ck)
                    if slot != use_type and slot in DEFAULT_PRESET_SLOTS:
                        set_default_preset_id_for_slot(slot, pid)
                        extra_slots.append(slot)
                break
        # Keep seed's legacy single-id in sync for the chat slot so other
        # in-process callers (speech_synth etc.) keep working.
        if use_type == "chat":
            set_default_preset_id(pid)
        return JSONResponse(
            {"ok": True, "use_type": use_type, "preset_id": pid,
             "extra_slots": extra_slots,
             "default_preset_ids": get_default_preset_ids()}
        )

    async def api_llm_presets_delete(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"detail": "invalid json"}, status_code=400)
        pid = str(body.get("preset_id") or "").strip()
        presets = [p for p in load_presets() if str(p.get("id") or "").strip() != pid]
        save_presets(presets)
        # Clear this preset from default_preset_ids for any slot
        cur_defaults = get_default_preset_ids()
        changed = False
        for slot, def_pid in list(cur_defaults.items()):
            if def_pid == pid:
                set_default_preset_id_for_slot(slot, "")
                changed = True
        # Legacy single-id sync (chat only)
        if get_default_preset_id() == pid:
            set_default_preset_id("")
        return JSONResponse({"ok": True, "defaults_changed": changed})

    async def api_llm_presets_test(request: Request) -> JSONResponse:
        from codeagent.server.webui_api_app import _llm_probe_response
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"detail": "invalid json"}, status_code=400)
        from seed_model_providers import materialize_preset_from_form

        body = materialize_preset_from_form(body)
        return await _llm_probe_response(body)



    def _env_params_module_enabled() -> bool:
        """整个「环境变量参数」模块是否可见：读 config/env（os.environ 优先）里的总开关，默认隐藏。"""
        from codeagent.core.env_params import ENV_PARAMS_SHOW_ALL, env_params_module_enabled
        from codeagent.server.webui_api_helpers import _env_view_from_specs

        vals = _env_view_from_specs(project_root, [((ENV_PARAMS_SHOW_ALL,), "")])
        return env_params_module_enabled(vals.get(ENV_PARAMS_SHOW_ALL, ""))

    def _env_params_hidden_response() -> JSONResponse:
        # 对终端用户不暴露该模块存在：返回 404
        return JSONResponse({"detail": "Not Found"}, status_code=404)

    async def api_env_params_get(_: Request) -> JSONResponse:
        """GET /api/ui/env/params — 注册表驱动的全部环境变量参数（secret 掩码）。"""
        from codeagent.core.env_params import GROUPS, PARAMS, params_payload
        from codeagent.server.webui_api_helpers import _env_view_from_specs

        if not _env_params_module_enabled():
            return _env_params_hidden_response()
        specs = [((p.key,), p.default) for p in PARAMS]
        values = _env_view_from_specs(project_root, specs)
        return JSONResponse({"params": params_payload(values), "groups": GROUPS})

    async def api_env_params_post(request: Request) -> JSONResponse:
        """POST /api/ui/env/params — 批量保存（只接受注册表里的 key）。"""
        from codeagent.core.env_params import MASK, PARAMS_BY_KEY, coerce_value
        from codeagent.server.webui_api_helpers import _write_env_file_merge

        if not _env_params_module_enabled():
            return _env_params_hidden_response()
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"detail": "invalid json"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"detail": "body must be an object"}, status_code=400)
        # 兼容 {key: value} 与 {"values": {key: value}} 两种写法
        raw = body.get("values") if isinstance(body.get("values"), dict) else body

        updates: dict[str, str] = {}
        unknown: list[str] = []
        for key, val in raw.items():
            param = PARAMS_BY_KEY.get(key)
            if param is None:
                unknown.append(str(key))
                continue
            if param.type == "secret" and val == MASK:
                continue  # 掩码占位符：保持原值，不覆盖
            try:
                updates[param.key] = coerce_value(param, val)
            except ValueError as e:
                return JSONResponse({"detail": str(e)}, status_code=400)
        if not updates:
            if unknown:
                return JSONResponse({"detail": "no known keys"}, status_code=400)
            return JSONResponse({"ok": True, "hint": "没有需要保存的改动", "updated": []})

        _write_env_file_merge(project_root / "config" / ENV_FILENAME, updates)
        for k, v in updates.items():
            if v:
                os.environ[k] = v
            else:
                # 空值 = 取消设置，避免下游 int('') 崩溃
                os.environ.pop(k, None)
        from codeagent.core.seed_bridge import bridge_codeagent_env_to_seed

        bridge_codeagent_env_to_seed()
        # bridge 只在 SEED_* 未定义时复制；显式保存时强制同步
        for k, v in updates.items():
            if not k.startswith("CODEAGENT_"):
                continue
            sk = "SEED_" + k[len("CODEAGENT_") :]
            if v:
                os.environ[sk] = v
            else:
                os.environ.pop(sk, None)
        if any(k.startswith("SEED_MCP_") for k in updates):
            from codeagent.tools.agent_tools import reset_agent_tools_cache
            from seed.integrations.mcp_client import reset_mcp_manager

            reset_mcp_manager()
            reset_agent_tools_cache()

        restart_keys = sorted(k for k in updates if PARAMS_BY_KEY[k].restart)
        hint = f"已保存 {len(updates)} 项到 config/env。"
        if restart_keys:
            hint += " 需重启服务才完全生效：" + "、".join(restart_keys)
        return JSONResponse({"ok": True, "hint": hint, "updated": sorted(updates)})

    return [
        Route("/env/chat", api_env_chat_get, methods=["GET"]),
        Route("/env/chat", api_env_chat_post, methods=["POST"]),
        Route("/env/mcp", api_env_mcp_get, methods=["GET"]),
        Route("/env/mcp", api_env_mcp_post, methods=["POST"]),
        Route("/env/params", api_env_params_get, methods=["GET"]),
        Route("/env/params", api_env_params_post, methods=["POST"]),
        Route("/tts/options", api_tts_options, methods=["GET"]),
        Route("/projection-audit", api_projection_audit_get, methods=["GET"]),
        Route("/projection-audit", api_projection_audit_post, methods=["POST"]),
        Route("/projection-audit/prune", api_projection_audit_prune, methods=["POST"]),
        Route("/llm/presets", api_llm_presets_get, methods=["GET"]),
        Route("/llm/presets", api_llm_presets_post, methods=["POST"]),
        Route("/llm/providers", api_llm_providers_get, methods=["GET"]),
        Route("/llm/presets/default", api_llm_presets_default, methods=["POST"]),
        Route("/llm/presets/delete", api_llm_presets_delete, methods=["POST"]),
        Route("/llm/presets/test", api_llm_presets_test, methods=["POST"]),
    ]
