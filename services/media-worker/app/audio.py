from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Optional

from pydantic import BaseModel


class AudioNormalizationResult(BaseModel):
    ok: bool
    input_path: str
    output_path: Optional[str] = None
    ffmpeg_available: bool
    target_lufs: float = -14.0
    sample_rate_hz: int = 48000
    command: list[str]
    error: Optional[str] = None


def build_loudnorm_command(
    input_path: Path,
    output_path: Path,
    *,
    target_lufs: float = -14.0,
    sample_rate_hz: int = 48000,
) -> list[str]:
    """Build deterministic FFmpeg command normalizing owner human voiceover to -14 LUFS."""
    return [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-af",
        f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11",
        "-ar",
        str(sample_rate_hz),
        "-ac",
        "1",
        str(output_path),
    ]


def normalize_human_voiceover(
    input_path: Path,
    output_path: Path,
    *,
    target_lufs: float = -14.0,
    sample_rate_hz: int = 48000,
    execute: bool = True,
) -> AudioNormalizationResult:
    cmd = build_loudnorm_command(
        input_path, output_path, target_lufs=target_lufs, sample_rate_hz=sample_rate_hz
    )
    ffmpeg_bin = shutil.which("ffmpeg")
    if not execute or not ffmpeg_bin:
        return AudioNormalizationResult(
            ok=False,
            input_path=str(input_path),
            ffmpeg_available=bool(ffmpeg_bin),
            target_lufs=target_lufs,
            sample_rate_hz=sample_rate_hz,
            command=cmd,
            error=None if not execute else "ffmpeg_not_installed_in_environment",
        )
    if not input_path.is_file():
        return AudioNormalizationResult(
            ok=False,
            input_path=str(input_path),
            ffmpeg_available=True,
            command=cmd,
            error="input_audio_not_found",
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=180)
    if proc.returncode != 0:
        return AudioNormalizationResult(
            ok=False,
            input_path=str(input_path),
            ffmpeg_available=True,
            command=cmd,
            error=proc.stderr[-500:] or f"ffmpeg_exit_{proc.returncode}",
        )
    return AudioNormalizationResult(
        ok=True,
        input_path=str(input_path),
        output_path=str(output_path),
        ffmpeg_available=True,
        target_lufs=target_lufs,
        sample_rate_hz=sample_rate_hz,
        command=cmd,
    )
