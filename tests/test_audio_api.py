"""codeagent.server.audio_api.api_audio_transcribe 单元测试。

覆盖：参数校验 / 附件不存在 / preset 解析失败 / 转写成功 / 转写失败。
外部依赖（附件路径、preset、seed_tools 转写）用 monkeypatch 隔离。
"""

import asyncio
import json
from pathlib import Path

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


def test_missing_attachment_id_400():
    resp = _call({"agent_id": "default", "session_id": "s1"})
    assert resp.status_code == 400
    assert "attachment_id" in _body(resp)["detail"]


def test_attachment_not_found_404(monkeypatch):
    monkeypatch.setattr(audio_api, "_resolve_path", lambda a, s, i: None)
    resp = _call({"attachment_id": "abc", "agent_id": "default", "session_id": "s1"})
    assert resp.status_code == 404


def test_preset_resolution_error_422(tmp_path, monkeypatch):
    f = tmp_path / "voice.webm"
    f.write_bytes(b"x")
    monkeypatch.setattr(audio_api, "_resolve_path", lambda a, s, i: f)

    import codeagent.core.audio_models as am

    def _boom(pid=None):
        raise ValueError("audio preset required")

    monkeypatch.setattr(am, "resolve_audio_preset", _boom)
    resp = _call({"attachment_id": "abc", "audio_llm_id": "p1"})
    assert resp.status_code == 422
    assert "audio preset required" in _body(resp)["detail"]


def test_transcribe_success(tmp_path, monkeypatch):
    f = tmp_path / "voice.webm"
    f.write_bytes(b"x")
    monkeypatch.setattr(audio_api, "_resolve_path", lambda a, s, i: f)

    import seed_tools.media as media

    import codeagent.core.audio_models as am

    monkeypatch.setattr(am, "resolve_audio_preset", lambda pid=None: {"id": "p1", "model": "whisper-1"})
    called = {}

    def _fake_transcribe(preset, path, *, language="", prompt=""):
        called["preset"] = preset
        called["path"] = Path(path)
        called["language"] = language
        return "你好世界"

    monkeypatch.setattr(media, "call_audio_transcription", _fake_transcribe)

    resp = _call({
        "attachment_id": "abc",
        "agent_id": "default",
        "session_id": "s1",
        "audio_llm_id": "p1",
        "language": "zh",
    })
    assert resp.status_code == 200
    assert _body(resp) == {"text": "你好世界"}
    assert called["path"] == f
    assert called["language"] == "zh"


def test_transcribe_failure_502(tmp_path, monkeypatch):
    f = tmp_path / "voice.webm"
    f.write_bytes(b"x")
    monkeypatch.setattr(audio_api, "_resolve_path", lambda a, s, i: f)

    import seed_tools.media as media

    import codeagent.core.audio_models as am

    monkeypatch.setattr(am, "resolve_audio_preset", lambda pid=None: {"id": "p1"})

    def _fail(preset, path, **kw):
        raise ValueError("audio transcription failed (401)")

    monkeypatch.setattr(media, "call_audio_transcription", _fail)

    resp = _call({"attachment_id": "abc", "audio_llm_id": "p1"})
    assert resp.status_code == 502
    assert "audio transcription failed" in _body(resp)["detail"]
