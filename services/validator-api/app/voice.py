from __future__ import annotations

import re

from pydantic import BaseModel, Field

WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


class VoiceEstimateRequest(BaseModel):
    script_text: str = Field(..., min_length=1)
    words_per_minute: int = Field(default=145, ge=90, le=220)
    pause_seconds: float = Field(default=2.0, ge=0.0, le=60.0)


class VoiceEstimateResponse(BaseModel):
    voice_mode: str = "human_owner_recording"
    tts_enabled: bool = False
    word_count: int
    estimated_duration_seconds: float
    recommended_formats: list[str]
    recording_guidelines: dict[str, object]


def estimate_teleprompter_script(req: VoiceEstimateRequest) -> VoiceEstimateResponse:
    """Estimate recording duration for the owner's own voiceover in Spanish."""
    words = WORD_RE.findall(req.script_text)
    word_count = len(words)
    duration = round((word_count / req.words_per_minute) * 60.0 + req.pause_seconds, 1)

    formats: list[str] = []
    if 15 <= duration <= 58:
        formats.append("youtube_short")
    if 15 <= duration <= 75:
        formats.extend(["instagram_reel", "tiktok"])
    if 30 <= duration <= 140:
        formats.append("x_video")
    if duration >= 180:
        formats.append("youtube_long")
    if not formats:
        formats.append("needs_script_length_adjustment")

    return VoiceEstimateResponse(
        word_count=word_count,
        estimated_duration_seconds=duration,
        recommended_formats=formats,
        recording_guidelines={
            "preferred_formats": ["wav", "m4a", "mp3"],
            "sample_rate_hz": 48000,
            "target_loudness_lufs": -14,
            "subtitles_tool": "faster-whisper",
            "eu_ai_act_synthetic_voice": False,
        },
    )
