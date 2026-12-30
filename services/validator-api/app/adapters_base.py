from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from app.kill_switch import KillSwitchGuard

PlatformName = Literal["youtube", "instagram", "tiktok", "facebook", "x", "linkedin"]


@dataclass(frozen=True)
class MediaAssetRef:
    asset_id: str
    platform: PlatformName
    format: str
    r2_object_key: str | None
    duration_seconds: float | None
    ai_disclosure_applied: bool


@dataclass(frozen=True)
class ApprovedPublishJob:
    pub_id: str
    story_id: str
    idempotency_key: str
    platform: PlatformName
    caption_text: str
    contains_external_link: bool
    asset: MediaAssetRef | None = None


@dataclass(frozen=True)
class PublishReceipt:
    platform: PlatformName
    external_post_id: str
    external_url: str
    http_status: int


class PlatformAdapter(Protocol):
    """Independent per-network publishing and analytics adapter contract."""

    platform: PlatformName

    def validate_asset(self, job: ApprovedPublishJob) -> list[str]:
        """Return validation error codes (empty list means valid)."""
        ...

    def publish(self, job: ApprovedPublishJob, guard: KillSwitchGuard) -> PublishReceipt:
        """Must check guard.check().active == False atomically before HTTP POST."""
        ...

    def verify_published(self, external_post_id: str) -> bool:
        ...


def should_include_link_in_x_main_post(is_cost_sensitive_mode: bool = True) -> bool:
    """X API v2 charges $0.20 per post with link vs $0.015 without link (Dec 2026).

    In cost-sensitive mode, keep primary thread posts link-free and aggregate primary
    source URLs in a single closing reference post or owned index page.
    """
    return not is_cost_sensitive_mode
