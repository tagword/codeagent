"""火山声纹引擎 + 声纹服务层（provider 分发 / 注册 / 联合识别）测试。

不发真实网络请求：火山 API 与流式识别用 monkeypatch 替换。
"""

import asyncio
import base64
import json
import struct

import pytest

from codeagent.core import voiceprint as vp
from codeagent.core import voiceprint_service as svc
from codeagent.core import voiceprint_volc as vv
from codeagent.server import audio_api


def _pcm(seconds: float, value: int = 1000) -> bytes:
    return b"".join(struct.pack("<h", value) for _ in range(int(16000 * seconds)))


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _body(resp):
    return json.loads(resp.body.decode("utf-8"))


class _Req:
    def __init__(self, payload=None, headers=None, path_params=None):
        self._payload = payload or {}
        self.headers = headers or {}
        self.path_params = path_params or {}

        class _U:
            scheme = "http"
            netloc = "localhost:8099"

        self.url = _U()

    async def json(self):
        return self._payload


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEAGENT_VOICEPRINT_DIR", str(tmp_path))
    monkeypatch.setenv("CODEAGENT_VOICEPRINT_PROVIDER", "auto")
    monkeypatch.delenv("CODEAGENT_VOICEPRINT_THRESHOLD", raising=False)
    monkeypatch.setattr(vv, "configured", lambda: True)
    monkeypatch.setattr(vp, "available", lambda: False)
    return tmp_path


# ------------------------------------------------------------ 纯函数 / API 包装


def test_build_stream_config_has_voiceprint():
    cfg = vv.build_stream_config("sid-1")
    assert cfg["request"]["voiceprints"] == [{"id": "sid-1"}]
    assert cfg["request"]["enable_nonstream"] is True
    assert cfg["audio"]["rate"] == 16000


def test_parse_matches_picks_highest():
    msg = {
        "result": {
            "text": "你好",
            "utterances": [
                {"text": "你好", "attributes": {"voiceprint_matches": [
                    {"id": "a", "name": "owner", "similarity": 0.42},
                    {"id": "b", "name": "other", "similarity": 0.9123},
                ]}},
            ],
        }
    }
    text, sim, name = vv._parse_matches(msg)
    assert text == "你好" and abs(sim - 0.9123) < 1e-9 and name == "other"


def test_parse_matches_no_voiceprint():
    text, sim, name = vv._parse_matches({"result": {"text": "hi"}})
    assert text == "hi" and sim is None and name is None


def test_register_voiceprint_create_and_update(monkeypatch):
    calls = []

    def fake_invoke(action, body):
        calls.append((action, body))
        return {"Code": 1000, "SpeakID": body.get("SpeakId") or "new-sid"}

    monkeypatch.setattr(vv, "_invoke", fake_invoke)
    sid = vv.register_voiceprint("https://x/a.wav", speaker_name="owner")
    assert sid == "new-sid"
    assert calls[0][1]["Action"] == 0 and "SpeakId" not in calls[0][1]
    assert vv.register_voiceprint("https://x/b.wav", speak_id="sid-9") == "sid-9"
    assert calls[1][1]["Action"] == 1 and calls[1][1]["SpeakId"] == "sid-9"


def test_delete_voiceprint(monkeypatch):
    monkeypatch.setattr(vv, "_invoke", lambda a, b: {"Code": 1000})
    assert vv.delete_voiceprint("sid") is True


# ------------------------------------------------------------ provider 选择


def test_auto_prefers_volc_when_no_profile(env):
    assert svc.resolve_provider() == "volc"
    st = svc.status()
    assert st["provider"] == "volc" and st["available"] is True and st["enrolled"] is False
    assert st["threshold"] == svc.DEFAULT_THRESHOLDS["volc"]


def test_auto_falls_back_to_local(env, monkeypatch):
    monkeypatch.setattr(vv, "configured", lambda: False)
    monkeypatch.setattr(vp, "available", lambda: True)
    assert svc.resolve_provider() == "campplus"
    assert svc.status()["threshold"] == vp.DEFAULT_THRESHOLD


def test_explicit_provider_unavailable(env, monkeypatch):
    monkeypatch.setenv("CODEAGENT_VOICEPRINT_PROVIDER", "campplus")
    assert svc.resolve_provider() is None
    assert svc.status()["available"] is False


def test_threshold_env_override(env, monkeypatch):
    monkeypatch.setenv("CODEAGENT_VOICEPRINT_THRESHOLD", "0.7")
    assert svc.threshold("volc") == 0.7


