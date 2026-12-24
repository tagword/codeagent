"""本地声纹（codeagent.core.voiceprint + /api/audio/voiceprint*）单元测试。

模型推理用 monkeypatch 隔离（CI 没有 28MB ONNX 模型），覆盖：
特征形状 / 注册时长校验 / 阈值判定 / 短音频拒绝 / 未注册 / 清除 / HTTP 路由校验。
"""

import asyncio
import base64
import json

import pytest

from codeagent.core import voiceprint as vp
from codeagent.server import audio_api


class _Req:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


def _pcm(seconds: float, value: int = 1000) -> bytes:
    import struct

    n = int(16000 * seconds)
    return b"".join(struct.pack("<h", value) for _ in range(n))


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _body(resp):
    return json.loads(resp.body.decode("utf-8"))


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEAGENT_VOICEPRINT_DIR", str(tmp_path))
    monkeypatch.setenv("CODEAGENT_VOICEPRINT_PROVIDER", "campplus")
    # 假模型：按 PCM 首个样本值给出正交向量，便于验证余弦判定
    def fake_embed(pcm: bytes):
        v = [0.0] * vp.EMBED_DIM
        tag = pcm[0] % 4 if pcm else 0
        v[tag] = 1.0
        return v

    monkeypatch.setattr(vp, "available", lambda: True)
    monkeypatch.setattr(vp, "embed_pcm", fake_embed)
    return tmp_path


def test_fbank_shape():
    feats = vp.fbank80(_pcm(1.0))
    # 1s = 16000 samples → 1 + (16000-400)//160 = 98 帧
    assert feats.shape == (98, 80)
    assert feats.dtype.name == "float32"


def test_status_not_enrolled(store):
    st = vp.status()
    assert st["enrolled"] is False and st["available"] is True
    assert st["threshold"] == vp.DEFAULT_THRESHOLD


def test_enroll_too_short_raises(store):
    with pytest.raises(ValueError, match="录音太短"):
        vp.enroll(_pcm(1.0))


def test_enroll_verify_match_and_mismatch(store, monkeypatch):
    res = vp.enroll(_pcm(3.5, value=0))
    assert res["ok"] is True and res["enrolled"] is True
    assert vp.verify(_pcm(1.0, value=4))["match"] is True   # 4 % 4 == 0 → 同向量
    mism = vp.verify(_pcm(1.0, value=1))
    assert mism["match"] is False and mism["score"] == 0.0


def test_verify_not_enrolled(store):
    r = vp.verify(_pcm(1.0))
    assert r["match"] is None and r["reason"] == "not_enrolled"


def test_verify_too_short(store):
    vp.enroll(_pcm(3.5))
    r = vp.verify(_pcm(0.3))
    assert r["match"] is False and r["reason"] == "too_short" and r["score"] is None


def test_threshold_env(store, monkeypatch):
    vp.enroll(_pcm(3.5, value=0))
    monkeypatch.setenv("CODEAGENT_VOICEPRINT_THRESHOLD", "1.01")
    assert vp.threshold() == 1.0
    monkeypatch.setenv("CODEAGENT_VOICEPRINT_THRESHOLD", "bad")
    assert vp.threshold() == vp.DEFAULT_THRESHOLD


def test_clear(store):
    vp.enroll(_pcm(3.5))
    assert vp.clear() is True
    assert vp.status()["enrolled"] is False
    assert vp.clear() is False


def test_profile_file_private(store):
    vp.enroll(_pcm(3.5))
    fp = store / "voiceprint" / "owner.json"
    assert fp.is_file()
    assert (fp.stat().st_mode & 0o777) == 0o600


# ------------------------------------------------------------ HTTP 路由


def _call(fn, payload=None):
    return asyncio.run(fn(_Req(payload or {})))


def test_route_status(store):
    r = _call(audio_api.api_voiceprint_status)
    assert r.status_code == 200 and _body(r)["enrolled"] is False


def test_route_enroll_and_verify(store):
    r = _call(audio_api.api_voiceprint_enroll,
              {"audio_base64": _b64(_pcm(3.5, value=0)), "sample_rate": 16000})
    assert r.status_code == 200 and _body(r)["enrolled"] is True
    ok = _body(_call(audio_api.api_voiceprint_verify, {"audio_base64": _b64(_pcm(1.0, value=4))}))
    assert ok["match"] is True
    no = _body(_call(audio_api.api_voiceprint_verify, {"audio_base64": _b64(_pcm(1.0, value=1))}))
    assert no["match"] is False


def test_route_enroll_too_short_400(store):
    r = _call(audio_api.api_voiceprint_enroll, {"audio_base64": _b64(_pcm(1.0))})
    assert r.status_code == 400 and "录音太短" in _body(r)["detail"]


def test_route_bad_payload_400(store):
    assert _call(audio_api.api_voiceprint_verify, {}).status_code == 400
    assert _call(audio_api.api_voiceprint_verify,
                 {"audio_base64": _b64(_pcm(1.0)), "sample_rate": 8000}).status_code == 400


def test_route_clear(store):
    _call(audio_api.api_voiceprint_enroll, {"audio_base64": _b64(_pcm(3.5))})
    r = _body(_call(audio_api.api_voiceprint_clear))
    assert r["ok"] is True and r["enrolled"] is False

