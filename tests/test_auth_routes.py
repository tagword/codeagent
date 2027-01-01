"""codeagent.web.auth_impl 认证路由白名单单元测试（安全回归）。

锁定 is_setup_bootstrap_route / is_public_webui_route 的白名单行为，
防止未来误改导致认证绕过或误拦截。

覆盖：
1. setup 引导路由：setup 相关 API 免 cookie
2. 公开路由：webhook/静态资源/health 等免登录
3. 非白名单路由必须返回 False（受保护）
"""
from codeagent.web import auth_impl as ai


# ---------- is_setup_bootstrap_route ----------
def test_setup_api_prefix_allowed():
    assert ai.is_setup_bootstrap_route("/api/ui/setup/status", "GET") is True
    assert ai.is_setup_bootstrap_route("/api/ui/setup/anything", "POST") is True


def test_setup_llm_presets_get_allowed():
    assert ai.is_setup_bootstrap_route("/api/ui/llm/presets", "GET") is True
    assert ai.is_setup_bootstrap_route("/api/ui/llm/presets", "POST") is True


def test_setup_llm_providers_allowed():
    assert ai.is_setup_bootstrap_route("/api/ui/llm/providers", "GET") is True
    assert ai.is_setup_bootstrap_route("/api/ui/llm/providers", "OPTIONS") is True


def test_setup_presets_test_post_allowed():
    assert ai.is_setup_bootstrap_route("/api/ui/llm/presets/test", "POST") is True
    assert ai.is_setup_bootstrap_route("/api/ui/llm/presets/test", "OPTIONS") is True
    # GET 不在白名单
    assert ai.is_setup_bootstrap_route("/api/ui/llm/presets/test", "GET") is False


def test_setup_env_chat_post_allowed():
    assert ai.is_setup_bootstrap_route("/api/ui/env/chat", "POST") is True
    # GET 不在白名单
    assert ai.is_setup_bootstrap_route("/api/ui/env/chat", "GET") is False


def test_setup_non_whitelisted_denied():
    assert ai.is_setup_bootstrap_route("/api/ui/auth", "POST") is False
    assert ai.is_setup_bootstrap_route("/api/chat", "POST") is False
    assert ai.is_setup_bootstrap_route("/", "GET") is False


# ---------- is_public_webui_route ----------
def test_public_webhook_prefix():
    assert ai.is_public_webui_route("/webhook/anything", "POST") is True


def test_public_setup_and_flags():
    assert ai.is_public_webui_route("/setup", "GET") is True
    assert ai.is_public_webui_route("/api/ui/flags", "GET") is True


def test_public_auth_endpoints():
    assert ai.is_public_webui_route("/api/ui/auth/status", "GET") is True
    assert ai.is_public_webui_route("/api/ui/auth", "POST") is True
    assert ai.is_public_webui_route("/api/ui/auth/logout", "POST") is True


def test_public_llm_providers_get():
    assert ai.is_public_webui_route("/api/ui/llm/providers", "GET") is True


def test_public_file_serve_and_static():
    assert ai.is_public_webui_route("/api/file-serve", "GET") is True
    assert ai.is_public_webui_route("/icon.png", "GET") is True
    assert ai.is_public_webui_route("/health", "GET") is True


def test_public_denies_protected_routes():
    # 受保护路由必须返回 False
    assert ai.is_public_webui_route("/api/ui/env/chat", "GET") is False
    assert ai.is_public_webui_route("/api/chat", "POST") is False
    assert ai.is_public_webui_route("/api/projects", "GET") is False
    assert ai.is_public_webui_route("/api/ui/llm/presets", "POST") is False


def test_public_denies_wrong_method():
    # 白名单限定了 method，错误 method 应拒绝
    assert ai.is_public_webui_route("/setup", "POST") is False
    assert ai.is_public_webui_route("/api/ui/flags", "POST") is False
    assert ai.is_public_webui_route("/icon.png", "POST") is False


# ---------- /api/ui/auth TOTP 登录 + 失败限速（见 docs/webui-totp-login.md） ----------
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from codeagent.web import totp as totp_svc  # noqa: E402

TOTP_TOKEN = "tok-totp-test-0123456789"
TOTP_SECRET = totp_svc.generate_secret()


@pytest.fixture(autouse=True)
def _reset_totp_runtime(monkeypatch):
    """限速/重放是进程级单例：每个用例前后清零，避免相互污染；默认不读环境变量 secret。"""
    monkeypatch.delenv(totp_svc.ENV_SECRET, raising=False)
    totp_svc.reset_runtime_state()
    yield
    totp_svc.reset_runtime_state()


def _make_root() -> Path:
    root = Path(tempfile.mkdtemp(prefix="auth-routes-"))
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "setup.json").write_text('{"done": true}', encoding="utf-8")
    return root


def _make_client(monkeypatch, *, totp_configured: bool = True) -> TestClient:
    monkeypatch.setenv("CODEAGENT_WEBUI_TOKEN", TOTP_TOKEN)
    root = _make_root()
    if totp_configured:
        totp_svc.save_secret(TOTP_SECRET, root)
    from codeagent.server.webui_api_app import build_webui_api_app

    return TestClient(build_webui_api_app(root))


def _current_code() -> str:
    return totp_svc.code_at(TOTP_SECRET)


def _wrong_code() -> str:
    good = _current_code()
    return good[:-1] + str((int(good[-1]) + 1) % 10)


