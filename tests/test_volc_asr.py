"""codeagent.core.volc_asr 单元测试（协议 + 凭据 + 响应解析）。

不联网：用假 websocket 驱动 `_read_final`，协议帧自己编自己解。
"""

import asyncio
import base64
import gzip
import json
import struct

import pytest

from codeagent.core import volc_asr

# ---------- 协议 ----------

def test_config_frame_roundtrip():
    payload = {"audio": {"format": "pcm"}, "request": {"model_name": "bigmodel"}}
    raw = volc_asr.build_config_request(payload)
    frame = volc_asr.parse_frame(raw)
    assert frame.msg_type == volc_asr.CLIENT_FULL_REQUEST
    assert frame.json() == payload


def test_audio_frame_carries_sequence_and_last_flag():
    raw = volc_asr.build_audio_request(b"\x01\x02", sequence=2)
    # 头 4 + 序号 4 + 长度 4 + 数据
    seq = struct.unpack(">i", raw[4:8])[0]
    size = struct.unpack(">I", raw[8:12])[0]
    assert seq == 2
    assert gzip.decompress(raw[12 : 12 + size]) == b"\x01\x02"
    frame = volc_asr.parse_frame(raw)
    assert frame.flags & volc_asr.FLAG_POSITIVE_SEQ
    assert frame.payload == b"\x01\x02"

    last = volc_asr.build_audio_request(b"", is_last=True, sequence=-5)
    lf = volc_asr.parse_frame(last)
    assert lf.flags & volc_asr.FLAG_LAST
    assert lf.payload == b""
    assert struct.unpack(">i", last[4:8])[0] == -5


def test_parse_error_frame_message():
    body = json.dumps({"error": "bad api key"}).encode()
    frame = volc_asr.Frame(volc_asr.SERVER_ERROR, 0, 0, 0, body)
    assert frame.is_error
    assert volc_asr.error_message(frame) == "bad api key"


def test_error_message_tolerates_leading_nul():
    payload = b"\x00\x00\x00" + json.dumps({"message": "quota exceeded"}).encode()
    frame = volc_asr.Frame(volc_asr.SERVER_ERROR, 0, 0, 0, payload)
    assert volc_asr.error_message(frame) == "quota exceeded"


def test_parse_frame_too_short():
    with pytest.raises(volc_asr.ProtocolError):
        volc_asr.parse_frame(b"\x01")


# ---------- 凭据 / 语言 ----------

def test_configured_false_without_env(monkeypatch):
    for k in ("VOLC_ASR_API_KEY", "VOLC_ASR_APPID", "VOLC_ASR_ACCESS_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert volc_asr.volc_asr_configured() is False
    with pytest.raises(volc_asr.VolcAsrError):
        volc_asr.build_headers()


def test_headers_api_key(monkeypatch):
    monkeypatch.setenv("VOLC_ASR_API_KEY", "k-123")
    monkeypatch.delenv("VOLC_ASR_APPID", raising=False)
    assert volc_asr.volc_asr_configured() is True
    h = volc_asr.build_headers()
    assert h["X-Api-Key"] == "k-123"
    assert h["X-Api-Resource-Id"] == volc_asr.DEFAULT_RESOURCE_ID
    assert h["X-Api-Request-Id"] and h["X-Api-Connect-Id"]


def test_headers_legacy_appid(monkeypatch):
    monkeypatch.delenv("VOLC_ASR_API_KEY", raising=False)
    monkeypatch.setenv("VOLC_ASR_APPID", "app")
    monkeypatch.setenv("VOLC_ASR_ACCESS_KEY", "acc")
    h = volc_asr.build_headers()
    assert h["X-Api-App-Key"] == "app"
    assert h["X-Api-Access-Key"] == "acc"
    assert "X-Api-Key" not in h


def test_resolve_lang():
    assert volc_asr.resolve_volc_lang(None) == "zh-CN"
    assert volc_asr.resolve_volc_lang("en") == "en-US"
    assert volc_asr.resolve_volc_lang("ja") == "ja-JP"
    with pytest.raises(volc_asr.VolcAsrError):
        volc_asr.resolve_volc_lang("hi")


def test_config_payload():
    p = volc_asr.build_config_payload("zh-CN", 16000)
    assert p["audio"]["format"] == "pcm"
    assert p["audio"]["rate"] == 16000
    assert p["audio"]["bits"] == 16
    assert p["audio"]["channel"] == 1
    assert p["request"]["model_name"] == "bigmodel"


# ---------- 响应解析 ----------

class _FakeWs:
    def __init__(self, frames):
        self._frames = list(frames)

    async def recv(self):
        if not self._frames:
            raise AssertionError("read past end")
        return self._frames.pop(0)


def _srv_frame(obj, seq=None) -> bytes:
    body = gzip.compress(json.dumps(obj).encode())
    flags = volc_asr.FLAG_POSITIVE_SEQ if seq is not None else 0
    head = bytes([0x11, (volc_asr.SERVER_FULL_RESPONSE << 4) | flags, 0x11, 0x00])
    if seq is not None:
        head += struct.pack(">i", seq)
    return head + struct.pack(">I", len(body)) + body


def test_read_final_returns_last_text():
    ws = _FakeWs([
        _srv_frame({"result": {"text": "你好"}}, seq=1),
        _srv_frame({"result": {"text": "你好世界"}, "is_last_package": True}, seq=2),
    ])
    assert asyncio.run(volc_asr._read_final(ws)) == "你好世界"


def test_read_final_error_frame_raises():
    body = gzip.compress(json.dumps({"error": "auth failed"}).encode())
    head = bytes([0x11, (volc_asr.SERVER_ERROR << 4), 0x11, 0x00])
    frame = head + struct.pack(">I", len(body)) + body
    ws = _FakeWs([frame])
    with pytest.raises(volc_asr.VolcAsrError, match="auth failed"):
        asyncio.run(volc_asr._read_final(ws))


def test_transcribe_pcm_requires_pcm():
    with pytest.raises(volc_asr.VolcAsrError):
        asyncio.run(volc_asr.transcribe_pcm(b""))


def test_b64_roundtrip_helper_not_needed():
    # 保证 base64 工具可用（前端同款编码能被服务端解回）
    pcm = b"\x01\x00\xff\xff"
    assert base64.b64decode(base64.b64encode(pcm)) == pcm
