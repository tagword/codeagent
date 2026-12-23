"""POST /api/audio/transcribe — 语音输入转写（火山引擎一句话识别）。

前端「长按输入框语音输入」用：录音 → 浏览器端转 16k/16bit/mono PCM → base64 →
本接口 → 火山 bigmodel_nostream → 文本 → 填回输入框。
"""

from __future__ import annotations

import base64
import binascii
import logging

from starlette.requests import Request
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
MAX_PCM_BYTES = 5 * 1024 * 1024  # ≈ 2.5 分钟 @16k/16bit/mono


def _decode_pcm(audio_base64: str) -> bytes:
    raw = audio_base64.strip()
    if raw.startswith("data:"):  # 兼容 data URL
        comma = raw.find(",")
        raw = raw[comma + 1 :] if comma >= 0 else ""
    pad = (-len(raw)) % 4
    if pad:
        raw += "=" * pad
    return base64.b64decode(raw, validate=False)


async def api_audio_transcribe(request: Request):
    from codeagent.core import volc_asr

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"detail": "invalid json"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"detail": "invalid json"}, status_code=400)

    audio_b64 = body.get("audio_base64")
    if not isinstance(audio_b64, str) or not audio_b64.strip():
        return JSONResponse({"detail": "audio_base64 required"}, status_code=400)

    try:
        sample_rate = int(body.get("sample_rate") or SAMPLE_RATE)
    except (TypeError, ValueError):
        return JSONResponse({"detail": "invalid sample_rate"}, status_code=400)
    if sample_rate != SAMPLE_RATE:
        return JSONResponse(
            {"detail": f"sample_rate must be {SAMPLE_RATE}"}, status_code=400
        )

    try:
        pcm = _decode_pcm(audio_b64)
    except (binascii.Error, ValueError):
        return JSONResponse({"detail": "invalid audio_base64"}, status_code=400)
    if not pcm:
        return JSONResponse({"detail": "empty audio"}, status_code=400)
    if len(pcm) % 2:
        return JSONResponse({"detail": "pcm must be 16bit aligned"}, status_code=400)
    if len(pcm) > MAX_PCM_BYTES:
        return JSONResponse({"detail": "audio too long"}, status_code=413)

    if not volc_asr.volc_asr_configured():
        return JSONResponse(
            {
                "detail": "未配置火山 ASR（config/env 里配置 VOLC_ASR_API_KEY，"
                "或 VOLC_ASR_APPID + VOLC_ASR_ACCESS_KEY）"
            },
            status_code=503,
        )

    language = str(body.get("language") or "zh-CN").strip() or "zh-CN"
    try:
        text = await volc_asr.transcribe_pcm(
            pcm, sample_rate=sample_rate, language=language
        )
    except volc_asr.VolcAsrError as e:
        logger.warning("audio transcribe failed: %s", e)
        return JSONResponse({"detail": str(e)}, status_code=502)
    except Exception as e:  # pragma: no cover - 防御性兜底
        logger.exception("audio transcribe failed")
        return JSONResponse({"detail": f"audio transcribe error: {e}"}, status_code=500)

    return JSONResponse({"text": text})
