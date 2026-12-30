from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel

from app.audio import AudioNormalizationResult, normalize_human_voiceover
from app.storyboard import StoryboardPackage, StoryboardRequest, build_storyboard_package

app = FastAPI(title="AI & Medical Newsroom Media Worker", version="0.1.0")


class AudioNormalizeRequest(BaseModel):
    input_path: str
    output_path: str
    target_lufs: float = -14.0
    sample_rate_hz: int = 48000
    execute: bool = False


@app.get("/healthz")
def healthz() -> dict[str, object]:
    return {
        "status": "ok",
        "service": "media-worker",
        "voice_mode": "human_owner_recording",
        "ffmpeg_available": bool(shutil.which("ffmpeg")),
        "ffprobe_available": bool(shutil.which("ffprobe")),
    }


@app.post("/v1/storyboard/build", response_model=StoryboardPackage)
def storyboard_build(req: StoryboardRequest) -> StoryboardPackage:
    return build_storyboard_package(req)


@app.post("/v1/audio/normalize", response_model=AudioNormalizationResult)
def audio_normalize(req: AudioNormalizeRequest) -> AudioNormalizationResult:
    return normalize_human_voiceover(
        Path(req.input_path),
        Path(req.output_path),
        target_lufs=req.target_lufs,
        sample_rate_hz=req.sample_rate_hz,
        execute=req.execute,
    )
