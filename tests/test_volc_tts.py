"""火山引擎豆包 TTS（V3 单向流式）纯函数与 provider 路由测试。"""

import base64
import json

from codeagent.core import volc_tts as vt


# ---------- parse_json_blocks ----------
def test_parse_blocks_concatenated():
    body = json.dumps({"code": 0, "data": "AAA"}) + json.dumps({"code": 20000000, "message": "OK"})
    blocks = vt.parse_json_blocks(body)
    assert [b["code"] for b in blocks] == [0, 20000000]


def test_parse_blocks_ignores_truncated_tail():
    body = json.dumps({"code": 0, "data": "AAA"}) + '{"code":0,"da'
    blocks = vt.parse_json_blocks(body)
    assert len(blocks) == 1


def test_parse_blocks_empty():
    assert vt.parse_json_blocks("") == []
    assert vt.parse_json_blocks("not json") == []


# ---------- _decode_blocks ----------
def test_decode_blocks_joins_audio():
    a = base64.b64encode(b"ID3").decode()
    b = base64.b64encode(b"rest").decode()
    audio, err, code = vt._decode_blocks([{"code": 0, "data": a}, {"code": 20000000, "data": b}])
    assert audio == b"ID3rest" and err == "" and code is None


def test_decode_blocks_error_code():
    audio, err, code = vt._decode_blocks([{"code": 55000000, "message": "resource ID is mismatched"}])
    assert audio is None and "mismatched" in err and code == 55000000


def test_decode_blocks_empty_audio():
    audio, err, _ = vt._decode_blocks([{"code": 20000000, "message": "OK"}])
    assert audio is None and "空音频" in err


def test_decode_blocks_bad_base64():
    audio, err, _ = vt._decode_blocks([{"code": 0, "data": "!!!not-b64!!!"}])
    assert audio is None and "base64" in err


# ---------- speaker / config ----------
def test_normalize_speaker_default(monkeypatch):
    monkeypatch.setattr(vt, "default_speaker", lambda: "zh_female_vv_uranus_bigtts")
    assert vt.normalize_speaker("") == "zh_female_vv_uranus_bigtts"
    assert vt.normalize_speaker("x" * 200) == "zh_female_vv_uranus_bigtts"
    assert vt.normalize_speaker("zh_male_m191_uranus_bigtts") == "zh_male_m191_uranus_bigtts"


def test_configured_falls_back_to_asr_key(monkeypatch):
    monkeypatch.setenv("VOLC_TTS_API_KEY", "")
    monkeypatch.setenv("VOLC_ASR_API_KEY", "k-asr")
    assert vt.volc_tts_configured() is True
    monkeypatch.setenv("VOLC_ASR_API_KEY", "")
    assert vt.volc_tts_configured() is False


def test_synth_requires_text(monkeypatch):
    monkeypatch.setenv("VOLC_TTS_API_KEY", "k")
    out = vt.synthesize_volc_speech_with_detail("   ")
    assert not out.ok and "text required" in out.error


def test_synth_not_configured(monkeypatch):
    monkeypatch.setenv("VOLC_TTS_API_KEY", "")
    monkeypatch.setenv("VOLC_ASR_API_KEY", "")
    out = vt.synthesize_volc_speech_with_detail("你好")
    assert not out.ok and "未配置" in out.error


class _FakeResp:
    def __init__(self, status_code=200, content=b"", text=""):
        self.status_code = status_code
        self.content = content
        self.text = text


def test_synth_success(monkeypatch):
    monkeypatch.setenv("VOLC_TTS_API_KEY", "k")
    body = (json.dumps({"code": 0, "data": base64.b64encode(b"MP3").decode()})
            + json.dumps({"code": 20000000, "message": "OK"})).encode()
    captured = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured.update(url=url, json=json, headers=headers)
        return _FakeResp(200, body)

    monkeypatch.setattr(vt.requests, "post", fake_post)
    out = vt.synthesize_volc_speech_with_detail("你好", speaker="zh_male_m191_uranus_bigtts")
    assert out.ok and out.audio == b"MP3" and out.mime == "audio/mpeg"
    assert captured["headers"]["X-Api-Key"] == "k"
    assert captured["headers"]["X-Api-Resource-Id"] == "seed-tts-2.0"
    assert captured["json"]["req_params"]["speaker"] == "zh_male_m191_uranus_bigtts"
    assert captured["json"]["req_params"]["audio_params"]["format"] == "mp3"


def test_synth_http_error(monkeypatch):
    monkeypatch.setenv("VOLC_TTS_API_KEY", "k")
    monkeypatch.setattr(vt.requests, "post", lambda *a, **k: _FakeResp(401, b"", "unauthorized"))
    out = vt.synthesize_volc_speech_with_detail("你好")
    assert not out.ok and out.status_code == 401 and "401" in out.error


def test_synth_body_error_code(monkeypatch):
    monkeypatch.setenv("VOLC_TTS_API_KEY", "k")
    body = json.dumps({"code": 55000000, "message": "resource ID is mismatched"}).encode()
    monkeypatch.setattr(vt.requests, "post", lambda *a, **k: _FakeResp(200, body))
    out = vt.synthesize_volc_speech_with_detail("你好")
    assert not out.ok and out.status_code == 55000000


# ---------- provider 路由 ----------
def test_resolve_provider_routing(monkeypatch):
    from codeagent.server import tts_api

    monkeypatch.setattr(tts_api, "minimax_tts_configured", lambda: True)
    assert tts_api._resolve_provider("male-qn-qingse", "speech-2.8-turbo") == "minimax"
    assert tts_api._resolve_provider("zh_female_vv_uranus_bigtts", "") == "volc"
    assert tts_api._resolve_provider("", "seed-tts-2.0") == "volc"
    # MiniMax 未配置但有火山 → 走火山
    monkeypatch.setattr(tts_api, "minimax_tts_configured", lambda: False)
    monkeypatch.setattr(tts_api.volc_tts, "volc_tts_configured", lambda: True)
    assert tts_api._resolve_provider("", "") == "volc"
