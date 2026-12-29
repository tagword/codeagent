"""用户说话录音本地保存（voice_recording + /api/audio/record*）单元测试。"""

import asyncio
import base64
import json
import wave
from io import BytesIO

from codeagent.core import voice_recording as vr
from codeagent.server import audio_record_api as api


class _Req:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


def _call(fn, payload):
    return asyncio.run(fn(_Req(payload)))


def _body(resp):
    return json.loads(resp.body.decode("utf-8"))


def _pcm(seconds: float) -> bytes:
    return b"\x00\x01" * int(16000 * seconds)


def test_save_writes_wav_and_returns_meta(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEAGENT_VOICE_RECORD_DIR", str(tmp_path))
    res = api_audio_record_ok(tmp_path, _pcm(1.5))
    assert len(res["id"]) > 10 and res["id"].endswith(res["file"].rsplit("/", 1)[-1].replace(".wav", ""))
    path = tmp_path / res["id"].replace("/", "/", 1)
    assert path.with_suffix(".wav").exists()
    with wave.open(BytesIO(path.with_suffix(".wav").read_bytes()), "rb") as w:
        assert w.getframerate() == 16000
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getnframes() == 24000
    assert res["duration_ms"] == 1500
    assert res["ts"]


def api_audio_record_ok(root, pcm):
    payload = {"audio_base64": base64.b64encode(pcm).decode(), "sample_rate": 16000}
    resp = _call(api.api_audio_record, payload)
    assert resp.status_code == 200
    return _body(resp)


def test_same_millisecond_names_do_not_collide(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEAGENT_VOICE_RECORD_DIR", str(tmp_path))
    real_time = vr.time
    class _FakeTime:
        def time(self):
            return 1766500000.123
        def localtime(self, t=None):
            return real_time.localtime(t)
        def strftime(self, fmt, t=None):
            return real_time.strftime(fmt, t)
    monkeypatch.setattr(vr, "time", _FakeTime())
    a = vr.save(_pcm(0.5))
    b = vr.save(_pcm(0.5))
    assert a["id"] != b["id"]
    assert (tmp_path / (b["id"] + ".wav")).exists()


def test_set_text_sidecar(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEAGENT_VOICE_RECORD_DIR", str(tmp_path))
    res = vr.save(_pcm(0.5))
    resp = _call(api.api_audio_record_text, {"id": res["id"], "text": "你好呀"})
    assert resp.status_code == 200
    assert (tmp_path / (res["id"] + ".txt")).read_text(encoding="utf-8") == "你好呀"


def test_text_rejects_path_traversal(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEAGENT_VOICE_RECORD_DIR", str(tmp_path))
    for bad in ("../../etc/passwd", "/etc/passwd", "2026-12-24/../x", "", "abc"):
        resp = _call(api.api_audio_record_text, {"id": bad, "text": "x"})
        assert resp.status_code == 400, bad


def test_record_endpoint_validates_audio(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEAGENT_VOICE_RECORD_DIR", str(tmp_path))
    assert _call(api.api_audio_record, {}).status_code == 400
    assert _call(api.api_audio_record, {"audio_base64": ""}).status_code == 400
    assert _call(api.api_audio_record, {"audio_base64": "A", "sample_rate": 8000}).status_code == 400
    assert list(tmp_path.glob("**/*.wav")) == []


def test_status_counts_today(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEAGENT_VOICE_RECORD_DIR", str(tmp_path))
    st = _body(_call(api.api_audio_record_status, {}))
    assert st["dir"] == str(tmp_path) and st["today_count"] == 0
    vr.save(_pcm(0.5))
    vr.save(_pcm(0.5))
    assert _body(_call(api.api_audio_record_status, {}))["today_count"] == 2
