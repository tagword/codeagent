"""POST /api/audio/transcribe — transcribe an uploaded audio attachment.

前端「长按输入框语音输入」用：录音 → 上传为附件 → 调本接口转写 → 填回输入框。
复用 audio_transcribe 工具同一套 preset 解析与转写实现（seed_tools.media）。
"""

from __future__ import annotations

import asyncio
import logging

from starlette.requests import Request
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)


def _resolve_path(agent_id: str, session_id: str, attachment_id: str):
    from seed.core.media_store import resolve_session_media_path

    return resolve_session_media_path(agent_id, session_id, attachment_id)


async def api_audio_transcribe(request: Request):
    from codeagent.core import env as ca_env
    from codeagent.core.audio_models import resolve_audio_preset

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"detail": "invalid json"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"detail": "invalid json"}, status_code=400)

    agent_id = str(body.get("agent_id") or ca_env.default_agent_id()).strip() or "default"
    session_id = str(body.get("session_id") or "web-chat").strip() or "web-chat"
    attachment_id = str(body.get("attachment_id") or "").strip()
    if not attachment_id:
        return JSONResponse({"detail": "attachment_id required"}, status_code=400)

    path = _resolve_path(agent_id, session_id, attachment_id)
    if not path or not path.is_file():
        return JSONResponse({"detail": "attachment not found"}, status_code=404)

    preset_id = str(body.get("audio_llm_id") or "").strip() or None
    try:
        preset = resolve_audio_preset(preset_id)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=422)

    language = str(body.get("language") or "").strip()
    prompt = str(body.get("prompt") or "").strip()

    from seed_tools.media import call_audio_transcription

    try:
        text = await asyncio.to_thread(
            call_audio_transcription,
            preset,
            path,
            language=language,
            prompt=prompt,
        )
    except ValueError as e:
        logger.warning("audio transcribe failed: %s", e)
        return JSONResponse({"detail": str(e)}, status_code=502)
    except Exception as e:
        logger.exception("audio transcribe failed")
        return JSONResponse({"detail": f"audio transcribe error: {e}"}, status_code=500)

    return JSONResponse({"text": text})
