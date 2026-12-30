from __future__ import annotations

import re
from dataclasses import dataclass

WORD_RE = re.compile(r"\S+")


@dataclass(frozen=True)
class SubtitleCue:
    index: int
    start_seconds: float
    end_seconds: float
    text: str


def _fmt_srt_time(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000)))
    hrs, rem = divmod(ms, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def _fmt_vtt_time(seconds: float) -> str:
    return _fmt_srt_time(seconds).replace(",", ".")


def build_proportional_cues(
    script_text: str,
    total_duration_seconds: float,
    *,
    max_words_per_cue: int = 8,
) -> list[SubtitleCue]:
    """Split script into readable mobile-safe subtitle cues proportional to word count.

    When `faster-whisper` is installed in the production media worker, word-level timestamps
    from the owner's actual voice recording can replace proportional timing seamlessly.
    """
    words = WORD_RE.findall((script_text or "").strip())
    if not words or total_duration_seconds <= 0:
        return []

    chunks: list[str] = []
    for i in range(0, len(words), max_words_per_cue):
        chunks.append(" ".join(words[i : i + max_words_per_cue]))

    total_words = len(words)
    cues: list[SubtitleCue] = []
    cursor = 0.0
    for idx, chunk in enumerate(chunks, start=1):
        chunk_words = len(WORD_RE.findall(chunk))
        span = (chunk_words / total_words) * total_duration_seconds
        end = (
            total_duration_seconds
            if idx == len(chunks)
            else min(total_duration_seconds, cursor + span)
        )
        cues.append(
            SubtitleCue(
                index=idx, start_seconds=round(cursor, 3), end_seconds=round(end, 3), text=chunk
            )
        )
        cursor = end
    return cues


def render_srt(cues: list[SubtitleCue]) -> str:
    lines: list[str] = []
    for cue in cues:
        lines.append(str(cue.index))
        lines.append(f"{_fmt_srt_time(cue.start_seconds)} --> {_fmt_srt_time(cue.end_seconds)}")
        lines.append(cue.text)
        lines.append("")
    return "\n".join(lines).strip() + ("\n" if lines else "")


def render_vtt(cues: list[SubtitleCue]) -> str:
    lines = ["WEBVTT", ""]
    for cue in cues:
        lines.append(f"{_fmt_vtt_time(cue.start_seconds)} --> {_fmt_vtt_time(cue.end_seconds)}")
        lines.append(cue.text)
        lines.append("")
    return "\n".join(lines).strip() + "\n"
