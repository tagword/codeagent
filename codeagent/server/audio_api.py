"""POST /api/audio/transcribe — 语音输入转写（火山引擎一句话识别）。

前端「长按输入框语音输入」用：录音 → 浏览器端转 16k/16bit/mono PCM → base64 →
本接口 → 火山 bigmodel_nostream → 文本 → 填回输入框。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import io
import logging
import secrets
import tempfile
import time
import wave
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from codeagent.core import volc_asr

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
    """长音频切片送火山一句话识别再拼接（实现已下沉到 volc_asr.transcribe_long）。"""
    return await volc_asr.transcribe_long(pcm, sample_rate=sample_rate, language=language)


async def api_audio_transcribe(request: Request):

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


# ---------------------------------------------------------------- 声纹锁（主人声音校验）
#
# 引擎分发在 codeagent.core.voiceprint_service：
#   volc（需配置 ASR 凭据）或 campplus（本地模型）；provider 选择见该模块文档。

ENROLL_AUDIO_TTL = 300.0  # 注册音频临时公网 URL 有效期（火山要用公网 AudioUrl 拉音频）
_ENROLL_AUDIO: dict[str, tuple[bytes, float]] = {}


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


def _public_origin(request: Request) -> str:
    """本机对外可访问的 origin（反代场景取 X-Forwarded-*，也可用 CODEAGENT_PUBLIC_BASE_URL 覆盖）。"""
    from codeagent.core import env as ca_env

    base = ca_env.pick_default("", "CODEAGENT_PUBLIC_BASE_URL").strip()
    if base:
        return base.rstrip("/")
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip() or (
        request.headers.get("host") or request.url.netloc
    )
    return f"{proto or request.url.scheme}://{host}"


def _gc_enroll_audio(now: float) -> None:
    for token, (_, exp) in list(_ENROLL_AUDIO.items()):
        if exp < now:
            _ENROLL_AUDIO.pop(token, None)


def _missing_speech_config() -> JSONResponse:
    return JSONResponse(
        {
            "detail": "未配置语音识别：请在 config/env 配置 VOLC_ASR_API_KEY"
            "（或在「模型配置 → 音频」添加转写模型）"
        },
        status_code=503,
    )


async def api_voiceprint_status(request: Request):
    from codeagent.core import voiceprint_service as svc

    return JSONResponse(svc.status())


async def api_voiceprint_enroll(request: Request):
    from codeagent.core import voiceprint_service as svc

    pcm, err = await _read_pcm_body(request)
    if err is not None:
        return err
    token = None
    audio_url = None
    if svc.resolve_provider() == "volc":
        now = time.time()
        _gc_enroll_audio(now)
        token = secrets.token_urlsafe(18)
        _ENROLL_AUDIO[token] = (_pcm_to_wav_bytes(pcm, SAMPLE_RATE), now + ENROLL_AUDIO_TTL)
        audio_url = f"{_public_origin(request)}/api/audio/voiceprint/enroll-audio/{token}"
    try:
        res = await asyncio.to_thread(svc.enroll, pcm, audio_url=audio_url)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    except Exception as e:
        logger.exception("voiceprint enroll failed")
        return JSONResponse({"detail": f"声纹注册失败：{e}"}, status_code=500)
    finally:
        if token:
            _ENROLL_AUDIO.pop(token, None)
    return JSONResponse(res)


async def api_voiceprint_enroll_audio(request: Request):
    """一次性公网音频 URL（仅声纹注册期间有效，token 不可枚举）。"""
    token = request.path_params.get("token", "")
    item = _ENROLL_AUDIO.get(token) if isinstance(token, str) else None
    if not item or item[1] < time.time():
        return Response("not found", status_code=404)
    return Response(item[0], media_type="audio/wav", headers={"Cache-Control": "no-store"})


async def api_voiceprint_verify(request: Request):
    from codeagent.core import voiceprint_service as svc
    from codeagent.core import voiceprint_volc

    pcm, err = await _read_pcm_body(request)
    if err is not None:
        return err
    verify_pcm = None
    with contextlib.suppress(Exception):
        b = await request.json()
        if isinstance(b, dict) and isinstance(b.get("verify_audio_base64"), str):
            vp = _decode_pcm(b["verify_audio_base64"])
            if vp and not (len(vp) % 2) and len(vp) <= MAX_PCM_BYTES:
                verify_pcm = vp
    try:
        res = await svc.verify(pcm, verify_pcm=verify_pcm)
        logger.info(
            "voiceprint verify: match=%s score=%s thr=%s dur=%s reason=%s",
            res.get("match"), res.get("score"), res.get("threshold"),
            res.get("duration_ms"), res.get("reason"),
        )
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    except (voiceprint_volc.VolcVoiceprintError, volc_asr.VolcAsrError) as e:
        logger.warning("voiceprint verify failed: %s", e)
        return JSONResponse({"detail": f"声纹校验失败：{e}"}, status_code=502)
    except Exception as e:
        logger.exception("voiceprint verify failed")
        return JSONResponse({"detail": f"声纹校验失败：{e}"}, status_code=500)
    return JSONResponse(res)


async def api_voiceprint_transcribe(request: Request):
    """一步拿到「文本 + 声纹判定」：全双工语音锁开启时替代 transcribe+verify 两次调用。"""
    from codeagent.core import voiceprint_service as svc
    from codeagent.core import voiceprint_volc

    body = None
    with contextlib.suppress(Exception):
        body = await request.json()
    pcm, err = await _read_pcm_body(request)
    if err is not None:
        return err
    language = str((body or {}).get("language") or "zh-CN").strip() or "zh-CN"
    verify_pcm = None
    vb64 = (body or {}).get("verify_audio_base64")
    if isinstance(vb64, str) and vb64.strip():
        with contextlib.suppress(binascii.Error, ValueError):
            vp = _decode_pcm(vb64)
            if vp and not (len(vp) % 2) and len(vp) <= MAX_PCM_BYTES:
                verify_pcm = vp
    if not volc_asr.volc_asr_configured():
        return _missing_speech_config()
    try:
        res = await svc.recognize_with_lock(
            pcm, sample_rate=SAMPLE_RATE, language=language, verify_pcm=verify_pcm
        )
        logger.info(
            "voiceprint lock: match=%s score=%s thr=%s dur=%s reason=%s",
            res.get("match"), res.get("score"), res.get("threshold"),
            res.get("duration_ms"), res.get("reason"),
        )
    except (voiceprint_volc.VolcVoiceprintError, volc_asr.VolcAsrError) as e:
        logger.warning("voiceprint transcribe failed: %s", e)
        return JSONResponse({"detail": f"语音识别失败：{e}"}, status_code=502)
    except Exception as e:
        logger.exception("voiceprint transcribe failed")
        return JSONResponse({"detail": f"语音识别失败：{e}"}, status_code=500)
    return JSONResponse(res)


async def api_voiceprint_clear(request: Request):
    from codeagent.core import voiceprint_service as svc

    removed = await asyncio.to_thread(svc.clear)
    return JSONResponse({"ok": True, "removed": removed, **svc.status()})
