"""用户说话录音落地（本地 wav + 识别文本 sidecar）。

开关在前端（localStorage ``oa_save_voice_audio``）；本模块只负责落盘：
    <root>/YYYY-MM-DD/HHMMSS-mmm.wav   （16k/16bit/mono PCM → wav）
    <root>/YYYY-MM-DD/HHMMSS-mmm.txt   （识别出的文本，若已知）

根目录：``CODEAGENT_VOICE_RECORD_DIR``，默认 ``~/.codeagent/recordings``。
"""

from __future__ import annotations

import re
import time
import wave
from io import BytesIO
from pathlib import Path

from codeagent.core import env as ca_env

ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}/\d{6}-\d{3}(?:-\d+)?$")
MAX_TEXT_LEN = 4000


def root_dir() -> Path:
    raw = ca_env.pick_nonempty(ca_env.VOICE_RECORD_DIR)
    return Path(raw).expanduser() if raw else Path.home() / ".codeagent" / "recordings"


def _wav_bytes(pcm: bytes, sample_rate: int) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _resolve(rel_id: str, suffix: str) -> Path:
    """校验 id 并解析到 root 内的安全路径（防目录穿越）。"""
    if not isinstance(rel_id, str) or not ID_RE.match(rel_id):
        raise ValueError("invalid recording id")
    root = root_dir().resolve()
    target = (root / (rel_id + suffix)).resolve()
    if root not in target.parents:
        raise ValueError("invalid recording id")
    return target


def save(pcm: bytes, sample_rate: int = 16000) -> dict:
    """保存一段 16k/16bit/mono PCM，返回 {id, file, duration_ms, ts}。"""
    if not pcm or len(pcm) % 2:
        raise ValueError("pcm must be non-empty 16bit aligned bytes")
    now = time.time()
    lt = time.localtime(now)
    day = time.strftime("%Y-%m-%d", lt)
    base = time.strftime("%H%M%S", lt) + f"-{int((now % 1) * 1000):03d}"
    day_dir = root_dir() / day
    day_dir.mkdir(parents=True, exist_ok=True)
    rel_id = f"{day}/{base}"
    n = 1
    while (day_dir / (Path(rel_id).name + ".wav")).exists():
        rel_id = f"{day}/{base}-{n}"
        n += 1
    target = day_dir / (Path(rel_id).name + ".wav")
    target.write_bytes(_wav_bytes(pcm, sample_rate))
    return {
        "id": rel_id,
        "file": str(target),
        "duration_ms": len(pcm) // 2 * 1000 // sample_rate,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S", lt),
    }


def set_text(rel_id: str, text: str) -> None:
    """把识别文本写到同名 .txt sidecar。"""
    target = _resolve(rel_id, ".txt")
    target.write_text(str(text or "")[:MAX_TEXT_LEN], encoding="utf-8")


def status() -> dict:
    root = root_dir()
    today = time.strftime("%Y-%m-%d", time.localtime())
    day_dir = root / today
    return {
        "dir": str(root),
        "today": str(day_dir),
        "today_count": len(list(day_dir.glob("*.wav"))) if day_dir.is_dir() else 0,
    }
