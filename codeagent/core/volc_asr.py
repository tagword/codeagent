"""火山引擎「一句话识别」（bigmodel_nostream）客户端 —— 语音输入转写。

协议与 trans 项目 ``server/services/asr/{protocol,volcano_nostream}.py`` 一致
（豆包大模型流式语音识别 v3 二进制帧）。这里只保留一次性识别需要的部分：
送一段 16k / 16bit / mono PCM → 等最终结果 → 返回整句文本。

配置（config/env）：
  VOLC_ASR_API_KEY=...          新版控制台 API Key
  或 VOLC_ASR_APPID + VOLC_ASR_ACCESS_KEY（旧版控制台）
  VOLC_ASR_RESOURCE_ID=volc.seedasr.sauc.duration
  VOLC_ASR_NOSTREAM_URL=wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream
"""

from __future__ import annotations

import contextlib
import gzip
import json
import logging
import struct
import uuid
from dataclasses import dataclass

from codeagent.core import env as ca_env

logger = logging.getLogger(__name__)

DEFAULT_RESOURCE_ID = "volc.seedasr.sauc.duration"
DEFAULT_NOSTREAM_URL = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream"
CHUNK_BYTES = 3200  # 100ms @ 16k / 16bit / mono
CONNECT_TIMEOUT = 10.0
RECOGNIZE_TIMEOUT = 30.0

# 协议常量（v3 二进制帧）
PROTOCOL_VERSION = 0b0001
DEFAULT_HEADER_SIZE = 0b0001
CLIENT_FULL_REQUEST = 0b0001
CLIENT_AUDIO_ONLY = 0b0010
SERVER_FULL_RESPONSE = 0b1001
SERVER_ACK = 0b1011
SERVER_ERROR = 0b1111
FLAG_NONE = 0b0000
FLAG_POSITIVE_SEQ = 0b0001
FLAG_LAST = 0b0010
FLAG_WITH_EVENT = 0b0100
SER_RAW = 0b0000
SER_JSON = 0b0001
COMP_NONE = 0b0000
COMP_GZIP = 0b0001

# 官方《大模型流式语音识别 API》audio.language 支持语种（一句话识别接口才认）
LANG_MAP = {
    "zh-CN": "zh-CN",
    "zh": "zh-CN",
    "en": "en-US",
    "ja": "ja-JP",
    "ko": "ko-KR",
    "fr": "fr-FR",
    "de": "de-DE",
    "es": "es-MX",
    "pt": "pt-BR",
    "ru": "ru-RU",
    "it": "it-IT",
    "nl": "nl-NL",
    "pl": "pl-PL",
    "tr": "tr-TR",
    "th": "th-TH",
    "vi": "vi-VN",
    "ar": "ar-SA",
    "id": "id-ID",
    "ms": "ms-MY",
    "el": "el-GR",
    "ro": "ro-RO",
    "uk": "uk-UA",
}


class VolcAsrError(Exception):
    """火山 ASR 调用失败（未配置 / 鉴权失败 / 协议异常 / 网络断开）"""


class ProtocolError(Exception):
    pass


