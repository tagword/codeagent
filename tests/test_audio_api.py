"""codeagent.server.audio_api.api_audio_transcribe 单元测试。

覆盖：参数校验（base64 / 对齐 / 采样率 / 过短缺失）/ 未配置凭据 503 /
转写成功 / 火山失败 502 / 音频转写 preset 通道（成功、无效 id 400、失败 502）。
模型调用用 monkeypatch 隔离。
"""

import asyncio
import base64
import json

from codeagent.server import audio_api


class _FakeRequest:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


def _call(payload):
    return asyncio.run(audio_api.api_audio_transcribe(_FakeRequest(payload)))


def _body(resp):
    return json.loads(resp.body.decode("utf-8"))


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _ok_env(monkeypatch, text="你好世界"):
    from codeagent.core import volc_asr

    monkeypatch.setattr(volc_asr, "volc_asr_configured", lambda: True)
    called = {}

    async def _fake(pcm, *, sample_rate=16000, language="zh-CN", timeout=30.0):
        called.update(pcm=pcm, sample_rate=sample_rate, language=language)
        return text

    monkeypatch.setattr(volc_asr, "transcribe_pcm", _fake)
    return called


def test_missing_audio_400():
    resp = _call({})
    assert resp.status_code == 400
    assert "audio_base64" in _body(resp)["detail"]


def test_invalid_base64_400():
    # 非法字符仍会被 b64decode(validate=False) 忽略，但空内容会被拦
    resp = _call({"audio_base64": "   "})
    assert resp.status_code == 400


def test_unaligned_pcm_400():
    resp = _call({"audio_base64": _b64(b"\x00\x01\x02")})
    assert resp.status_code == 400
    assert "aligned" in _body(resp)["detail"]


def test_bad_sample_rate_400():
    resp = _call({"audio_base64": _b64(b"\x00\x00"), "sample_rate": 44100})
    assert resp.status_code == 400
    assert "sample_rate" in _body(resp)["detail"]


def test_too_long_413():
    big = b"\x00" * (audio_api.MAX_PCM_BYTES + 2)
    resp = _call({"audio_base64": _b64(big)})
    assert resp.status_code == 413


def test_missing_credentials_503(monkeypatch):
    from codeagent.core import volc_asr

    monkeypatch.setattr(volc_asr, "volc_asr_configured", lambda: False)
    resp = _call({"audio_base64": _b64(b"\x00\x01" * 100)})
    assert resp.status_code == 503
    assert "VOLC_ASR_API_KEY" in _body(resp)["detail"]


def test_transcribe_success(monkeypatch):
    called = _ok_env(monkeypatch, "今天天气不错")
    pcm = b"\x01\x00" * 320
    resp = _call({
        "audio_base64": "data:audio/pcm;base64," + _b64(pcm),
        "sample_rate": 16000,
        "language": "zh-CN",
    })
    assert resp.status_code == 200
    assert _body(resp) == {"text": "今天天气不错"}
    assert called["pcm"] == pcm
    assert called["sample_rate"] == 16000
    assert called["language"] == "zh-CN"


