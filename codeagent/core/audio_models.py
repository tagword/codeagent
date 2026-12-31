"""Audio transcription preset resolution for audio_transcribe tool."""

from __future__ import annotations

from typing import Any

from codeagent.core import env as ca_env


def list_audio_presets() -> list[dict[str, Any]]:
    from seed.core.llm_presets import load_presets

    return [p for p in load_presets() if preset_supports_audio(p)]


def preset_supports_audio(preset: dict[str, Any] | None) -> bool:
    if not isinstance(preset, dict):
        return False
    # 多能力 preset：capabilities 含 audio 即支持（兼容老 supports_audio 布尔）
    caps = preset.get("capabilities")
    if isinstance(caps, (list, tuple)) and "audio" in {str(c).strip().lower() for c in caps}:
        return True
    return preset.get("supports_audio") is True


def preset_supports_audio_id(preset_id: str) -> bool:
    from seed.core.llm_presets import load_presets

    pid = (preset_id or "").strip()
    for p in load_presets():
        if str(p.get("id") or "").strip() == pid:
            return preset_supports_audio(p)
    return False


def resolve_audio_preset(preset_id: str | None = None) -> dict[str, Any]:
    from seed.core.llm_presets import load_presets

    pid = (preset_id or "").strip()
    if not pid:
        pid = ca_env.pick_default("", "CODEAGENT_AUDIO_PRESET_ID").strip()
    if not pid:
        from codeagent.core.default_presets import get_default_preset_ids

        pid = (get_default_preset_ids().get("audio") or "").strip()
    if not pid:
        presets = list_audio_presets()
        if len(presets) == 1:
            return dict(presets[0])
        raise ValueError(
            "audio preset required: set CODEAGENT_AUDIO_PRESET_ID or Web UI audio_llm_id"
        )
    for p in load_presets():
        if str(p.get("id") or "").strip() == pid:
            if preset_supports_audio(p):
                return dict(p)
            raise ValueError(f"preset {pid} does not support audio transcription")
    raise ValueError(f"audio preset not found: {pid}")
