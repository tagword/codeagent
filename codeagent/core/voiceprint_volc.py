"""火山引擎声纹：注册走管理 API，比对内嵌在大模型流式 ASR 里。

- 注册：``POST https://openspeech.bytedance.com/api/proxy/invoke/?Action=UpdateVoiceprint``
  Action=0 创建 / 1 更新 / 2 删除；创建必须给**公网可达**的 AudioUrl（5~30s 音频）
- 比对：``bigmodel_async`` 流式识别请求里带 ``request.voiceprints=[{id}]`` +
  ``enable_nonstream`` + ``enable_speaker_info``，最终包
  ``result.utterances[].attributes.voiceprint_matches[]`` 返回 ``{id,name,similarity}``
  （实测同一人 0.91、他人 0.10）
- 资源 ID 与一句话识别不同：``volc.bigasr.sauc.duration``（不是 seedasr）

配置（config/env）：
  VOLC_ASR_API_KEY（或 VOLC_ASR_APPID + VOLC_ASR_ACCESS_KEY）
  VOLC_VOICEPRINT_RESOURCE_ID  默认 volc.bigasr.sauc.duration
  VOLC_VOICEPRINT_STREAM_URL   默认 wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from codeagent.core import env as ca_env
from codeagent.core import volc_asr

logger = logging.getLogger(__name__)

INVOKE_URL = "https://openspeech.bytedance.com/api/proxy/invoke/"
API_VERSION = "2023-10-30"
DEFAULT_STREAM_URL = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async"
DEFAULT_RESOURCE_ID = "volc.bigasr.sauc.duration"
CHUNK_BYTES = 3200  # 100ms @ 16k/16bit/mono
CHUNK_PACING = 0.005  # 与探针一致：略作节流，避免瞬时灌满
CONNECT_TIMEOUT = 10.0
RECOGNIZE_TIMEOUT = 40.0

MIN_ENROLL_SECONDS = 5
MAX_ENROLL_SECONDS = 30


class VolcVoiceprintError(Exception):
    """火山声纹接口调用失败。"""


def configured() -> bool:
    return volc_asr.volc_asr_configured()


def _invoke_headers() -> dict:
    api_key = ca_env.pick_default("", "VOLC_ASR_API_KEY").strip()
    if api_key:
        return {"X-Api-Key": api_key, "Content-Type": "application/json"}
    appid = ca_env.pick_default("", "VOLC_ASR_APPID").strip()
    access_key = ca_env.pick_default("", "VOLC_ASR_ACCESS_KEY").strip()
    if not (appid and access_key):
        raise VolcVoiceprintError("未配置火山凭据（VOLC_ASR_API_KEY）")
    return {
        "X-Api-App-Id": appid,
        "X-Api-Access-Key": access_key,
        "Content-Type": "application/json",
    }


def _invoke(action: str, body: dict) -> dict:
    import httpx

    with httpx.Client(timeout=60) as cli:
        r = cli.post(
            INVOKE_URL,
            params={"Action": action, "Version": API_VERSION},
            headers=_invoke_headers(),
            json=body,
        )
    if r.status_code != 200:
        raise VolcVoiceprintError(f"{action} HTTP {r.status_code}: {r.text[:200]}")
    try:
        data = r.json()
    except ValueError as e:
        raise VolcVoiceprintError(f"{action} 返回非 JSON: {r.text[:200]}") from e
    res = data.get("Result") or {}
    code = res.get("Code")
    if code not in (1000, 0):
        msg = data.get("message") or res.get("Message") or str(data)[:200]
        raise VolcVoiceprintError(f"{action} 失败 code={code}: {msg}")
    return res


def register_voiceprint(
    audio_url: str,
    *,
    speaker_name: str = "owner",
    speak_id: str | None = None,
    group_id: str | None = None,
) -> str:
    """创建（无 speak_id）或更新（带 speak_id）声纹，返回 SpeakID。"""
    body: dict[str, Any] = {
        "Action": 1 if speak_id else 0,
        "AudioUrl": audio_url,
        "SpeakerName": speaker_name,
    }
    if speak_id:
        body["SpeakId"] = speak_id
    if group_id:
        body["GroupId"] = group_id
    res = _invoke("UpdateVoiceprint", body)
    sid = res.get("SpeakID") or res.get("SpeakId")
    if not sid:
        raise VolcVoiceprintError(f"UpdateVoiceprint 未返回 SpeakID: {str(res)[:200]}")
    return str(sid)


def delete_voiceprint(speak_id: str) -> bool:
    try:
        _invoke("UpdateVoiceprint", {"Action": 2, "SpeakId": speak_id})
        return True
    except Exception as e:  # 远端删除失败不阻断本地清除
        logger.warning("volc voiceprint delete failed: %s", e)
        return False


def _parse_matches(obj: dict) -> tuple[str, float | None, str | None]:
    """从最终包抽出 (text, 最高 similarity, 命中 speaker name)。"""
    result = obj.get("result") or {}
    text = (result.get("text") or "").strip()
    best: float | None = None
    best_name: str | None = None
    for u in result.get("utterances") or []:
        if not text:
            text = (u.get("text") or "").strip()
        attrs = u.get("attributes") or {}
        for m in attrs.get("voiceprint_matches") or []:
            try:
                sim = float(m.get("similarity"))
            except (TypeError, ValueError):
                continue
            if best is None or sim > best:
                best = sim
                best_name = m.get("name")
    return text, best, best_name


def build_stream_config(
    speak_id: str, *, sample_rate: int = 16000, language: str = "zh-CN"
) -> dict:
    return {
        "user": {"uid": "codeagent"},
        "audio": {"format": "pcm", "rate": int(sample_rate), "bits": 16, "channel": 1},
        "request": {
            "model_name": "bigmodel",
            "enable_nonstream": True,
            "enable_speaker_info": True,
            "show_utterances": True,
            "enable_punc": True,
            "enable_itn": True,
            "voiceprints": [{"id": speak_id}],
        },
    }


async def recognize(
    pcm: bytes,
    speak_id: str,
    *,
    sample_rate: int = 16000,
    language: str = "zh-CN",
    timeout: float = RECOGNIZE_TIMEOUT,
) -> dict:
    """一句话识别 + 声纹比对。返回 {text, similarity, name}。"""
    if not pcm:
        raise VolcVoiceprintError("空音频")
    if not configured():
        raise VolcVoiceprintError("未配置火山 ASR 凭据")
    resource_id = ca_env.pick_default(
        DEFAULT_RESOURCE_ID, "VOLC_VOICEPRINT_RESOURCE_ID"
    ).strip()
    endpoint = ca_env.pick_default(DEFAULT_STREAM_URL, "VOLC_VOICEPRINT_STREAM_URL")
    headers = volc_asr.build_headers(resource_id)

    import websockets

    ws = await asyncio.wait_for(
        websockets.connect(
            endpoint,
            additional_headers=headers,
            max_size=None,
            ping_interval=20,
            ping_timeout=20,
            close_timeout=3,
        ),
        timeout=CONNECT_TIMEOUT,
    )
    try:
        config = build_stream_config(speak_id, sample_rate=sample_rate, language=language)
        await ws.send(volc_asr.build_config_request(config))
        seq = 1
        for i in range(0, len(pcm), CHUNK_BYTES):
            seq += 1
            await ws.send(volc_asr.build_audio_request(pcm[i : i + CHUNK_BYTES], sequence=seq))
            if CHUNK_PACING:
                await asyncio.sleep(CHUNK_PACING)
        await ws.send(volc_asr.build_audio_request(b"", is_last=True, sequence=-(seq + 1)))
        last = await asyncio.wait_for(_read_final(ws), timeout=timeout)
        text, sim, name = _parse_matches(last)
        return {"text": text, "similarity": sim, "name": name}
    except asyncio.TimeoutError as e:
        raise VolcVoiceprintError("火山声纹识别超时") from e
    except VolcVoiceprintError:
        raise
    except Exception as e:
        raise VolcVoiceprintError(f"火山声纹识别失败: {e}") from e
    finally:
        try:
            await ws.close()
        except Exception:
            transport = getattr(ws, "transport", None)
            if transport is not None:
                transport.abort()


async def _read_final(ws) -> dict:
    while True:
        raw = await ws.recv()
        if isinstance(raw, str):
            continue
        try:
            frame = volc_asr.parse_frame(raw)
        except volc_asr.ProtocolError as e:
            raise VolcVoiceprintError("火山返回无效帧") from e
        if frame.is_error:
            raise VolcVoiceprintError(volc_asr.error_message(frame))
        if frame.msg_type == volc_asr.SERVER_ACK:
            continue
        try:
            obj = frame.json()
        except volc_asr.ProtocolError:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("error"):
            raise VolcVoiceprintError(str(obj.get("error")))
        if obj.get("is_last_package") or (frame.flags & volc_asr.FLAG_LAST):
            return obj


def sanity_url(url: str) -> bool:
    return isinstance(url, str) and url.startswith(("http://", "https://")) and len(url) < 2048


__all__ = [
    "VolcVoiceprintError",
    "build_stream_config",
    "configured",
    "delete_voiceprint",
    "recognize",
    "register_voiceprint",
    "sanity_url",
]
