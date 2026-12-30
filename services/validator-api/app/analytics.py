from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.publishers import PlatformName
from app.schemas import Domain

MetricWindow = Literal["T+1h", "T+24h", "T+72h", "T+7d", "T+30d", "manual_csv"]

# Official 2026 API metric availability per platform (FALSE => stored as NULL, never fabricated 0)
PLATFORM_METRIC_AVAILABILITY: dict[PlatformName, dict[str, bool]] = {
    "youtube": {
        "reach": True,
        "views": True,
        "retention_pct": True,
        "avg_watch_seconds": True,
        "shares": True,
        "saves": False,
        "comments": True,
        "followers_gained": True,
    },
    "instagram": {
        "reach": True,
        "views": True,
        "retention_pct": False,
        "avg_watch_seconds": True,
        "shares": True,
        "saves": True,
        "comments": True,
        "followers_gained": True,
    },
    "tiktok": {
        "reach": False,
        "views": True,
        "retention_pct": False,
        "avg_watch_seconds": True,
        "shares": True,
        "saves": False,
        "comments": True,
        "followers_gained": True,
    },
    "facebook": {
        "reach": True,
        "views": True,
        "retention_pct": True,
        "avg_watch_seconds": True,
        "shares": True,
        "saves": False,
        "comments": True,
        "followers_gained": True,
    },
    "x": {
        "reach": False,
        "views": True,
        "retention_pct": False,
        "avg_watch_seconds": False,
        "shares": True,
        "saves": True,
        "comments": True,
        "followers_gained": True,
    },
    "linkedin": {
        "reach": True,
        "views": True,
        "retention_pct": False,
        "avg_watch_seconds": False,
        "shares": True,
        "saves": False,
        "comments": True,
        "followers_gained": True,
    },
}


class MetricSnapshotInput(BaseModel):
    pub_id: UUID
    story_id: UUID
    platform: PlatformName
    domain: Domain
    format: str
    snapshot_window: MetricWindow
    reach: Optional[int] = Field(default=None, ge=0)
    views: Optional[int] = Field(default=None, ge=0)
    retention_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    avg_watch_seconds: Optional[float] = Field(default=None, ge=0.0)
    shares: Optional[int] = Field(default=None, ge=0)
    saves: Optional[int] = Field(default=None, ge=0)
    comments: Optional[int] = Field(default=None, ge=0)
    followers_gained: Optional[int] = None


class NormalizedMetricSnapshot(MetricSnapshotInput):
    availability: dict[str, bool]
    captured_at: datetime


class GroupPerformanceSummary(BaseModel):
    key: str
    sample_count: int
    avg_views: Optional[float] = None
    avg_retention_pct: Optional[float] = None
    avg_shares: Optional[float] = None
    total_followers_gained: int = 0


class EditorialInsightsResponse(BaseModel):
    total_snapshots: int
    by_domain: list[GroupPerformanceSummary]
    by_format: list[GroupPerformanceSummary]
    by_platform: list[GroupPerformanceSummary]
    recommendations: list[str]
    guardrails_enforced: bool = True
    policy_mutations_allowed: bool = False
    guardrail_note: str = (
        "Performance Analyst solo puede sugerir mejoras de formato, duración y horario; "
        "tiene prohibido alterar umbrales de rigor científico o políticas de aprobación."
    )


def _mean_non_null(values: list[Optional[float | int]]) -> Optional[float]:
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return None
    return round(sum(clean) / len(clean), 2)


class AnalyticsEngine:
    """Stores per-publication metrics preserving NULL vs 0 and produces guardrailed insights."""

    def __init__(self, backing_store: Optional[object] = None) -> None:
        self._store: Any = backing_store
        self._snapshots: dict[tuple[UUID, str], NormalizedMetricSnapshot] = {}

    def record_snapshot(self, inp: MetricSnapshotInput) -> NormalizedMetricSnapshot:
        if self._store is not None and hasattr(self._store, "save_metric_snapshot"):
            return self._store.save_metric_snapshot(inp)
        avail = dict(PLATFORM_METRIC_AVAILABILITY[inp.platform])
        data = inp.model_dump()
        # Unless imported via manual_csv, unavailable official API metrics MUST stay NULL (None)
        if inp.snapshot_window != "manual_csv":
            for metric_name, is_avail in avail.items():
                if not is_avail:
                    data[metric_name] = None
        record = NormalizedMetricSnapshot(
            **data,
            availability=avail,
            captured_at=datetime.now(timezone.utc),
        )
        self._snapshots[(inp.pub_id, inp.snapshot_window)] = record
        return record

    def _summarize_group(
        self, groups: dict[str, list[NormalizedMetricSnapshot]]
    ) -> list[GroupPerformanceSummary]:
        out: list[GroupPerformanceSummary] = []
        for key, rows in groups.items():
            out.append(
                GroupPerformanceSummary(
                    key=key,
                    sample_count=len(rows),
                    avg_views=_mean_non_null([r.views for r in rows]),
                    avg_retention_pct=_mean_non_null([r.retention_pct for r in rows]),
                    avg_shares=_mean_non_null([r.shares for r in rows]),
                    total_followers_gained=sum(r.followers_gained or 0 for r in rows),
                )
            )
        out.sort(key=lambda s: s.avg_views or -1.0, reverse=True)
        return out

    def build_insights(self) -> EditorialInsightsResponse:
        if self._store is not None and hasattr(self._store, "list_metric_snapshots"):
            rows = list(self._store.list_metric_snapshots())
        else:
            rows = list(self._snapshots.values())
        by_domain_map: dict[str, list[NormalizedMetricSnapshot]] = defaultdict(list)
        by_format_map: dict[str, list[NormalizedMetricSnapshot]] = defaultdict(list)
        by_platform_map: dict[str, list[NormalizedMetricSnapshot]] = defaultdict(list)

        for r in rows:
            by_domain_map[r.domain.value].append(r)
            by_format_map[r.format].append(r)
            by_platform_map[r.platform].append(r)

        by_domain = self._summarize_group(by_domain_map)
        by_format = self._summarize_group(by_format_map)
        by_platform = self._summarize_group(by_platform_map)

        recommendations: list[str] = []
        if by_format and by_format[0].avg_views is not None:
            top_fmt = by_format[0]
            recommendations.append(
                f"Priorizar el formato '{top_fmt.key}' (media de {top_fmt.avg_views} vistas) "
                "manteniendo intactos los cintillos de evidencia y límites científicos."
            )
        if by_domain and by_domain[0].avg_views is not None:
            top_dom = by_domain[0]
            recommendations.append(
                f"Mayor tracción actual en '{top_dom.key}' ({top_dom.avg_views} vistas medias); "
                "aumentar cobertura solo con fuentes primarias que superen el gate de rigor."
            )
        if not recommendations:
            recommendations.append(
                "Aún no hay suficientes snapshots de métricas para proponer ajustes de formato."
            )

        return EditorialInsightsResponse(
            total_snapshots=len(rows),
            by_domain=by_domain,
            by_format=by_format,
            by_platform=by_platform,
            recommendations=recommendations,
            guardrails_enforced=True,
            policy_mutations_allowed=False,
        )
