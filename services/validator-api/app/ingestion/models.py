from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.schemas import Domain, PublicationStatus, RiskLevel, SourceIdentifiers


class NewsCandidate(BaseModel):
    source_id: str
    domain: Domain
    title: str = Field(..., min_length=2)
    canonical_url: str
    dedup_hash: str
    event_date: Optional[date] = None
    publication_date: Optional[date] = None
    summary: str = ""
    identifiers: SourceIdentifiers = Field(default_factory=SourceIdentifiers)
    publication_status: PublicationStatus = PublicationStatus.CORPORATE_WHITEPAPER
    force_risk_level: Optional[RiskLevel] = None
    can_be_primary_source: bool = True
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class FeedConditionalState(BaseModel):
    etag: Optional[str] = None
    last_modified: Optional[str] = None


class SourceIngestionResult(BaseModel):
    source_id: str
    ok: bool
    not_modified: bool = False
    candidate_count: int = 0
    candidates: list[NewsCandidate] = Field(default_factory=list)
    etag: Optional[str] = None
    last_modified: Optional[str] = None
    error: Optional[str] = None
    fetched_at: datetime


class IngestPreviewRequest(BaseModel):
    group: Optional[str] = Field(
        default=None,
        description="ai | medical | trends | all",
    )
    source_ids: list[str] = Field(default_factory=list)
    max_items_per_source: int = Field(default=10, ge=1, le=50)


class IngestPreviewResponse(BaseModel):
    sources_attempted: int
    sources_ok: int
    sources_failed: int
    total_candidates: int
    deduplicated_candidates: int
    candidates: list[NewsCandidate]
    source_results: list[SourceIngestionResult]
