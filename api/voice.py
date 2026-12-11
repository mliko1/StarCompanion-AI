# -*- coding: utf-8 -*-
"""个性化语音接口：音色设置 + 家长录音管理。

录音以 16-bit PCM WAV 存 data/voice/<key>.wav，训练播报时优先播放。
"""

import os

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from services import tts

router = APIRouter(prefix="/api/voice", tags=["voice"])


class VoiceSettings(BaseModel):
    voice: str | None = None
    rate: int | None = None
    volume: int | None = None


class VoicePreview(BaseModel):
    text: str
    voice: str | None = None
    rate: int | None = None
    volume: int | None = None


@router.get("/settings")
def get_settings():
    return tts.settings()


@router.post("/settings")
def post_settings(data: VoiceSettings):
    return tts.save_settings(data.model_dump(exclude_none=True))


@router.get("/voices")
def voices():
    return {"voices": tts.available_voices(), "default": tts.settings()["voice"]}


@router.post("/preview")
def preview(data: VoicePreview):
    """试听当前选择的音色；即使训练语音开关关闭也能听到。"""
    try:
        return tts.preview(data.text, data.voice, data.rate, data.volume)
    except Exception as e:
        return {"ok": False, "msg": f"试听失败：{e}"}


@router.get("/recordings")
def recordings():
    out = {}
    for key in tts.RESULT_KEYS:
        path = tts.recording_path(key)
        if path and os.path.isfile(path):
            out[key] = f"/api/voice/audio/{key}"
    return {"recordings": out}


@router.post("/recordings/{key}")
async def upload_recording(key: str, request: Request):
    """直接接收 WAV 二进制体（不需要 python-multipart 依赖）。"""
    path = tts.recording_path(key)
    if not path:
        raise HTTPException(status_code=400, detail="不支持的提示类型")
    content = await request.body()
    if not content or len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="录音为空或超过 5MB")
    if content[:4] != b"RIFF" or content[8:12] != b"WAVE":
        raise HTTPException(status_code=400, detail="仅支持 WAV 格式录音，请重新录制")
    os.makedirs(tts.VOICE_DIR, exist_ok=True)
    with open(path, "wb") as f:
        f.write(content)
    return {"ok": True, "url": f"/api/voice/audio/{key}"}


@router.get("/audio/{key}")
def audio(key: str):
    path = tts.recording_path(key)
    if not path or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="尚未录制该提示语音")
    return FileResponse(path, media_type="audio/wav")


@router.delete("/recordings/{key}")
def delete_recording(key: str):
    path = tts.recording_path(key)
    if not path:
        raise HTTPException(status_code=400, detail="不支持的提示类型")
    if os.path.isfile(path):
        os.remove(path)
        return {"ok": True}
    return {"ok": False, "msg": "该提示还没有录音"}