# ------------------------------------------------------------ 注册 / 校验 / 联合识别


def _fake_register(monkeypatch, sid="sid-1"):
    seen = {}

    def reg(audio_url, *, speaker_name="owner", speak_id=None, group_id=None):
        seen.update(url=audio_url, speaker_name=speaker_name, speak_id=speak_id)
        return sid

    monkeypatch.setattr(vv, "register_voiceprint", reg)
    return seen


def test_enroll_volc_requires_public_url_and_duration(env, monkeypatch):
    _fake_register(monkeypatch)
    with pytest.raises(ValueError, match="公网音频 URL"):
        svc.enroll(_pcm(6))
    with pytest.raises(ValueError, match="太短"):
        svc.enroll(_pcm(2), audio_url="https://ca.wuuer.com/a.wav")
    with pytest.raises(ValueError, match="太长"):
        svc.enroll(_pcm(31), audio_url="https://ca.wuuer.com/a.wav")


def test_enroll_volc_writes_profile_and_verify(env, monkeypatch):
    seen = _fake_register(monkeypatch)
    res = svc.enroll(_pcm(6), audio_url="https://ca.wuuer.com/a.wav")
    assert res["ok"] and res["enrolled"] and res["provider"] == "volc"
    assert seen["url"] == "https://ca.wuuer.com/a.wav"
    prof = svc.read_profile()
    assert prof["provider"] == "volc" and prof["speak_id"] == "sid-1"
    # 更新时复用旧 SpeakId
    svc.enroll(_pcm(6), audio_url="https://ca.wuuer.com/b.wav")
    assert seen["speak_id"] == "sid-1"

    async def fake_recognize(pcm, speak_id, **kw):
        return {"text": "hi", "similarity": 0.91 if pcm[0] % 2 == 0 else 0.10, "name": "owner"}

    monkeypatch.setattr(vv, "recognize", fake_recognize)
    ok = asyncio.run(svc.verify(_pcm(1.0, value=2)))
    assert ok["match"] is True and ok["score"] == 0.91 and ok["reason"] == ""
    no = asyncio.run(svc.verify(_pcm(1.0, value=1)))
    assert no["match"] is False and no["reason"] == "mismatch"


def test_verify_too_short_without_remote_call(env, monkeypatch):
    _fake_register(monkeypatch)
    svc.enroll(_pcm(6), audio_url="https://ca.wuuer.com/a.wav")

    async def boom(*a, **k):
        raise AssertionError("should not call remote on too-short audio")

    monkeypatch.setattr(vv, "recognize", boom)
    r = asyncio.run(svc.verify(_pcm(0.3)))
    assert r["match"] is False and r["reason"] == "too_short"


def test_recognize_with_lock_volc_single_call(env, monkeypatch):
    _fake_register(monkeypatch)
    svc.enroll(_pcm(6), audio_url="https://ca.wuuer.com/a.wav")
    calls = []

    async def fake_recognize(pcm, speak_id, **kw):
        calls.append(speak_id)
        sim = 0.88 if speak_id == "sid-1" else 0.0
        return {"text": "今天天气怎么样", "similarity": sim, "name": "owner"}

    monkeypatch.setattr(vv, "recognize", fake_recognize)
    r = asyncio.run(svc.recognize_with_lock(_pcm(1.0)))
    assert r["match"] is True and r["text"] == "今天天气怎么样" and r["enrolled"] is True
    assert calls == ["sid-1"]


def test_recognize_with_lock_uses_longer_verify_window(env, monkeypatch):
    _fake_register(monkeypatch)
    svc.enroll(_pcm(6), audio_url="https://ca.wuuer.com/a.wav")
    seen = []

    async def fake_recognize(pcm, speak_id, **kw):
        seen.append(len(pcm))
        return {"text": "窗口转写", "similarity": 0.55, "name": "owner"}

    async def fake_long(pcm, *, sample_rate=16000, language="zh-CN", timeout=30.0):
        return "这一句"

    from codeagent.core import volc_asr

    monkeypatch.setattr(vv, "recognize", fake_recognize)
    monkeypatch.setattr(volc_asr, "transcribe_long", fake_long)
    r = asyncio.run(svc.recognize_with_lock(_pcm(3.0), verify_pcm=_pcm(7.0)))
    assert r["match"] is True and r["score"] == 0.55
    assert seen == [len(_pcm(7.0))], "声纹比对用长窗口"
    assert r["text"] == "这一句", "文本只取当前句"


