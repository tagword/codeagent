"""Mounted at ``/api/ui`` — implements Web UI ``fetch('/api/ui/...')`` endpoints.

薄壳：路由由 ``webui_handlers_*`` 各域模块提供；纯 helper 在
``webui_api_helpers``（此处 re-export，保持既有 import 路径可用）。
"""

from __future__ import annotations

import logging
from pathlib import Path

from starlette.applications import Starlette

from .webui_api_helpers import (  # noqa: F401 — re-export for handlers/tests
    _UNASSIGNED_PROJECT_ID,
    _allowlist_path,
    _archive_session_path,
    _default_agent_id,
    _env_chat_specs,
    _env_chat_view,
    _env_view_from_specs,
    _history_payload_json_safe,
    _json_default_history,
    _llm_probe_response,
    _locate_session_file,
    _parse_env_file,
    _parse_mcp_skill_slash_command,
    _project_fs_dir,
    _resolve_env_value,
    _resolve_project_id,
    _safe_under,
    _session_history_json_for_session,
    _write_env_file_merge,
)

logger = logging.getLogger(__name__)


def build_webui_api_app(project_root: Path) -> Starlette:
    project_root = project_root.resolve()

    from seed.core.config_plane import ensure_default_config_files
    from seed.core.config_plane import project_root as project_root_fn

    from .webui_handlers_agents import build_agents_routes
    from .webui_handlers_auth import build_auth_routes
    from .webui_handlers_cronallow import build_cronallow_routes
    from .webui_handlers_envllm import build_envllm_routes
    from .webui_handlers_files import build_files_routes
    from .webui_handlers_git import build_git_routes
    from .webui_handlers_health import build_health_routes
    from .webui_handlers_mcp import build_mcp_routes
    from .webui_handlers_projects import build_projects_routes
    from .webui_handlers_sessions import build_sessions_routes
    from .webui_handlers_skills import build_skills_routes
    from .webui_handlers_teams import build_teams_routes

    ensure_default_config_files(project_root_fn())

    routes = [
        *build_auth_routes(project_root),
        *build_mcp_routes(project_root),
        *build_skills_routes(project_root),
        *build_projects_routes(project_root),
        *build_sessions_routes(project_root),
        *build_envllm_routes(project_root),
        *build_cronallow_routes(project_root),
        *build_git_routes(project_root),
        *build_files_routes(project_root),
        # Agent CRUD
        *build_agents_routes(project_root),
        # Team / Hub / Run
        *build_teams_routes(project_root),
        # Health / Watchdog
        *build_health_routes(),
    ]

    return Starlette(debug=False, routes=routes)
