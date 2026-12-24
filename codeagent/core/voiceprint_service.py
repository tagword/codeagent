"""声纹锁服务层：provider 选择 + 单主人档案 + 注册 / 校验 / 联合识别。

两个引擎：
- ``volc``     火山声纹（注册走管理 API，比对内嵌 bigmodel_async 流式识别，一次调用同时给文本+相似度）
- ``campplus`` 本地 CAM++ ONNX（离线，注册/校验都在本机）

provider 选择（env ``CODEAGENT_VOICEPRINT_PROVIDER`` = auto|volc|campplus，默认 auto）：
- 显式指定 → 该引擎（不可用则视为不可用）
- auto：已注册档案的引擎 > 火山（已配置 ASR 凭据）> 本地 CAM++（模型可用）
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from datetime import datetime
from typing import Any

from codeagent.core import voiceprint, voiceprint_volc, volc_asr

logger = logging.getLogger(__name__)

PROVIDERS = ("volc", "campplus")
DEFAULT_THRESHOLDS = {"volc": 0.35, "campplus": 0.42}
MIN_VERIFY_MS = int(voiceprint.MIN_VERIFY_SECONDS * 1000)
MAX_ENROLL_SECONDS = 30
# 全双工语音锁：声纹相似度在短音频（<4.5s）上波动大，短句低分不直接判"不是主人"
MIN_CONFIDENT_VERIFY_MS = 4500


# ---------------------------------------------------------------- 档案

def _profile_file():
    return voiceprint._profile_file()


def read_profile() -> dict | None:
    fp = _profile_file()
    if not fp.is_file():
        return None
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except Exception:
        logger.warning("voiceprint profile unreadable: %s", fp)
        return None
    if not isinstance(data, dict):
        return None
    if not data.get("provider"):
        # 旧档案（本地 CAM++）只有 embedding，没有 provider 字段
        if isinstance(data.get("embedding"), list):
            return {**data, "provider": "campplus"}
        return None
    if data["provider"] not in PROVIDERS:
        return None
    return data


def _write_profile(prof: dict) -> None:
    d = voiceprint.store_dir()
    d.mkdir(parents=True, exist_ok=True)
    fp = _profile_file()
    tmp = fp.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(prof, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, fp)
    with contextlib.suppress(OSError):
        os.chmod(fp, 0o600)


# ---------------------------------------------------------------- provider

def provider_available(p: str) -> bool:
    if p == "volc":
        return voiceprint_volc.configured()
    if p == "campplus":
        return voiceprint.available()
    return False


def _env_provider() -> str:
    raw = os.environ.get("CODEAGENT_VOICEPRINT_PROVIDER", "").strip().lower()
    return raw if raw in ("volc", "campplus", "auto") else "auto"


def resolve_provider(prof: dict | None = None) -> str | None:
    pref = _env_provider()
    if pref != "auto":
        return pref if provider_available(pref) else None
    prof = prof if prof is not None else read_profile()
    if prof and provider_available(prof.get("provider", "")):
        return prof["provider"]
    for p in ("volc", "campplus"):
        if provider_available(p):
            return p
    return None


def threshold(provider: str | None = None) -> float:
    raw = os.environ.get("CODEAGENT_VOICEPRINT_THRESHOLD", "").strip()
    if raw:
        try:
            return min(max(float(raw), 0.0), 1.0)
        except ValueError:
            pass
    if provider:
        return DEFAULT_THRESHOLDS.get(provider, voiceprint.DEFAULT_THRESHOLD)
    prof = read_profile()
    return DEFAULT_THRESHOLDS.get((prof or {}).get("provider", "campplus"), 0.42)


def status() -> dict:
    prof = read_profile()
    prof_prov = (prof or {}).get("provider")
    enrolled = bool(prof and provider_available(prof_prov))
    prov = prof_prov if enrolled else resolve_provider(prof)
    th = threshold(prof_prov) if enrolled else threshold(prov or "campplus")
    return {
        "available": provider_available(prov) if prov else False,
        "provider": prov,
        "providers": {p: provider_available(p) for p in PROVIDERS},
        "enrolled": enrolled,
        "threshold": th,
        "updated_at": (prof or {}).get("updated_at"),
        "duration_ms": (prof or {}).get("duration_ms"),
        "min_enroll_seconds": voiceprint_volc.MIN_ENROLL_SECONDS
        if prov == "volc"
        else voiceprint.MIN_ENROLL_SECONDS,
        "max_enroll_seconds": MAX_ENROLL_SECONDS,
        "min_verify_seconds": voiceprint.MIN_VERIFY_SECONDS,
    }


# ---------------------------------------------------------------- 注册 / 清除

def enroll(pcm: bytes, *, audio_url: str | None = None, speaker_name: str = "owner") -> dict:
    """注册主人声纹。volc 引擎需要公网可达的 audio_url。"""
    prov = resolve_provider()
    if prov is None:
        raise ValueError("声纹不可用：未配置火山凭据，且本地 CAM++ 模型不可用")
    dur = voiceprint.duration_ms(pcm)
    if prov == "volc":
        if not audio_url or not voiceprint_volc.sanity_url(audio_url):
            raise ValueError("火山声纹注册需要公网音频 URL")
        if dur < voiceprint_volc.MIN_ENROLL_SECONDS * 1000:
            raise ValueError(
                f"录音太短（{dur / 1000:.1f}s），至少需要 {voiceprint_volc.MIN_ENROLL_SECONDS} 秒"
            )
        if dur > MAX_ENROLL_SECONDS * 1000:
            raise ValueError(f"录音太长（{dur / 1000:.1f}s），最多 {MAX_ENROLL_SECONDS} 秒")
        prev = read_profile()
        old_sid = prev.get("speak_id") if prev and prev.get("provider") == "volc" else None
        group_id = (prev or {}).get("group_id")
        try:
            sid = voiceprint_volc.register_voiceprint(
                audio_url,
                speaker_name=speaker_name,
                speak_id=old_sid,
                group_id=group_id,
            )
        except voiceprint_volc.VolcVoiceprintError as e:
            raise ValueError(f"火山声纹注册失败：{e}") from e
        _write_profile(
            {
                "provider": "volc",
                "speak_id": sid,
                "group_id": group_id,
                "name": speaker_name,
                "duration_ms": dur,
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        return {"ok": True, **status()}
    # campplus：本地引擎自己写档案
    res = voiceprint.enroll(pcm)
    return {"ok": True, **status(), "dim": res.get("dim", voiceprint.EMBED_DIM)}


def clear() -> bool:
    prof = read_profile()
    if prof and prof.get("provider") == "volc" and prof.get("speak_id"):
        voiceprint_volc.delete_voiceprint(prof["speak_id"])
    fp = _profile_file()
    if fp.is_file():
        try:
            fp.unlink()
        except OSError:  # pragma: no cover
            return False
        return True
    return False


# ---------------------------------------------------------------- 校验 / 联合识别

def _volc_result(sim: float | None, thr: float, dur: int) -> dict:
    if sim is None:
        return {
            "match": False, "enrolled": True, "score": None, "threshold": thr,
            "duration_ms": dur, "reason": "no_voiceprint",
        }
    score = round(float(sim), 4)
    ok = score >= thr
    return {
        "match": bool(ok), "enrolled": True, "score": score, "threshold": thr,
        "duration_ms": dur, "reason": "" if ok else "mismatch",
    }


async def verify(
    pcm: bytes, *, sample_rate: int = 16000, language: str = "zh-CN",
    verify_pcm: bytes | None = None,
) -> dict:
    prof = read_profile()
    if prof is None:
        prov = resolve_provider(None)
        return {"match": None, "enrolled": False, "score": None,
                "threshold": threshold(prov), "reason": "not_enrolled"}
    prov = prof["provider"]
    thr = threshold(prov)
    if not provider_available(prov):
        raise ValueError(f"声纹引擎不可用：{prov}")
    vp = verify_pcm if (verify_pcm and len(verify_pcm) > len(pcm)) else pcm
    dur = voiceprint.duration_ms(vp)
    if dur < MIN_VERIFY_MS:
        return {"match": False, "enrolled": True, "score": None, "threshold": thr,
                "duration_ms": dur, "reason": "too_short"}
    if prov == "volc":
        r = await voiceprint_volc.recognize(
            vp, prof["speak_id"], sample_rate=sample_rate, language=language
        )
        return _volc_result(r.get("similarity"), thr, dur)
    return await asyncio.to_thread(voiceprint.verify, vp)


async def _transcribe(pcm: bytes, *, sample_rate: int, language: str) -> str:
    return await volc_asr.transcribe_long(pcm, sample_rate=sample_rate, language=language)


async def recognize_with_lock(
    pcm: bytes, *, sample_rate: int = 16000, language: str = "zh-CN",
    verify_pcm: bytes | None = None,
) -> dict:
    """一次调用同时得到「文本 + 声纹判定」（全双工语音锁用，省一次 ASR）。

    verify_pcm：可选的「更长声纹窗口」（前端滚动累积的最近若干句），只用于声纹比对，
    文本仍取 pcm 这一句。短句（3 秒左右）在火山声纹上得分波动很大（同一人 0.29~0.59），
    用 6~8 秒窗口能把本主稳定拉到 0.5 以上、其他人仍在 0.1 左右。
    """
    prof = read_profile()
    prov = (prof or {}).get("provider")
    if prof is None or not provider_available(prov):
        text = await _transcribe(pcm, sample_rate=sample_rate, language=language)
        return {
            "text": text, "match": None, "enrolled": False, "score": None,
            "threshold": threshold(resolve_provider(prof)), "reason": "not_enrolled",
        }
    thr = threshold(prov)
    vp = verify_pcm if (verify_pcm and len(verify_pcm) > len(pcm)) else pcm
    dur = voiceprint.duration_ms(vp)
    if dur < MIN_VERIFY_MS:
        return {
            "text": "", "match": False, "enrolled": True, "score": None,
            "threshold": thr, "duration_ms": dur, "reason": "too_short",
        }
    if prov == "volc":
        r = await voiceprint_volc.recognize(
            vp, prof["speak_id"], sample_rate=sample_rate, language=language
        )
        res = _volc_result(r.get("similarity"), thr, dur)
        if not res["match"] and dur < MIN_CONFIDENT_VERIFY_MS:
            res["reason"] = "collecting"
        if not res["match"]:
            text = ""
        elif vp is pcm:
            text = r.get("text") or ""
        else:
            text = await _transcribe(pcm, sample_rate=sample_rate, language=language)
        return {
            "text": text,
            "match": res["match"], "enrolled": True, "score": res["score"],
            "threshold": thr, "duration_ms": dur, "reason": res["reason"],
        }
    v = await asyncio.to_thread(voiceprint.verify, vp)
    if not v.get("match"):
        return {
            "text": "", "match": False, "enrolled": True, "score": v.get("score"),
            "threshold": v.get("threshold", thr), "duration_ms": dur,
            "reason": v.get("reason", "mismatch"),
        }
    text = await _transcribe(pcm, sample_rate=sample_rate, language=language)
    return {
        "text": text, "match": True, "enrolled": True, "score": v.get("score"),
        "threshold": v.get("threshold", thr), "duration_ms": dur, "reason": "",
    }


def debug_snapshot() -> dict[str, Any]:
    return {"status": status(), "profile_keys": sorted((read_profile() or {}).keys())}
