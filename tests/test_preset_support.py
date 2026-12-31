"""codeagent.core.audio_models / vision_models 纯函数单元测试。

聚焦无外部依赖的纯函数：
1. preset_supports_audio（audio_models）
2. preset_supports_vision（vision_models）

覆盖：True/False/缺字段/None/非 dict/类型错误。
"""
from codeagent.core.audio_models import preset_supports_audio
from codeagent.core.vision_models import preset_supports_vision


# ---------- preset_supports_audio ----------
def test_audio_supports_true():
    assert preset_supports_audio({"supports_audio": True}) is True


def test_audio_supports_false():
    assert preset_supports_audio({"supports_audio": False}) is False


def test_audio_missing_field_false():
    assert preset_supports_audio({"id": "x"}) is False


def test_audio_empty_dict_false():
    assert preset_supports_audio({}) is False


def test_audio_none_false():
    assert preset_supports_audio(None) is False


def test_audio_non_dict_false():
    assert preset_supports_audio("not-a-dict") is False
    assert preset_supports_audio(123) is False
    assert preset_supports_audio(["list"]) is False


def test_audio_truthy_non_bool_treated_false():
    # 只有严格 is True 才支持；truthy 但非 bool 不算
    assert preset_supports_audio({"supports_audio": 1}) is False
    assert preset_supports_audio({"supports_audio": "yes"}) is False


# ---------- preset_supports_vision ----------
def test_vision_supports_true():
    assert preset_supports_vision({"supports_vision": True}) is True


def test_vision_supports_false():
    assert preset_supports_vision({"supports_vision": False}) is False


def test_vision_missing_field_false():
    assert preset_supports_vision({"id": "x"}) is False


def test_vision_empty_dict_false():
    assert preset_supports_vision({}) is False


def test_vision_none_false():
    assert preset_supports_vision(None) is False


def test_vision_non_dict_false():
    assert preset_supports_vision("not-a-dict") is False
    assert preset_supports_vision(123) is False
    assert preset_supports_vision(["list"]) is False


def test_vision_truthy_non_bool_treated_false():
    assert preset_supports_vision({"supports_vision": 1}) is False
    assert preset_supports_vision({"supports_vision": "yes"}) is False


# ---------- 多能力 capabilities 列表 ----------
def test_audio_supports_via_capabilities_list():
    assert preset_supports_audio({"capabilities": ["chat", "audio"]}) is True
    assert preset_supports_audio({"capabilities": ["CHAT", " Audio "]}) is True
    assert preset_supports_audio({"capabilities": ["chat", "vision"]}) is False


def test_vision_supports_via_capabilities_list():
    assert preset_supports_vision({"capabilities": ["chat", "vision"]}) is True
    assert preset_supports_vision({"capabilities": ["chat", "image"]}) is False


def test_capabilities_list_keeps_legacy_flag_support():
    # 老数据（只有 supports_* 布尔）仍然有效
    assert preset_supports_vision({"supports_vision": True}) is True
    assert preset_supports_audio({"supports_audio": True}) is True


# ---------- default_presets 槽位 ↔ 能力映射 ----------
def test_slot_capability_roundtrip():
    from codeagent.core.default_presets import capability_slot, slot_capability

    assert slot_capability("image_gen") == "image"
    assert capability_slot("image") == "image_gen"
    # 未知槽位/能力原样返回
    assert slot_capability("chat") == "chat"
    assert capability_slot("vision") == "vision"


# ---------- POST /api/ui/llm/presets/default：一次只设一个槽位 ----------

def _preset_routes_client(tmp_path):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from codeagent.server.webui_handlers_envllm import build_envllm_routes

    return TestClient(Starlette(routes=build_envllm_routes(tmp_path)))


def test_default_endpoint_sets_only_requested_slot(tmp_path, monkeypatch):
    monkeypatch.setenv("SEED_PROJECT_ROOT", str(tmp_path))
    from seed.core.llm_presets import save_presets

    save_presets([
        {
            "id": "multi", "name": "Multi", "provider": "deepseek",
            "base_url": "https://example.com/v1", "model": "m", "api_key": "k",
            "capabilities": ["chat", "vision", "image"],
            "supports_vision": True, "supports_image_gen": True,
        },
    ])
    c = _preset_routes_client(tmp_path)
    r = c.post("/llm/presets/default", json={"preset_id": "multi", "use_type": "vision"})
    assert r.status_code == 200
    ids = r.json()["default_preset_ids"]
    assert ids == {"vision": "multi"}  # 不展开到 chat / image_gen


def test_default_endpoint_normalizes_image_to_image_gen(tmp_path, monkeypatch):
    monkeypatch.setenv("SEED_PROJECT_ROOT", str(tmp_path))
    c = _preset_routes_client(tmp_path)
    r = c.post("/llm/presets/default", json={"preset_id": "p", "use_type": "image"})
    assert r.status_code == 200
    assert r.json()["default_preset_ids"] == {"image_gen": "p"}


def test_default_endpoint_clears_slot_with_empty_preset_id(tmp_path, monkeypatch):
    monkeypatch.setenv("SEED_PROJECT_ROOT", str(tmp_path))
    c = _preset_routes_client(tmp_path)
    c.post("/llm/presets/default", json={"preset_id": "p", "use_type": "music"})
    r = c.post("/llm/presets/default", json={"preset_id": "", "use_type": "music"})
    assert r.status_code == 200
    assert r.json()["default_preset_ids"] == {}


def test_default_endpoint_rejects_unknown_slot(tmp_path, monkeypatch):
    monkeypatch.setenv("SEED_PROJECT_ROOT", str(tmp_path))
    c = _preset_routes_client(tmp_path)
    r = c.post("/llm/presets/default", json={"preset_id": "p", "use_type": "bogus"})
    assert r.status_code == 400


def test_minimax_speech_preset_preferred_over_chat_default(monkeypatch):
    """勾了 speech 能力的 preset 优先用于朗读（即使对话默认是另一个 minimax 预设）。"""
    import codeagent.core.speech_synth as ss
    import seed.core.llm_presets as lp

    presets = [
        {
            "id": "chat-m", "provider": "minimax", "api_key": "chatkey",
            "base_url": "https://api.minimaxi.com/v1", "model": "MiniMax-M2",
            "capabilities": ["chat"],
        },
        {
            "id": "tts-m", "provider": "minimax", "api_key": "ttskey",
            "base_url": "https://api.minimaxi.com/v1", "model": "speech-02",
            "capabilities": ["speech"],
        },
    ]
    monkeypatch.setattr(lp, "load_presets", lambda: presets)
    monkeypatch.setattr(lp, "get_default_preset_id", lambda: "chat-m")
    key, _host = ss._minimax_credentials_from_llm_presets()
    assert key == "ttskey"
