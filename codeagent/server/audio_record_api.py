"""用户说话录音本地保存接口（开关在前端，服务端只落盘）。"""

from __future__ import annotations

import asyncio
import logging

from starlette.responses import JSONResponse

from codeagent.core import voice_recording as rec
from codeagent.server.audio_api import _read_pcm_body

logger = logging.getLogger(__name__)


async def api_audio_record_status(request):
    return JSONResponse(rec.status())


async def api_audio_record(request):
    pcm, err = await _read_pcm_body(request)
    if err is not None:
        return err
    try:
        res = await asyncio.to_thread(rec.save, pcm)
    except Exception as e:  # pragma: no cover - 防御性兜底
        logger.exception("save voice recording failed")
        return JSONResponse({"detail": f"录音保存失败：{e}"}, status_code=500)
    return JSONResponse(res)


async def api_audio_record_text(request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"detail": "invalid json"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"detail": "invalid json"}, status_code=400)
    rid = body.get("id")
    text = body.get("text")
    if not isinstance(text, str):
        return JSONResponse({"detail": "text required"}, status_code=400)
    try:
        await asyncio.to_thread(rec.set_text, rid, text)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    except OSError as e:  # pragma: no cover
        logger.warning("save recording text failed: %s", e)
        return JSONResponse({"detail": f"文本保存失败：{e}"}, status_code=500)
    return JSONResponse({"ok": True})
