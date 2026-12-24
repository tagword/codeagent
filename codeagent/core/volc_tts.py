"""火山引擎「豆包语音合成 2.0」客户端（V3 HTTP 单向流式 / chunked JSON）。

接口：POST https://openspeech.bytedance.com/api/v3/tts/unidirectional
鉴权（新版控制台单头）：
  X-Api-Key: <API Key>          （复用 VOLC_ASR_API_KEY 同账号凭据）
  X-Api-Resource-Id: seed-tts-2.0
  X-Api-Request-Id: <uuid>
请求体 {"user":{"uid":...},"req_params":{"text","speaker","audio_params":{...}}}
响应为 chunked JSON 块流：{"code":0,"data":"<base64 音频>"} … {"code":20000000,"message":"OK"}

配置（config/env）：
  VOLC_TTS_API_KEY       可选；缺省回退 VOLC_ASR_API_KEY
  VOLC_TTS_RESOURCE_ID   默认 seed-tts-2.0
  VOLC_TTS_SPEAKER       默认 zh_female_vv_uranus_bigtts（Vivi 2.0）
  VOLC_TTS_URL           默认 https://openspeech.bytedance.com/api/v3/tts/unidirectional
"""

from __future__ import annotations

import base64
import json
import logging
import os
import uuid
from dataclasses import dataclass

import requests

from codeagent.core import env as ca_env

logger = logging.getLogger(__name__)

DEFAULT_RESOURCE_ID = "seed-tts-2.0"
DEFAULT_SPEAKER = "zh_female_vv_uranus_bigtts"
DEFAULT_URL = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"
# 结束块 / 成功块 code
FINISH_CODE = 20000000
OK_CODES = frozenset({0, FINISH_CODE})
# 单次响应体上限（防止异常对端把内存打爆）
_MAX_RESPONSE_BYTES = 32 * 1024 * 1024

# 豆包语音合成 2.0 常用音色（ID 以 _uranus_bigtts 结尾，只能配 seed-tts-2.0）
VOLC_TTS_VOICES: list[dict[str, str]] = [
    {"id": "zh_female_vv_uranus_bigtts", "name": "Vivi 2.0", "lang": "中文"},
    {"id": "zh_female_xiaohe_uranus_bigtts", "name": "小何 2.0", "lang": "中文"},
    {"id": "zh_male_m191_uranus_bigtts", "name": "云舟 2.0", "lang": "中文"},
    {"id": "zh_male_taocheng_uranus_bigtts", "name": "小天 2.0", "lang": "中文"},
    {"id": "zh_male_liufei_uranus_bigtts", "name": "刘飞 2.0", "lang": "中文"},
    {"id": "zh_female_shuangkuaisisi_uranus_bigtts", "name": "爽快思思 2.0", "lang": "中文"},
    {"id": "zh_female_sophie_uranus_bigtts", "name": "魅力苏菲 2.0", "lang": "中文"},
    {"id": "zh_female_qingxinnvsheng_uranus_bigtts", "name": "清新女声 2.0", "lang": "中文"},
    {"id": "zh_male_cixingjieshuonan_uranus_bigtts", "name": "磁性解说男声 2.0", "lang": "中文"},
    {"id": "zh_male_jieshuoxiaoming_uranus_bigtts", "name": "解说小明 2.0", "lang": "中文"},
    {"id": "zh_male_shenyeboke_uranus_bigtts", "name": "深夜播客 2.0", "lang": "中文"},
    {"id": "zh_female_gaolengyujie_uranus_bigtts", "name": "高冷御姐 2.0", "lang": "中文"},
    {"id": "zh_female_wenroumama_uranus_bigtts", "name": "温柔妈妈 2.0", "lang": "中文"},
    {"id": "zh_female_kefunvsheng_uranus_bigtts", "name": "暖阳女声 2.0", "lang": "中文"},
    {"id": "zh_female_xiaoxue_uranus_bigtts", "name": "儿童绘本 2.0", "lang": "中文"},
    {"id": "zh_male_dayi_uranus_bigtts", "name": "大壹 2.0", "lang": "中文"},
    {"id": "zh_male_sunwukong_uranus_bigtts", "name": "猴哥 2.0", "lang": "中文"},
    {"id": "en_male_tim_uranus_bigtts", "name": "Tim 2.0", "lang": "英文"},
    {"id": "en_female_dacey_uranus_bigtts", "name": "Dacey 2.0", "lang": "英文"},
    {"id": "en_female_stokie_uranus_bigtts", "name": "Stokie 2.0", "lang": "英文"},
    {"id": "ja_male_yusuke_uranus_bigtts", "name": "Yusuke 2.0", "lang": "日文"},
    {"id": "ko_male_m03_uranus_bigtts", "name": "Minho 2.0", "lang": "韩文"},
]


