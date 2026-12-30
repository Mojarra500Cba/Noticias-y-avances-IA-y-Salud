from __future__ import annotations

import html
import textwrap
from typing import Optional

from pydantic import BaseModel, Field


class SlideInput(BaseModel):
    slide_number: int = Field(..., ge=1)
    eyebrow: str
    headline: str
    body: str
    badge: Optional[str] = None


def _svg_text_lines(
    text: str,
    x: int,
    y: int,
    *,
    width_chars: int,
    line_height: int,
    fill: str,
    size: int,
    weight: int = 400,
) -> str:
    wrapped = textwrap.wrap(text or "", width=width_chars)[:8]
    tspans = "".join(
        f'<tspan x="{x}" dy="{0 if idx == 0 else line_height}">{html.escape(line)}</tspan>'
        for idx, line in enumerate(wrapped)
    )
    return (
        f'<text x="{x}" y="{y}" fill="{fill}" font-family="DejaVu Sans, sans-serif" '
        f'font-size="{size}" font-weight="{weight}">{tspans}</text>'
    )


def render_carousel_slide_svg(
    slide: SlideInput,
    *,
    total_slides: int,
    brand_name: str = "AI & Medical Newsroom",
    width: int = 1080,
    height: int = 1350,
) -> str:
    """Render an original, copyright-free 1080x1350 (4:5) SVG slide with evidence cintillo."""
    badge_svg = ""
    if slide.badge:
        is_warn = "PREPRINT" in slide.badge.upper() or "PRECLÍNICO" in slide.badge.upper()
        bg = "#7c2d12" if is_warn else "#064e3b"
        fg = "#ffedd5" if is_warn else "#d1fae5"
        badge_svg = (
            f'<rect x="72" y="130" width="{min(width - 144, max(360, len(slide.badge) * 16))}" '
            f'height="56" rx="28" fill="{bg}"/>'
            f'<text x="104" y="167" fill="{fg}" font-family="DejaVu Sans, sans-serif" '
            f'font-size="24" font-weight="700">{html.escape(slide.badge)}</text>'
        )

    headline_y = 290 if badge_svg else 230
    body_y = headline_y + 280
    headline_svg = _svg_text_lines(
        slide.headline,
        72,
        headline_y,
        width_chars=24,
        line_height=74,
        fill="#f1f5f9",
        size=56,
        weight=700,
    )
    body_svg = _svg_text_lines(
        slide.body,
        72,
        body_y,
        width_chars=38,
        line_height=52,
        fill="#cbd5e1",
        size=34,
        weight=400,
    )
    eyebrow_esc = html.escape(slide.eyebrow.upper())
    brand_esc = html.escape(brand_name)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">\n'
        '  <defs>\n'
        '    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">\n'
        '      <stop offset="0%" stop-color="#0b1f22"/>\n'
        '      <stop offset="100%" stop-color="#113136"/>\n'
        '    </linearGradient>\n'
        '  </defs>\n'
        f'  <rect width="{width}" height="{height}" fill="url(#bg)"/>\n'
        f'  <rect x="36" y="36" width="{width - 72}" height="{height - 72}" '
        'rx="32" fill="none" stroke="#2c5f63" stroke-width="3"/>\n'
        '  <text x="72" y="96" fill="#5eead4" font-family="DejaVu Sans, sans-serif" '
        f'font-size="26" font-weight="700">{eyebrow_esc}</text>\n'
        f'  <text x="{width - 72}" y="96" text-anchor="end" fill="#9db2b6" '
        f'font-family="DejaVu Sans, sans-serif" font-size="26">'
        f"{slide.slide_number}/{total_slides}</text>\n"
        f"  {badge_svg}\n"
        f"  {headline_svg}\n"
        f"  {body_svg}\n"
        f'  <line x1="72" y1="{height - 130}" x2="{width - 72}" y2="{height - 130}" '
        'stroke="#2c5f63" stroke-width="2"/>\n'
        f'  <text x="72" y="{height - 78}" fill="#9db2b6" '
        f'font-family="DejaVu Sans, sans-serif" font-size="26">'
        f"{brand_esc} · Voz humana propia</text>\n"
        "</svg>\n"
    )