def test_long_audio_chunked(monkeypatch):
    """超过 15s 的音频切片送识别再拼接，避免火山一句话识别截断。"""
    from codeagent.core import volc_asr

    monkeypatch.setattr(volc_asr, "volc_asr_configured", lambda: True)
    calls = []

    async def _fake(pcm, *, sample_rate=16000, language="zh-CN", timeout=30.0):
        calls.append(len(pcm))
        return f"第{len(calls)}段"

    monkeypatch.setattr(volc_asr, "transcribe_pcm", _fake)
    pcm = b"\x01\x00" * (audio_api.VOLC_CHUNK_BYTES // 2 + 50)
    resp = _call({"audio_base64": _b64(pcm), "sample_rate": 16000})
    assert resp.status_code == 200
    assert len(calls) == 2
    assert calls[0] == audio_api.VOLC_CHUNK_BYTES
    assert _body(resp)["text"] == "第1段第2段"


def test_long_audio_partial_failure_kept(monkeypatch):
    from codeagent.core import volc_asr

    monkeypatch.setattr(volc_asr, "volc_asr_configured", lambda: True)
    n = {"i": 0}

    async def _fake(pcm, **kw):
        n["i"] += 1
        if n["i"] == 2:
            raise volc_asr.VolcAsrError("超时")
        return "第一段"

    monkeypatch.setattr(volc_asr, "transcribe_pcm", _fake)
    pcm = b"\x01\x00" * (audio_api.VOLC_CHUNK_BYTES // 2 + 50)
    resp = _call({"audio_base64": _b64(pcm), "sample_rate": 16000})
    assert resp.status_code == 200
    assert _body(resp)["text"] == "第一段"


def test_transcribe_failure_502(monkeypatch):
    from codeagent.core import volc_asr

    monkeypatch.setattr(volc_asr, "volc_asr_configured", lambda: True)

    async def _boom(pcm, **kw):
        raise volc_asr.VolcAsrError("火山语音识别超时")

    monkeypatch.setattr(volc_asr, "transcribe_pcm", _boom)
    resp = _call({"audio_base64": _b64(b"\x00\x00" * 10)})
    assert resp.status_code == 502
    assert "超时" in _body(resp)["detail"]


# ---------- 音频转写 preset 通道（Web UI 模型配置 → 语音识别） ----------


def test_preset_route_success(monkeypatch):
    from codeagent.core import audio_models

    monkeypatch.setattr(
        audio_models, "resolve_audio_preset",
        lambda pid: {"id": pid, "model": "whisper-1", "supports_audio": True},
    )
    seen = {}

    def _fake(preset, wav_bytes, language):
        seen.update(preset=preset, wav=wav_bytes, language=language)
        return "语音模型识别结果"

    monkeypatch.setattr(audio_api, "_transcribe_with_preset", _fake)
    pcm = b"\x01\x00" * 320
    resp = _call({
        "audio_base64": _b64(pcm),
        "sample_rate": 16000,
        "language": "zh-CN",
        "audio_llm_id": "p-whisper",
    })
    assert resp.status_code == 200
    assert _body(resp) == {"text": "语音模型识别结果"}
    assert seen["preset"]["model"] == "whisper-1"
    assert seen["language"] == "zh-CN"
    assert seen["wav"][:4] == b"RIFF" and seen["wav"][8:12] == b"WAVE"
    assert len(seen["wav"]) == len(pcm) + 44


def test_preset_invalid_id_400(monkeypatch):
    from codeagent.core import audio_models

    def _boom(pid):
        raise ValueError("preset nope not found")

    monkeypatch.setattr(audio_models, "resolve_audio_preset", _boom)
    resp = _call({
        "audio_base64": _b64(b"\x00\x00" * 10),
        "audio_llm_id": "nope",
    })
    assert resp.status_code == 400
    assert "not found" in _body(resp)["detail"]


def test_preset_failure_502(monkeypatch):
    from codeagent.core import audio_models

    monkeypatch.setattr(
        audio_models, "resolve_audio_preset", lambda pid: {"id": pid, "model": "whisper-1"}
    )

    def _boom(preset, wav_bytes, language):
        raise ValueError("upstream 401")

    monkeypatch.setattr(audio_api, "_transcribe_with_preset", _boom)
    resp = _call({
        "audio_base64": _b64(b"\x00\x00" * 10),
        "audio_llm_id": "p-whisper",
    })
    assert resp.status_code == 502
    assert "401" in _body(resp)["detail"]


def test_preset_language_shortened():
    assert audio_api._preset_language("zh-CN") == "zh"
    assert audio_api._preset_language("en_US") == "en"
    assert audio_api._preset_language("") == ""