@dataclass(frozen=True)
class TtsSynthOutcome:
    audio: bytes | None = None
    mime: str = "audio/mpeg"
    error: str = ""
    status_code: int | None = None

    @property
    def ok(self) -> bool:
        return bool(self.audio)


def volc_tts_configured() -> bool:
    return bool(_api_key())


def _api_key() -> str:
    key = ca_env.pick_default("", "VOLC_TTS_API_KEY").strip()
    if key:
        return key
    return ca_env.pick_default("", "VOLC_ASR_API_KEY").strip()


def default_speaker() -> str:
    return ca_env.pick_default(DEFAULT_SPEAKER, "VOLC_TTS_SPEAKER").strip() or DEFAULT_SPEAKER


def normalize_speaker(speaker: str | None) -> str:
    s = (speaker or "").strip()
    if not s or len(s) > 128:
        return default_speaker()
    return s


def _max_chars() -> int:
    try:
        return max(1, min(int(os.environ.get("CODEAGENT_TTS_MAX_CHARS", "2000") or 2000), 10000))
    except ValueError:
        return 2000


def _timeout() -> int:
    try:
        return max(10, int(os.environ.get("CODEAGENT_TTS_TIMEOUT_SEC", "120") or 120))
    except ValueError:
        return 120


def parse_json_blocks(text: str) -> list[dict]:
    """解析 chunked 响应体：多个 JSON 对象直接串联，可能被 chunk 边界切开。"""
    out: list[dict] = []
    dec = json.JSONDecoder()
    i, n = 0, len(text)
    while i < n:
        while i < n and text[i] in " \r\n\t":
            i += 1
        if i >= n:
            break
        try:
            obj, end = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            break  # 半块（响应被截断）→ 忽略尾部
        if isinstance(obj, dict):
            out.append(obj)
        i = end
    return out


def _decode_blocks(blocks: list[dict]) -> tuple[bytes | None, str, int | None]:
    parts: list[bytes] = []
    for b in blocks:
        code = b.get("code")
        try:
            code_int = int(code) if code is not None else 0
        except (TypeError, ValueError):
            code_int = 0
        if code_int not in OK_CODES:
            msg = str(b.get("message") or "").strip() or f"火山 TTS 错误 code={code_int}"
            return None, msg, code_int
        data = b.get("data")
        if data:
            try:
                parts.append(base64.b64decode(data))
            except (ValueError, TypeError) as e:
                return None, f"火山 TTS 音频块 base64 解码失败: {e}", None
    if not parts:
        return None, "火山 TTS 返回空音频", None
    return b"".join(parts), "", None


def synthesize_volc_speech_with_detail(
    text: str,
    *,
    speaker: str | None = None,
    audio_format: str = "mp3",
    sample_rate: int = 24000,
) -> TtsSynthOutcome:
    key = _api_key()
    if not key:
        return TtsSynthOutcome(error="火山 TTS 未配置（config/env 里配置 VOLC_ASR_API_KEY 或 VOLC_TTS_API_KEY）")

    raw = (text or "").strip()
    if not raw:
        return TtsSynthOutcome(error="text required")
    raw = raw[: _max_chars()]

    url = ca_env.pick_default(DEFAULT_URL, "VOLC_TTS_URL").strip() or DEFAULT_URL
    headers = {
        "X-Api-Key": key,
        "X-Api-Resource-Id": ca_env.pick_default(DEFAULT_RESOURCE_ID, "VOLC_TTS_RESOURCE_ID").strip()
        or DEFAULT_RESOURCE_ID,
        "X-Api-Request-Id": str(uuid.uuid4()),
        "Content-Type": "application/json",
    }
    payload = {
        "user": {"uid": "codeagent"},
        "req_params": {
            "text": raw,
            "speaker": normalize_speaker(speaker),
            "audio_params": {"format": audio_format, "sample_rate": sample_rate},
        },
    }

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=_timeout())
    except Exception as e:
        logger.warning("火山 TTS 请求失败: %s", e)
        return TtsSynthOutcome(error=str(e) or "火山 TTS 请求失败")

    if resp.status_code != 200:
        body = (resp.text or "")[:300]
        return TtsSynthOutcome(error=f"火山 TTS HTTP {resp.status_code}: {body}", status_code=resp.status_code)

    raw_body = resp.content
    if len(raw_body) > _MAX_RESPONSE_BYTES:
        return TtsSynthOutcome(error="火山 TTS 响应体过大")
    blocks = parse_json_blocks(raw_body.decode("utf-8", errors="replace"))
    if not blocks:
        return TtsSynthOutcome(error="火山 TTS 返回无法解析")

    audio, err, code = _decode_blocks(blocks)
    if audio is None:
        return TtsSynthOutcome(error=err, status_code=code)
    mime = {"mp3": "audio/mpeg", "wav": "audio/wav", "pcm": "audio/pcm", "ogg_opus": "audio/ogg"}.get(
        audio_format, "audio/mpeg"
    )
    return TtsSynthOutcome(audio=audio, mime=mime)