def test_recognize_with_lock_short_mismatch_is_collecting(env, monkeypatch):
    _fake_register(monkeypatch)
    svc.enroll(_pcm(6), audio_url="https://ca.wuuer.com/a.wav")

    async def fake_recognize(pcm, speak_id, **kw):
        return {"text": "x", "similarity": 0.3, "name": "owner"}

    monkeypatch.setattr(vv, "recognize", fake_recognize)
    r = asyncio.run(svc.recognize_with_lock(_pcm(3.0)))
    assert r["match"] is False and r["reason"] == "collecting" and r["text"] == ""


def test_recognize_with_lock_not_enrolled_transcribes_only(env, monkeypatch):
    async def fake_long(pcm, *, sample_rate=16000, language="zh-CN", timeout=30.0):
        return "只转写"

    from codeagent.core import volc_asr

    monkeypatch.setattr(volc_asr, "transcribe_long", fake_long)
    r = asyncio.run(svc.recognize_with_lock(_pcm(1.0)))
    assert r["match"] is None and r["enrolled"] is False and r["text"] == "只转写"


def test_clear_volc_deletes_remote(env, monkeypatch):
    _fake_register(monkeypatch)
    svc.enroll(_pcm(6), audio_url="https://ca.wuuer.com/a.wav")
    deleted = []
    monkeypatch.setattr(vv, "delete_voiceprint", lambda sid: deleted.append(sid) or True)
    assert svc.clear() is True
    assert deleted == ["sid-1"]
    assert svc.read_profile() is None


# ------------------------------------------------------------ HTTP 路由


def test_route_enroll_volc_registers_public_audio(env, monkeypatch):
    seen = _fake_register(monkeypatch)
    req = _Req(
        {"audio_base64": _b64(_pcm(6)), "sample_rate": 16000},
        headers={"x-forwarded-proto": "https", "host": "ca.wuuer.com"},
    )
    r = asyncio.run(audio_api.api_voiceprint_enroll(req))
    assert r.status_code == 200 and _body(r)["enrolled"] is True
    assert seen["url"].startswith("https://ca.wuuer.com/api/audio/voiceprint/enroll-audio/")
    assert audio_api._ENROLL_AUDIO == {}  # 用完即清


def test_route_enroll_audio_serves_only_live_token():
    import time

    assert audio_api._ENROLL_AUDIO == {}
    token = "tok-abc"
    audio_api._ENROLL_AUDIO[token] = (b"RIFF", time.time() + 60)
    try:
        ok = asyncio.run(audio_api.api_voiceprint_enroll_audio(_Req(path_params={"token": token})))
        assert ok.status_code == 200 and ok.body == b"RIFF"
        assert ok.media_type == "audio/wav"
        bad = asyncio.run(audio_api.api_voiceprint_enroll_audio(_Req(path_params={"token": "nope"})))
        assert bad.status_code == 404
    finally:
        audio_api._ENROLL_AUDIO.pop(token, None)


def test_route_transcribe_returns_text_and_match(env, monkeypatch):
    _fake_register(monkeypatch)
    svc.enroll(_pcm(6), audio_url="https://ca.wuuer.com/a.wav")

    async def fake_recognize(pcm, speak_id, **kw):
        return {"text": "你好", "similarity": 0.9, "name": "owner"}

    monkeypatch.setattr(vv, "recognize", fake_recognize)
    monkeypatch.setattr(
        "codeagent.core.volc_asr.volc_asr_configured", lambda: True
    )
    r = asyncio.run(audio_api.api_voiceprint_transcribe(
        _Req({"audio_base64": _b64(_pcm(1.0)), "sample_rate": 16000})
    ))
    body = _body(r)
    assert r.status_code == 200 and body["match"] is True and body["text"] == "你好"


def test_route_transcribe_requires_asr_config(env, monkeypatch):
    monkeypatch.setattr("codeagent.core.volc_asr.volc_asr_configured", lambda: False)
    r = asyncio.run(audio_api.api_voiceprint_transcribe(
        _Req({"audio_base64": _b64(_pcm(1.0)), "sample_rate": 16000})
    ))
    assert r.status_code == 503


def test_public_route_whitelist_includes_enroll_audio():
    from codeagent.web import auth_impl

    assert auth_impl.is_public_webui_route("/api/audio/voiceprint/enroll-audio/xyz", "GET") is True
    assert auth_impl.is_public_webui_route("/api/audio/voiceprint/enroll", "POST") is False
