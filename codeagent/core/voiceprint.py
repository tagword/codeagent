"""本地声纹（speaker embedding）识别：CAM++ ONNX + 余弦相似度。

火山引擎只提供声纹「管理」接口（注册/查询/删除），没有比对/识别接口，所以
「只听主人声音」的校验在本机完成：

- 模型：CAM++（3D-Speaker zh-cn 16k common，192 维 embedding，ONNX 28MB）
- 特征：Kaldi 风格 80 维 fbank（16k / 25ms 窗 / 10ms 步长 / hamming / pre-emphasis 0.97）
  + 逐维减均值（CMN），与 funasr WavFrontend 默认一致
- 存储：``<CODEAGENT_VOICEPRINT_DIR>/owner.json``（单主人档案：embedding + 元数据）

环境变量：
- ``CODEAGENT_VOICEPRINT_MODEL``      模型路径
      （默认 ``~/.codeagent/models/voiceprint/campplus_cn.onnx``）
- ``CODEAGENT_VOICEPRINT_DIR``        声纹档案目录（默认 ``<product_home>/voiceprint``）
- ``CODEAGENT_VOICEPRINT_THRESHOLD``  判定阈值（默认 0.42；modelscope 官方示例 0.31）
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
MIN_ENROLL_SECONDS = 3
MAX_ENROLL_SECONDS = 30
MIN_VERIFY_SECONDS = 0.6
DEFAULT_THRESHOLD = 0.42
EMBED_DIM = 192

_lock = threading.Lock()
_session = None
_session_path: str | None = None


# ---------------------------------------------------------------- 配置

def _product_home() -> Path:
    try:
        from codeagent.core.env import product_home

        return product_home()
    except Exception:  # pragma: no cover - 极端兜底
        return Path.home() / ".codeagent"


def model_path() -> Path:
    p = os.environ.get("CODEAGENT_VOICEPRINT_MODEL", "").strip()
    if p:
        return Path(p).expanduser()
    return Path.home() / ".codeagent" / "models" / "voiceprint" / "campplus_cn.onnx"


def store_dir() -> Path:
    p = os.environ.get("CODEAGENT_VOICEPRINT_DIR", "").strip()
    if p:
        return Path(p).expanduser() / "voiceprint"
    return _product_home() / "voiceprint"


def _profile_file() -> Path:
    return store_dir() / "owner.json"


def threshold() -> float:
    raw = os.environ.get("CODEAGENT_VOICEPRINT_THRESHOLD", "").strip()
    try:
        v = float(raw) if raw else DEFAULT_THRESHOLD
    except ValueError:
        v = DEFAULT_THRESHOLD
    return min(max(v, 0.0), 1.0)


def available() -> bool:
    """模型文件存在且 onnxruntime / numpy 可用。"""
    if not model_path().is_file():
        return False
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except Exception:
        return False
    return True


# ---------------------------------------------------------------- 特征 + 推理

def _mel_banks(n_mels: int = 80, n_fft: int = 512, sr: int = SAMPLE_RATE,
               low: float = 20.0, high: float = 0.0):
    import numpy as np

    high = sr / 2 if high <= 0 else high

    def mel(f: float) -> float:
        return 1127.0 * np.log(1.0 + f / 700.0)

    mels = np.linspace(mel(low), mel(high), n_mels + 2)
    freqs = 700.0 * (np.exp(mels / 1127.0) - 1.0)
    bins = np.floor((n_fft + 1) * freqs / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1), np.float32)
    for i in range(n_mels):
        left, center, right = bins[i], bins[i + 1], bins[i + 2]
        if center <= left:
            center = left + 1
        if right <= center:
            right = center + 1
        for b in range(left, center):
            fb[i, b] = (b - left) / max(1, center - left)
        for b in range(center, right):
            fb[i, b] = (right - b) / max(1, right - center)
    return fb


_FB = None
_WIN = None


def fbank80(pcm: bytes):
    """16k/16bit/mono PCM → [T, 80] float32（log-mel + CMN）。"""
    import numpy as np

    global _FB, _WIN
    if _FB is None:
        _FB = _mel_banks()
        _WIN = np.hamming(400).astype(np.float32)
    x = np.frombuffer(pcm[: len(pcm) - (len(pcm) % 2)], dtype="<i2").astype(np.float32)
    x = x / 32768.0
    if len(x) < 400:
        x = np.pad(x, (0, 400 - len(x)))
    x = np.append(x[0], x[1:] - 0.97 * x[:-1]).astype(np.float32)
    n = 1 + (len(x) - 400) // 160
    idx = np.arange(400)[None, :] + 160 * np.arange(n)[:, None]
    frames = x[idx] * _WIN
    spec = np.abs(np.fft.rfft(frames, 512)) ** 2
    logmel = np.log(np.maximum(spec @ _FB.T, 1e-10))
    return (logmel - logmel.mean(axis=0)).astype(np.float32)


def _get_session():
    global _session, _session_path
    path = str(model_path())
    if _session is None or _session_path != path:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        _session = ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])
        _session_path = path
    return _session


def duration_ms(pcm: bytes) -> int:
    return int(len(pcm) // 2 * 1000 / SAMPLE_RATE)


def embed_pcm(pcm: bytes) -> list[float]:
    """PCM → 归一化 192 维 embedding（list，可直接 JSON 序列化）。"""
    import numpy as np

    feats = fbank80(pcm)[None]
    sess = _get_session()
    out = sess.run(None, {"feature": feats})[0][0]
    arr = np.asarray(out, dtype=np.float32)
    norm = float(np.linalg.norm(arr)) or 1.0
    arr = arr / norm
    return [round(float(v), 6) for v in arr]


def cosine(a: list[float], b: list[float]) -> float:
    import numpy as np

    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    na, nb = float(np.linalg.norm(va)), float(np.linalg.norm(vb))
    if not na or not nb:
        return 0.0
    return float(va @ vb / (na * nb))


# ---------------------------------------------------------------- 档案

def _read_profile() -> dict | None:
    fp = _profile_file()
    if not fp.is_file():
        return None
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except Exception:
        logger.warning("voiceprint profile unreadable: %s", fp)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("embedding"), list):
        return None
    return data


def status() -> dict:
    prof = _read_profile()
    return {
        "available": available(),
        "enrolled": prof is not None,
        "threshold": threshold(),
        "updated_at": (prof or {}).get("updated_at"),
        "duration_ms": (prof or {}).get("duration_ms"),
        "model": model_path().name,
        "min_enroll_seconds": MIN_ENROLL_SECONDS,
        "max_enroll_seconds": MAX_ENROLL_SECONDS,
        "min_verify_seconds": MIN_VERIFY_SECONDS,
    }


def enroll(pcm: bytes) -> dict:
    """用 3~30 秒语音注册主人声纹。错误以 ValueError 抛出（中文消息）。"""
    if not available():
        raise ValueError("声纹模型不可用：未找到模型文件或 onnxruntime")
    dur = duration_ms(pcm)
    if dur < MIN_ENROLL_SECONDS * 1000:
        raise ValueError(f"录音太短（{dur / 1000:.1f}s），至少需要 {MIN_ENROLL_SECONDS} 秒")
    if dur > MAX_ENROLL_SECONDS * 1000:
        pcm = pcm[: MAX_ENROLL_SECONDS * SAMPLE_RATE * 2]
        dur = MAX_ENROLL_SECONDS * 1000
    emb = embed_pcm(pcm)
    from datetime import datetime

    prof = {
        "embedding": emb,
        "dim": len(emb),
        "duration_ms": dur,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "model": model_path().name,
    }
    d = store_dir()
    d.mkdir(parents=True, exist_ok=True)
    fp = _profile_file()
    tmp = fp.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(prof, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, fp)
    with contextlib.suppress(OSError):
        os.chmod(fp, 0o600)
    return {"ok": True, **status()}


def verify(pcm: bytes) -> dict:
    """比对 PCM 与已注册声纹。返回 {match, score, threshold, ...}。"""
    thr = threshold()
    prof = _read_profile()
    if prof is None:
        return {"match": None, "enrolled": False, "score": None, "threshold": thr,
                "reason": "not_enrolled"}
    if not available():
        raise ValueError("声纹模型不可用：未找到模型文件或 onnxruntime")
    dur = duration_ms(pcm)
    if dur < MIN_VERIFY_SECONDS * 1000:
        return {"match": False, "enrolled": True, "score": None, "threshold": thr,
                "duration_ms": dur, "reason": "too_short"}
    score = cosine(embed_pcm(pcm), prof["embedding"])
    return {
        "match": bool(score >= thr),
        "enrolled": True,
        "score": round(score, 4),
        "threshold": thr,
        "duration_ms": dur,
    }


def clear() -> bool:
    fp = _profile_file()
    if fp.is_file():
        try:
            fp.unlink()
        except OSError:  # pragma: no cover
            return False
        return True
    return False