def test_totp_login_sets_cookie_and_status_authenticated(monkeypatch):
    with _make_client(monkeypatch) as c:
        st = c.get("/auth/status").json()
        assert st["totp_enabled"] is True
        assert st["authenticated"] is False

        r = c.post("/auth", json={"totp": _current_code()})
        assert r.status_code == 200, r.text
        sc = r.headers.get_list("set-cookie")
        assert any(h.startswith(f"{ai.cookie_name_for(TOTP_TOKEN)}=") for h in sc), sc
        assert any("HttpOnly" in h for h in sc), sc

        st = c.get("/auth/status").json()
        assert st["authenticated"] is True and st["totp_enabled"] is True
        # 响应体只有 ok（不泄露 secret）
        assert TOTP_SECRET not in r.text


def test_totp_replay_same_code_rejected(monkeypatch):
    with _make_client(monkeypatch) as c:
        code = _current_code()
        assert c.post("/auth", json={"totp": code}).status_code == 200
        c.post("/auth/logout")
        # 同一 time step 的码不能二次使用
        r = c.post("/auth", json={"totp": code})
        assert r.status_code == 401, r.text


def test_wrong_code_401_then_five_failures_lockout(monkeypatch):
    with _make_client(monkeypatch) as c:
        for _ in range(totp_svc.MAX_FAILURES - 1):
            r = c.post("/auth", json={"totp": _wrong_code()})
            assert r.status_code == 401, r.text

        # 第 5 次失败 → 429 + Retry-After
        r = c.post("/auth", json={"totp": _wrong_code()})
        assert r.status_code == 429, r.text
        assert r.json()["detail"] == "too many attempts"
        retry_after = int(r.headers["Retry-After"])
        assert 0 < retry_after <= totp_svc.LOCKOUT_SEC
        assert r.json()["retry_after"] == retry_after

        # 锁定期间：正确码也被拒
        r = c.post("/auth", json={"totp": _current_code()})
        assert r.status_code == 429 and "Retry-After" in r.headers
        # 锁定期间：长 token 入口同样 429
        r = c.post("/auth", json={"token": TOTP_TOKEN})
        assert r.status_code == 429
        # 未签发任何登录 cookie
        assert c.get("/auth/status").json()["authenticated"] is False


def test_unicode_digit_code_401_and_counted_toward_lockout(monkeypatch):
    """回归：Unicode 数字曾触发 compare_digest TypeError → 500，且失败没进限速计数。"""
    with _make_client(monkeypatch) as c:
        for _ in range(totp_svc.MAX_FAILURES - 1):
            r = c.post("/auth", json={"totp": "١٢٣٤٥٦"})
            assert r.status_code == 401, r.text
        # 第 5 次失败 → 429（说明 Unicode 数字被当成无效码正常记了一次失败）
        r = c.post("/auth", json={"totp": "١٢٣٤٥٦"})
        assert r.status_code == 429, r.text
        assert r.json()["detail"] == "too many attempts"
        assert "Retry-After" in r.headers
        assert c.get("/auth/status").json()["authenticated"] is False


def test_token_login_success_clears_failure_counter(monkeypatch):
    with _make_client(monkeypatch, totp_configured=False) as c:
        for _ in range(totp_svc.MAX_FAILURES - 1):
            assert c.post("/auth", json={"token": "wrong-token"}).status_code == 401
        r = c.post("/auth", json={"token": TOTP_TOKEN})
        assert r.status_code == 200, r.text
        sc = r.headers.get_list("set-cookie")
        assert any(h.startswith(f"{ai.cookie_name_for(TOTP_TOKEN)}=") for h in sc), sc
        # 成功清零：再失败一次不会立刻触发锁定
        assert c.post("/auth", json={"token": "wrong-token"}).status_code == 401


def test_totp_disabled_when_secret_absent(monkeypatch):
    with _make_client(monkeypatch, totp_configured=False) as c:
        st = c.get("/auth/status").json()
        assert st["totp_enabled"] is False
        assert st == {"auth_required": True, "authenticated": False, "totp_enabled": False}

        r = c.post("/auth", json={"totp": "123456"})
        assert r.status_code == 401, r.text
        assert not any(ai.cookie_name_for(TOTP_TOKEN) in h for h in r.headers.get_list("set-cookie"))
        # 未配置属关闭，不计失败（5 次后也不该 429）
        for _ in range(totp_svc.MAX_FAILURES):
            assert c.post("/auth", json={"totp": "123456"}).status_code == 401

        # 长 token 登录不受影响
        assert c.post("/auth", json={"token": TOTP_TOKEN}).status_code == 200


def test_totp_missing_fields_and_bad_json(monkeypatch):
    with _make_client(monkeypatch) as c:
        assert c.post("/auth", json={}).status_code == 400
        r = c.post("/auth", content=b"not-json", headers={"Content-Type": "application/json"})
        assert r.status_code == 400
        # 空 totp 不计失败、不发 cookie
        r = c.post("/auth", json={"totp": "   "})
        assert r.status_code == 400
        assert c.get("/auth/status").json()["authenticated"] is False


def test_totp_secret_never_leaks(monkeypatch):
    with _make_client(monkeypatch) as c:
        responses = [
            c.get("/auth/status"),
            c.post("/auth", json={"totp": _wrong_code()}),
            c.post("/auth", json={"token": "wrong-token"}),
        ]
        for r in responses:
            assert TOTP_SECRET not in r.text
            assert TOTP_SECRET not in str(r.headers)
