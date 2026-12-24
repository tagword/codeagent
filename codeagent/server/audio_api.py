"""POST /api/audio/transcribe — 语音输入转写（火山引擎一句话识别）。

前端「长按输入框语音输入」用：录音 → 浏览器端转 16k/16bit/mono PCM → base64 →
本接口 → 火山 bigmodel_nostream → 文本 → 填回输入框。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import logging
import tempfile
import wave
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
MAX_PCM_BYTES = 5 * 1024 * 1024  # ≈ 2.5 分钟 @16k/16bit/mono
# 火山一句话识别（bigmodel_nostream）单次请求有长度上限，实测 >20s 的整段音频
# 结果会被截断/丢失。长音频按 ~15s 切片分送再拼接，避免「说了 30 秒只记到一点点」。
VOLC_CHUNK_SECONDS = 15
VOLC_CHUNK_BYTES = VOLC_CHUNK_SECONDS * SAMPLE_RATE * 2


def _decode_pcm(audio_base64: str) -> bytes:
    raw = audio_base64.strip()
    if raw.startswith("data:"):  # 兼容 data URL
        comma = raw.find(",")
        raw = raw[comma + 1 :] if comma >= 0 else ""
    pad = (-len(raw)) % 4
    if pad:
        raw += "=" * pad
    return base64.b64decode(raw, validate=False)


def _pcm_to_wav_bytes(pcm: bytes, sample_rate: int) -> bytes:
    """16bit/mono PCM → WAV，给 OpenAI 兼容 /audio/transcriptions 用。"""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _preset_language(language: str) -> str:
    """'zh-CN' → 'zh'：Whisper 系只认 ISO-639-1 主标签。"""
    lang = (language or "").strip()
    return lang.split("-")[0].split("_")[0].lower() if lang else ""


def _transcribe_with_preset(preset: dict, wav_bytes: bytes, language: str) -> str:
    from seed_tools.media import call_audio_transcription

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
        fh.write(wav_bytes)
        tmp = Path(fh.name)
    try:
        return call_audio_transcription(
            preset, tmp, language=_preset_language(language)
        )
    finally:
        tmp.unlink(missing_ok=True)


async def _transcribe_volc_long(volc_asr, pcm: bytes, *, sample_rate: int, language: str) -> str:
    """长音频切片送火山一句话识别再拼接（单段 ≤ VOLC_CHUNK_BYTES）。"""
    if len(pcm) <= VOLC_CHUNK_BYTES:
        return await volc_asr.transcribe_pcm(
            pcm, sample_rate=sample_rate, language=language
        )
    parts: list[str] = []
    for i in range(0, len(pcm), VOLC_CHUNK_BYTES):
        chunk = pcm[i : i + VOLC_CHUNK_BYTES]
        if not chunk:
            continue
        try:
            t = await volc_asr.transcribe_pcm(
                chunk, sample_rate=sample_rate, language=language
            )
        except volc_asr.VolcAsrError:
            if not parts:
                raise
            continue  # 已拿到前面片段，个别片段失败不整体丢弃
        t = (t or "").strip()
        if t:
            parts.append(t)
    return "".join(parts)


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

    language = str(body.get("language") or "zh-CN").strip() or "zh-CN"

    # ① 优先用 Web UI 选中的「音频转写」preset（Whisper 等 OpenAI 兼容接口）
    audio_llm_id = body.get("audio_llm_id")
    audio_llm_id = audio_llm_id.strip() if isinstance(audio_llm_id, str) else ""
    if audio_llm_id and audio_llm_id != "__none__":
        from codeagent.core import audio_models

        try:
            preset = audio_models.resolve_audio_preset(audio_llm_id)
        except ValueError as e:
            return JSONResponse({"detail": str(e)}, status_code=400)
        wav_bytes = _pcm_to_wav_bytes(pcm, sample_rate)
        try:
            text = await asyncio.to_thread(
                _transcribe_with_preset, preset, wav_bytes, language
            )
        except Exception as e:
            logger.warning("audio transcribe (preset) failed: %s", e)
            return JSONResponse({"detail": f"语音识别失败：{e}"}, status_code=502)
        return JSONResponse({"text": text})

    # ② 没选 preset 时回落到服务端固定的火山一句话识别
    if not volc_asr.volc_asr_configured():
        return JSONResponse(
            {
                "detail": "未配置语音识别：请在「模型配置 → 音频」添加转写模型（如 Whisper），"
                "或在 config/env 配置 VOLC_ASR_API_KEY"
            },
            status_code=503,
        )
    try:
        text = await _transcribe_volc_long(
            volc_asr, pcm, sample_rate=sample_rate, language=language
        )
    except volc_asr.VolcAsrError as e:
        logger.warning("audio transcribe failed: %s", e)
        return JSONResponse({"detail": str(e)}, status_code=502)
    except Exception as e:  # pragma: no cover - 防御性兜底
        logger.exception("audio transcribe failed")
        return JSONResponse({"detail": f"audio transcribe error: {e}"}, status_code=500)

    return JSONResponse({"text": text})


# ---------------------------------------------------------------- 本地声纹（主人声音校验）


async def _read_pcm_body(request: Request):
    """解析 {audio_base64, sample_rate} 并校验；返回 (pcm, error_response|None)。"""
    try:
        body = await request.json()
    except Exception:
        return None, JSONResponse({"detail": "invalid json"}, status_code=400)
    if not isinstance(body, dict):
        return None, JSONResponse({"detail": "invalid json"}, status_code=400)
    audio_b64 = body.get("audio_base64")
    if not isinstance(audio_b64, str) or not audio_b64.strip():
        return None, JSONResponse({"detail": "audio_base64 required"}, status_code=400)
    try:
        sample_rate = int(body.get("sample_rate") or SAMPLE_RATE)
    except (TypeError, ValueError):
        return None, JSONResponse({"detail": "invalid sample_rate"}, status_code=400)
    if sample_rate != SAMPLE_RATE:
        return None, JSONResponse({"detail": f"sample_rate must be {SAMPLE_RATE}"}, status_code=400)
    try:
        pcm = _decode_pcm(audio_b64)
    except (binascii.Error, ValueError):
        return None, JSONResponse({"detail": "invalid audio_base64"}, status_code=400)
    if not pcm:
        return None, JSONResponse({"detail": "empty audio"}, status_code=400)
    if len(pcm) % 2:
        return None, JSONResponse({"detail": "pcm must be 16bit aligned"}, status_code=400)
    if len(pcm) > MAX_PCM_BYTES:
        return None, JSONResponse({"detail": "audio too long"}, status_code=413)
    return pcm, None


async def api_voiceprint_status(request: Request):
    from codeagent.core import voiceprint

    return JSONResponse(voiceprint.status())


async def api_voiceprint_enroll(request: Request):
    from codeagent.core import voiceprint

    pcm, err = await _read_pcm_body(request)
    if err is not None:
        return err
    try:
        res = await asyncio.to_thread(voiceprint.enroll, pcm)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    except Exception as e:
        logger.exception("voiceprint enroll failed")
        return JSONResponse({"detail": f"声纹注册失败：{e}"}, status_code=500)
    return JSONResponse(res)


async def api_voiceprint_verify(request: Request):
    from codeagent.core import voiceprint

    pcm, err = await _read_pcm_body(request)
    if err is not None:
        return err
    try:
        res = await asyncio.to_thread(voiceprint.verify, pcm)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    except Exception as e:
        logger.exception("voiceprint verify failed")
        return JSONResponse({"detail": f"声纹校验失败：{e}"}, status_code=500)
    return JSONResponse(res)


async def api_voiceprint_clear(request: Request):
    from codeagent.core import voiceprint

    removed = await asyncio.to_thread(voiceprint.clear)
    return JSONResponse({"ok": True, "removed": removed, **voiceprint.status()})
