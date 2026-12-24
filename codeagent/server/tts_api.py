"""POST /api/tts — synthesize chat bubble text for playback."""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from codeagent.core import volc_tts
from codeagent.core.speech_synth import (
    minimax_tts_configured,
    synthesize_minimax_speech_with_detail,
    tts_http_status_for_outcome,
)
from codeagent.core.tts_voices import normalize_tts_model, normalize_tts_voice_id


def _is_volc_voice(voice_id: str | None) -> bool:
    """火山音色 ID 形如 zh_female_vv_uranus_bigtts（MiniMax 音色不会有 _uranus_bigtts 后缀）。"""
    return str(voice_id or "").strip().endswith("_bigtts")


def _resolve_provider(voice_id: str | None, model: str | None) -> str:
    """显式 model=seed-tts-* 或火山音色 ID → volc；否则 MiniMax。"""
    if str(model or "").strip().startswith("seed-"):
        return "volc"
    if _is_volc_voice(voice_id):
        return "volc"
    if not minimax_tts_configured() and volc_tts.volc_tts_configured():
        return "volc"
    return "minimax"


async def api_tts(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}

    text = str(body.get("text") or "").strip()
    if not text:
        return JSONResponse({"detail": "text required"}, status_code=422)
    if len(text) > 10000:
        return JSONResponse({"detail": "text too long (max 10000)"}, status_code=422)

    raw_voice = str(body.get("voice_id") or "").strip()
    raw_model = str(body.get("model") or "").strip()
    provider = _resolve_provider(raw_voice, raw_model)

    if provider == "volc":
        if not volc_tts.volc_tts_configured():
            return JSONResponse(
                {"detail": "火山 TTS 未配置（config/env 里配置 VOLC_ASR_API_KEY）", "fallback": True},
                status_code=503,
            )
        out = volc_tts.synthesize_volc_speech_with_detail(text, speaker=raw_voice or None)
        if not out.ok or out.audio is None:
            return JSONResponse(
                {"detail": out.error or "火山 TTS 合成失败", "fallback": True, "status_code": out.status_code},
                status_code=502,
            )
        return Response(content=out.audio, media_type=out.mime)

    voice_id = normalize_tts_voice_id(raw_voice)
    model = normalize_tts_model(raw_model)

    if not minimax_tts_configured():
        return JSONResponse(
            {"detail": "MiniMax TTS not configured", "fallback": True},
            status_code=503,
        )

    out = synthesize_minimax_speech_with_detail(text, voice_id=voice_id, model=model)
    if not out.ok or out.audio is None:
        detail = out.error or "TTS synthesis failed"
        return JSONResponse(
            {
                "detail": detail,
                "fallback": True,
                "status_code": out.status_code,
            },
            status_code=tts_http_status_for_outcome(out),
        )

    return Response(content=out.audio, media_type=out.mime)
