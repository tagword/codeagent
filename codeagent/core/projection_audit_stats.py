"""Storage stats for LLM projection audit snapshots (``sessions/_audit/<id>/``).

Read-only helpers used by the Web UI config panel. Walks the agent sessions
root plus every ``projects-data/<pid>/sessions/_audit`` dir and sums file
counts / bytes. Never raises: a missing dir yields zeros.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def _audit_roots() -> list[Path]:
    from seed.core.llm_sess import agent_sessions_dir

    try:
        base = Path(agent_sessions_dir(None))
    except Exception:  # noqa: BLE001
        return []
    roots: list[Path] = [base / "_audit"]
    try:
        pdata = base.parent / "projects-data"
        if pdata.is_dir():
            for pid_dir in sorted(pdata.iterdir()):
                cand = pid_dir / "sessions" / "_audit"
                if cand.is_dir():
                    roots.append(cand)
    except OSError:
        pass
    return roots


def _dir_stats(d: Path) -> dict[str, Any]:
    files = 0
    total = 0
    newest = 0.0
    try:
        for p in d.iterdir():
            if not p.is_file() or not p.name.endswith(".json"):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            files += 1
            total += st.st_size
            newest = max(newest, st.st_mtime)
    except OSError:
        pass
    return {"files": files, "bytes": total, "newest_mtime": newest}


def audit_storage_stats() -> dict[str, Any]:
    """Aggregate snapshot count / bytes across all audit roots."""
    sessions = 0
    files = 0
    total = 0
    per_root: list[dict[str, Any]] = []
    for root in _audit_roots():
        if not root.is_dir():
            continue
        root_files = 0
        root_bytes = 0
        try:
            subs = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_")]
        except OSError:
            continue
        for sub in subs:
            st = _dir_stats(sub)
            sessions += 1
            files += st["files"]
            total += st["bytes"]
            root_files += st["files"]
            root_bytes += st["bytes"]
        per_root.append({
            "root": str(root),
            "sessions": len(subs),
            "files": root_files,
            "bytes": root_bytes,
        })
    return {
        "sessions": sessions,
        "files": files,
        "bytes": total,
        "roots": per_root,
    }
