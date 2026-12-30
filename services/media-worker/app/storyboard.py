from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.carousel import SlideInput, render_carousel_slide_svg
from app.subtitles import build_proportional_cues, render_srt, render_vtt


class StoryboardScene(BaseModel):
    scene_id: int
    start_seconds: float
    end_seconds: float
    text: str
    visual_source: Literal["original_remotion_svg", "owner_supplied_media", "ai_generated_image"]
    cintillo: Optional[str] = None


class StoryboardRequest(BaseModel):
    story_id: str
    platform: Literal["youtube", "instagram", "tiktok", "facebook", "x", "linkedin"]
    format: Literal["short_9_16", "long_16_9", "reel_9_16", "video_9_16", "carousel_4_5"]
    title: str
    script_text: str
    duration_seconds: float = Field(..., gt=0)
    cintillos: list[str] = Field(default_factory=list)
    slides: list[SlideInput] = Field(default_factory=list)
    uses_ai_visuals: bool = False
    human_voiceover_sha256: Optional[str] = None


class StoryboardPackage(BaseModel):
    story_id: str
    platform: str
    format: str
    resolution: str
    fps: int = 30
    duration_seconds: float
    r2_key_prefix: str
    srt_content: str
    vtt_content: str
    carousel_svgs: list[str] = Field(default_factory=list)
    scenes: list[StoryboardScene]
    ffmpeg_render_command: list[str]
    license_record: dict[str, object]
    eu_ai_act_art50: dict[str, object]
    package_sha256: str


def build_r2_prefix(story_id: str, platform: str, fmt: str) -> str:
    now = datetime.now(timezone.utc)
    return f"newsroom/{now:%Y}/{now:%m}/{story_id}/{platform}/{fmt}"


def _resolution_for_format(fmt: str) -> str:
    if fmt == "long_16_9":
        return "1920x1080"
    if fmt == "carousel_4_5":
        return "1080x1350"
    return "1080x1920"


def build_ffmpeg_render_command(
    *,
    resolution: str,
    duration_seconds: float,
    audio_path: str,
    srt_path: str,
    output_mp4_path: str,
) -> list[str]:
    """Build FFmpeg command combining backdrop, safe-zone captions, and owner voice."""
    subtitle_style = "FontName=DejaVu Sans,FontSize=20,MarginV=140,PrimaryColour=&H00F1F5F9"
    return [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=#0b1f22:s={resolution}:r=30:d={duration_seconds:.2f}",
        "-i",
        audio_path,
        "-vf",
        f"subtitles={srt_path}:force_style='{subtitle_style}'",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "22",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        output_mp4_path,
    ]


def build_storyboard_package(req: StoryboardRequest) -> StoryboardPackage:
    resolution = _resolution_for_format(req.format)
    cues = build_proportional_cues(req.script_text, req.duration_seconds)
    srt_content = render_srt(cues)
    vtt_content = render_vtt(cues)

    lead_cintillo = req.cintillos[0] if req.cintillos else None
    scenes = [
        StoryboardScene(
            scene_id=cue.index,
            start_seconds=cue.start_seconds,
            end_seconds=cue.end_seconds,
            text=cue.text,
            visual_source="ai_generated_image" if req.uses_ai_visuals else "original_remotion_svg",
            cintillo=lead_cintillo,
        )
        for cue in cues
    ]

    carousel_svgs = [
        render_carousel_slide_svg(slide, total_slides=len(req.slides)) for slide in req.slides
    ]
    prefix = build_r2_prefix(req.story_id, req.platform, req.format)
    digest_basis = f"{req.story_id}|{req.platform}|{req.format}|{srt_content}|{len(carousel_svgs)}"
    package_sha256 = hashlib.sha256(digest_basis.encode("utf-8")).hexdigest()

    out_dir = Path("/data/media-output") / req.story_id
    ffmpeg_cmd = build_ffmpeg_render_command(
        resolution=resolution,
        duration_seconds=req.duration_seconds,
        audio_path=str(out_dir / "voice_normalized.wav"),
        srt_path=str(out_dir / "captions.srt"),
        output_mp4_path=str(out_dir / f"{req.platform}_{req.format}.mp4"),
    )

    return StoryboardPackage(
        story_id=req.story_id,
        platform=req.platform,
        format=req.format,
        resolution=resolution,
        duration_seconds=req.duration_seconds,
        r2_key_prefix=prefix,
        srt_content=srt_content,
        vtt_content=vtt_content,
        carousel_svgs=carousel_svgs,
        scenes=scenes,
        ffmpeg_render_command=ffmpeg_cmd,
        license_record={
            "audio_license": "human_owner_original_recording",
            "audio_sha256": req.human_voiceover_sha256,
            "visual_license": (
                "ai_generated_disclosed" if req.uses_ai_visuals else "original_programmatic_svg"
            ),
            "third_party_copyrighted_clips": False,
        },
        eu_ai_act_art50={
            "synthetic_voice": False,
            "synthetic_visuals": req.uses_ai_visuals,
            "disclosure_required": req.uses_ai_visuals,
            "disclosure_label": (
                "Gráficos ilustrativos generados con IA; voz humana propia."
                if req.uses_ai_visuals
                else "Sin medios sintéticos realistas; voz humana propia."
            ),
        },
        package_sha256=package_sha256,
    )
