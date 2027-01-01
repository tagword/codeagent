"""Web UI auth + bootstrap-flag endpoints — split out of ``webui_api_app``.

Mounted at ``/api/ui`` (outer ``Mount("/api/ui")`` adds the prefix).

Unlike the self-contained health handlers, these need ``project_root`` (to read
the configured webui token), so they live behind a ``build_routes(project_root)``
factory that closes over it — the same closure style as the original
``build_webui_api_app``, but scoped to just this domain.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from codeagent.web import totp as totp_svc
from codeagent.web.auth_impl import (
    COOKIE_TTL_SEC,
    LEGACY_COOKIE_NAME,
    cookie_name_for,
    cookie_secure,
    get_webui_cookie_value,
    get_webui_token,
    make_webui_cookie_value,
)
from seed.integrations.cron_sched import cron_status_for_ui

logger = logging.getLogger(__name__)

# 429 响应统一结构：detail + retry_after（同时带 Retry-After 头，HTTP 客户端可直接读）
def _too_many_attempts(retry_after: int) -> JSONResponse:
    retry_after = max(1, int(retry_after))
    return JSONResponse(
        {"detail": "too many attempts", "retry_after": retry_after},
        status_code=429,
        headers={"Retry-After": str(retry_after)},
    )


def _issue_login_response(tok: str) -> JSONResponse:
    """签发与长 token 登录完全相同的 cookie（TOTP 登录与 token 登录共用）。"""
    from codeagent.web.auth_impl import ws_query_token_bridge_enabled

    payload: dict[str, Any] = {"ok": True}
    if ws_query_token_bridge_enabled():
        # Lets embedded / cookie-less WebSocket clients pass ?webui_token= on /ws (opt-in; see webui_auth).
        payload["ws_query_token"] = tok

    resp = JSONResponse(payload)
    resp.set_cookie(
        cookie_name_for(tok),
        make_webui_cookie_value(tok),
        max_age=COOKIE_TTL_SEC,
        httponly=True,
        samesite="lax",
        secure=cookie_secure(),
        path="/",
    )
    # 清理旧固定名残留：老用户升级后首个请求会带 ca_webui，登录成功后抹掉
    resp.delete_cookie(LEGACY_COOKIE_NAME, path="/")
    return resp


def build_auth_routes(project_root: Path) -> list[Route]:
    """Return the auth + bootstrap-flag routes for ``webui_api_app``."""

    async def api_flags(request: Request) -> JSONResponse:
        try:
            cron = cron_status_for_ui()
        except Exception as e:
            logger.exception("cron_status_for_ui")
            cron = {"error": str(e)}
        return JSONResponse(
            {
                "sessions_ui": True,
                "ws_enabled": True,
                "cron": cron,
            }
        )

    async def api_auth_status(request: Request) -> JSONResponse:
        from codeagent.web.auth_impl import verify_webui_cookie

        tok = get_webui_token(project_root)
        totp_enabled = totp_svc.totp_enabled(project_root)
        if not tok:
            return JSONResponse(
                {"auth_required": False, "authenticated": True, "totp_enabled": totp_enabled}
            )
        ok = bool(verify_webui_cookie(tok, get_webui_cookie_value(request.cookies, tok)))
        return JSONResponse(
            {"auth_required": True, "authenticated": ok, "totp_enabled": totp_enabled}
        )

    async def api_auth_login(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"detail": "invalid json"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"detail": "invalid json"}, status_code=400)
        tok = get_webui_token(project_root)
        if not tok:
            return JSONResponse({"detail": "webui token not configured"}, status_code=400)

        # 限速是前置门：锁定期间 token / TOTP 两种入口一律 429（全局计数，不信任 X-Forwarded-For）
        retry_after = totp_svc.login_limiter.retry_after()
        if retry_after:
            return _too_many_attempts(retry_after)

        totp_code = body.get("totp")
        if totp_code is not None and str(totp_code).strip():
            return _login_with_totp(tok, str(totp_code))

        if "token" in body:
            presented = str(body.get("token") or "").strip()
            if presented != tok:
                # 空值属客户端漏填，不计失败；非空错值计失败，连续失败触发锁定
                if presented:
                    locked = totp_svc.login_limiter.record_failure()
                    if locked:
                        return _too_many_attempts(locked)
                return JSONResponse({"detail": "invalid token"}, status_code=401)
            totp_svc.login_limiter.record_success()
            return _issue_login_response(tok)

        return JSONResponse({"detail": "missing credentials"}, status_code=400)

    def _login_with_totp(tok: str, raw_code: str) -> JSONResponse:
        secret = totp_svc.get_totp_secret(project_root)
        if not secret:
            # TOTP 未配置：等同入口关闭，不签发 cookie，也不计失败
            return JSONResponse({"detail": "totp not configured"}, status_code=401)
        if not totp_svc.login_replay.verify(secret, raw_code):
            locked = totp_svc.login_limiter.record_failure()
            if locked:
                return _too_many_attempts(locked)
            return JSONResponse({"detail": "invalid code"}, status_code=401)
        totp_svc.login_limiter.record_success()
        return _issue_login_response(tok)

    async def api_auth_logout(request: Request) -> JSONResponse:
        resp = JSONResponse({"ok": True})
        tok = get_webui_token(project_root)
        resp.delete_cookie(cookie_name_for(tok) if tok else LEGACY_COOKIE_NAME, path="/")
        resp.delete_cookie(LEGACY_COOKIE_NAME, path="/")
        return resp

    return [
        Route("/flags", api_flags, methods=["GET"]),
        Route("/auth/status", api_auth_status, methods=["GET"]),
        Route("/auth", api_auth_login, methods=["POST"]),
        Route("/auth/logout", api_auth_logout, methods=["POST"]),
    ]
