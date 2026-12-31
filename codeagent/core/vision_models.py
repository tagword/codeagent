"""Vision preset resolution for vision_analyze tool."""

from __future__ import annotations

import contextlib
from typing import Any

from codeagent.core import env as ca_env


def list_vision_presets() -> list[dict[str, Any]]:
    from seed.core.llm_presets import load_presets

    return [p for p in load_presets() if preset_supports_vision(p)]


def preset_supports_vision(preset: dict[str, Any] | None) -> bool:
    if not isinstance(preset, dict):
        return False
    # 多能力 preset：capabilities 含 vision 即支持（兼容老 supports_vision 布尔）
    caps = preset.get("capabilities")
    if isinstance(caps, (list, tuple)) and "vision" in {str(c).strip().lower() for c in caps}:
        return True
    return preset.get("supports_vision") is True


def preset_supports_vision_id(preset_id: str) -> bool:
    from seed.core.llm_presets import load_presets

    pid = (preset_id or "").strip()
    for p in load_presets():
        if str(p.get("id") or "").strip() == pid:
            return preset_supports_vision(p)
    return False


def resolve_preset_id(preset_id: str | None) -> dict[str, Any] | None:
    from seed.core.llm_presets import load_presets, resolve_preset

    pid = (preset_id or "").strip()
    if pid:
        for p in load_presets():
            if str(p.get("id") or "").strip() == pid:
                return p
        return None
    return resolve_preset(None)


def get_vision_executor(vision_llm_id: str | None = None):
    from seed.core.llm_presets import llm_executor_from_resolved

    pid = (vision_llm_id or "").strip()
    if not pid:
        pid = ca_env.pick_default("", "CODEAGENT_VISION_PRESET_ID").strip()
    if not pid:
        from codeagent.core.default_presets import get_default_preset_ids

        pid = (get_default_preset_ids().get("vision") or "").strip()
    preset = resolve_preset_id(pid) if pid else None
    if preset and preset_supports_vision(preset):
        return llm_executor_from_resolved(preset)
    if pid:
        raise ValueError(f"vision preset not found or not supports_vision: {pid}")
    raise ValueError("vision_llm_id required (no CODEAGENT_VISION_PRESET_ID fallback)")


def resolve_main_llm(llm_id: str | None = None):
    from seed.core.llm_presets import llm_executor_from_resolved, resolve_preset

    pid = (llm_id or "").strip()
    if pid:
        from seed.core.llm_presets import load_presets

        for p in load_presets():
            if str(p.get("id") or "").strip() == pid:
                preset = p
                break
        else:
            preset = resolve_preset(None)
    else:
        preset = resolve_preset(None)

    cfg = dict(preset)

    # 会话级 max_tokens 覆盖（CODEAGENT_CHAT_MAX_TOKENS / SEED_LLM_MAX_TOKENS）
    from codeagent.core import env as ca_env
    from seed.core import env_access as _ea

    mt_override = _ea.pick_nonempty(ca_env.CHAT_MAX_TOKENS)
    if not mt_override:
        mt_override = _ea.pick_nonempty(*_ea.LLM_MAX_TOKENS)
    if mt_override:
        with contextlib.suppress(ValueError, TypeError):
            cfg["max_tokens"] = int(mt_override)

    return llm_executor_from_resolved(cfg)