@dataclass
class Frame:
    msg_type: int
    flags: int
    serialization: int
    compression: int
    payload: bytes

    @property
    def is_error(self) -> bool:
        return self.msg_type == SERVER_ERROR

    def json(self) -> dict:
        try:
            return json.loads(self.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ProtocolError(f"payload 不是合法 JSON: {e}") from e


# ---------- 凭据 / 配置 ----------

def volc_asr_configured() -> bool:
    if ca_env.pick_default("", "VOLC_ASR_API_KEY").strip():
        return True
    return bool(
        ca_env.pick_default("", "VOLC_ASR_APPID").strip()
        and ca_env.pick_default("", "VOLC_ASR_ACCESS_KEY").strip()
    )


def build_headers(resource_id: str | None = None) -> dict:
    api_key = ca_env.pick_default("", "VOLC_ASR_API_KEY").strip()
    appid = ca_env.pick_default("", "VOLC_ASR_APPID").strip()
    access_key = ca_env.pick_default("", "VOLC_ASR_ACCESS_KEY").strip()
    base = {
        "X-Api-Resource-Id": resource_id
        or ca_env.pick_default(DEFAULT_RESOURCE_ID, "VOLC_ASR_RESOURCE_ID").strip(),
        "X-Api-Request-Id": str(uuid.uuid4()),
        "X-Api-Connect-Id": str(uuid.uuid4()),
    }
    if api_key:
        base["X-Api-Key"] = api_key
    elif appid and access_key:
        base["X-Api-App-Key"] = appid
        base["X-Api-Access-Key"] = access_key
    else:
        raise VolcAsrError(
            "未配置火山 ASR 凭据（config/env 里配置 VOLC_ASR_API_KEY，"
            "或 VOLC_ASR_APPID + VOLC_ASR_ACCESS_KEY）"
        )
    return base


def resolve_volc_lang(language: str | None) -> str:
    key = (language or "").strip() or "zh-CN"
    mapped = LANG_MAP.get(key)
    if not mapped:
        raise VolcAsrError(f"火山一句话识别不支持该语种：{key}")
    return mapped


def build_config_payload(
    volc_lang: str = "zh-CN",
    sample_rate: int = 16000,
    punctuation: bool = True,
    itn: bool = True,
) -> dict:
    return {
        "user": {"uid": "codeagent"},
        "audio": {
            "format": "pcm",
            "rate": int(sample_rate),
            "bits": 16,
            "channel": 1,
            "codec": "raw",
            "language": volc_lang,
        },
        "request": {
            "model_name": "bigmodel",
            "enable_punc": punctuation,
            "enable_itn": itn,
            "show_utterances": True,
            "result_type": "single",
        },
    }


# ---------- 协议编解码 ----------

def _header(msg_type: int, flags: int, serialization: int, compression: int) -> bytes:
    return bytes(
        [
            (PROTOCOL_VERSION << 4) | DEFAULT_HEADER_SIZE,
            (msg_type << 4) | flags,
            (serialization << 4) | compression,
            0x00,
        ]
    )


def build_frame(
    msg_type: int,
    payload: bytes,
    flags: int = FLAG_NONE,
    serialization: int = SER_JSON,
    compression: int = COMP_GZIP,
    sequence: int | None = None,
) -> bytes:
    body = gzip.compress(payload) if compression == COMP_GZIP else payload
    head = _header(msg_type, flags, serialization, compression)
    if sequence is not None:
        head += struct.pack(">i", sequence)
    return head + struct.pack(">I", len(body)) + body


def build_config_request(config: dict) -> bytes:
    return build_frame(CLIENT_FULL_REQUEST, json.dumps(config).encode("utf-8"))


def build_audio_request(
    audio: bytes, is_last: bool = False, sequence: int | None = None
) -> bytes:
    if is_last:
        flags = FLAG_LAST | (FLAG_POSITIVE_SEQ if sequence is not None else 0)
    else:
        flags = FLAG_POSITIVE_SEQ if sequence is not None else FLAG_NONE
    return build_frame(
        CLIENT_AUDIO_ONLY,
        audio,
        flags=flags,
        serialization=SER_RAW,
        compression=COMP_GZIP,
        sequence=sequence,
    )


def parse_frame(data: bytes) -> Frame:
    if len(data) < 4:
        raise ProtocolError("帧长度不足 4 字节")

    header_size = (data[0] & 0x0F) * 4
    msg_type = data[1] >> 4
    flags = data[1] & 0x0F
    serialization = data[2] >> 4
    compression = data[2] & 0x0F

    if len(data) < header_size:
        raise ProtocolError("帧头长度超出数据")

    offset = header_size
    if flags & FLAG_WITH_EVENT:
        offset += 4
    if flags & (FLAG_POSITIVE_SEQ | FLAG_LAST):
        offset += 4

    if len(data) < offset + 4:
        raise ProtocolError("缺少 payload 长度字段")

    (size,) = struct.unpack(">I", data[offset : offset + 4])
    payload = data[offset + 4 : offset + 4 + size]

    if compression == COMP_GZIP and payload:
        with contextlib.suppress(OSError):  # 某些错误帧未压缩
            payload = gzip.decompress(payload)

    return Frame(msg_type, flags, serialization, compression, payload)


def error_message(frame: Frame) -> str:
    try:
        obj = frame.json()
        return obj.get("message") or obj.get("error") or str(obj)
    except ProtocolError:
        pass
    raw = frame.payload.decode("utf-8", "ignore")
    start = raw.find("{")
    if start >= 0:
        try:
            obj = json.loads(raw[start:])
            if isinstance(obj, dict):
                msg = obj.get("message") or obj.get("error")
                if msg:
                    return str(msg)
        except (TypeError, ValueError):
            pass
    cleaned = "".join(ch for ch in raw if ch == "\n" or ch >= " ")
    return cleaned.strip()[:200] or "语音服务返回未知错误"


# ---------- 一句话识别 ----------

async def transcribe_pcm(
    pcm: bytes,
    *,
    sample_rate: int = 16000,
    language: str = "zh-CN",
    timeout: float = RECOGNIZE_TIMEOUT,
) -> str:
    """把一段 16bit 单声道 PCM 送火山一句话识别，返回整句文本。"""
    if not pcm:
        raise VolcAsrError("空音频")
    if not volc_asr_configured():
        raise VolcAsrError(
            "未配置火山 ASR（config/env 里配置 VOLC_ASR_API_KEY，"
            "或 VOLC_ASR_APPID + VOLC_ASR_ACCESS_KEY）"
        )
    volc_lang = resolve_volc_lang(language)
    endpoint = ca_env.pick_default(DEFAULT_NOSTREAM_URL, "VOLC_ASR_NOSTREAM_URL")
    headers = build_headers()

    import asyncio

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
        await ws.send(
            build_config_request(build_config_payload(volc_lang, sample_rate))
        )
        seq = 1
        for i in range(0, len(pcm), CHUNK_BYTES):
            seq += 1
            await ws.send(build_audio_request(pcm[i : i + CHUNK_BYTES], sequence=seq))
        await ws.send(build_audio_request(b"", is_last=True, sequence=-(seq + 1)))
        return await asyncio.wait_for(_read_final(ws), timeout=timeout)
    except asyncio.TimeoutError as e:
        raise VolcAsrError("火山语音识别超时") from e
    except VolcAsrError:
        raise
    except Exception as e:
        raise VolcAsrError(f"火山语音识别失败: {e}") from e
    finally:
        try:
            await ws.close()
        except Exception:
            transport = getattr(ws, "transport", None)
            if transport is not None:
                transport.abort()


async def _read_final(ws) -> str:
    text = ""
    while True:
        raw = await ws.recv()
        if isinstance(raw, str):
            continue
        try:
            frame = parse_frame(raw)
        except ProtocolError as e:
            raise VolcAsrError("火山 ASR 返回无效帧") from e
        if frame.is_error:
            raise VolcAsrError(error_message(frame))
        if frame.msg_type == SERVER_ACK:
            continue
        try:
            obj = frame.json()
        except ProtocolError:
            continue
        if isinstance(obj, dict) and obj.get("error"):
            raise VolcAsrError(str(obj.get("error")))
        result = (obj or {}).get("result") or {}
        chunk = result.get("text") or ""
        if chunk:
            text = chunk
        if (obj or {}).get("is_last_package") or (frame.flags & FLAG_LAST):
            return text

# 长音频按 15s 切片：一句话识别单请求 >20s 结果会截断/丢失
LONG_CHUNK_SECONDS = 15
LONG_CHUNK_BYTES = LONG_CHUNK_SECONDS * 16000 * 2


async def transcribe_long(
    pcm: bytes,
    *,
    sample_rate: int = 16000,
    language: str = "zh-CN",
    timeout: float = RECOGNIZE_TIMEOUT,
) -> str:
    """长音频分片送一句话识别再拼接（单段 ≤ LONG_CHUNK_BYTES）。"""
    if len(pcm) <= LONG_CHUNK_BYTES:
        return await transcribe_pcm(pcm, sample_rate=sample_rate, language=language, timeout=timeout)
    parts: list[str] = []
    for i in range(0, len(pcm), LONG_CHUNK_BYTES):
        chunk = pcm[i : i + LONG_CHUNK_BYTES]
        if not chunk:
            continue
        try:
            t = await transcribe_pcm(chunk, sample_rate=sample_rate, language=language, timeout=timeout)
        except VolcAsrError:
            if not parts:
                raise
            continue  # 已拿到前面片段，个别片段失败不整体丢弃
        t = (t or "").strip()
        if t:
            parts.append(t)
    return "".join(parts)

