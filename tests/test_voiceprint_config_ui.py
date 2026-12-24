"""配置页声纹参数的静态契约：HTML 控件 + 11e-env-config.js 读写。

背景：声纹锁升级（火山声纹 provider / 阈值）后，参数只存在于 env 文件，
配置页看不到也改不了 → 用户无法切换引擎/调阈值。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "codeagent" / "web" / "static"


def _body_html() -> str:
    return (STATIC / "body.html").read_text(encoding="utf-8")


def _env_js() -> str:
    return (STATIC / "11e-env-config.js").read_text(encoding="utf-8")


def test_config_page_has_voiceprint_controls():
    html = _body_html()
    cfg = html.split('id="page-config"', 1)[1]
    assert 'id="selVoiceprintProvider"' in cfg
    assert 'id="inpVoiceprintThreshold"' in cfg
    # 三个选项都在
    for v in ('value="auto"', 'value="volc"', 'value="campplus"'):
        assert v in cfg
    # 阈值输入限定 0-1
    assert 'id="inpVoiceprintThreshold" class="form-input-sm" min="0" max="1"' in cfg


def test_env_js_loads_and_saves_voiceprint_keys():
    js = _env_js()
    assert "CODEAGENT_VOICEPRINT_PROVIDER" in js
    assert "CODEAGENT_VOICEPRINT_THRESHOLD" in js
    assert "selVoiceprintProvider" in js
    assert "inpVoiceprintThreshold" in js
    # GET 结果回填 + 保存时带上
    assert "selVp.value = _envVal(j, 'CODEAGENT_VOICEPRINT_PROVIDER'" in js
    assert "CODEAGENT_VOICEPRINT_THRESHOLD: _parseVoiceprintThreshold(" in js


def test_env_js_validates_threshold():
    js = _env_js()
    assert "function _parseVoiceprintThreshold" in js
    assert "判定阈值必须在 0-1 之间" in js
    # 空串=用引擎默认（不报错）
    assert "if (!t) return '';" in js


def test_env_js_has_engine_hint_loader():
    js = _env_js()
    assert "async function loadVoiceprintEngineHint" in js
    assert "'/api/audio/voiceprint'" in js
    assert 'id="voiceprintEngineHint"' in _body_html()
