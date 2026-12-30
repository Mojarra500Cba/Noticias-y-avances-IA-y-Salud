from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx
import yaml

from app.config import settings
from app.ingestion.connectors import (
    fetch_aemps_cima_updates,
    fetch_arxiv_papers,
    fetch_biorxiv_medrxiv_recent,
    fetch_clinicaltrials_recent,
    fetch_europe_pmc_recent,
    fetch_hacker_news_top,
    fetch_openfda_enforcement,
    fetch_pubmed_recent,
    fetch_rss_source,
    fetch_sitemap_watch,
)
from app.ingestion.models import (
    IngestPreviewRequest,
    IngestPreviewResponse,
    NewsCandidate,
    SourceIngestionResult,
)
from app.schemas import Domain, PublicationStatus, RiskLevel

GROUP_DOMAINS: dict[str, set[str]] = {
    "ai": {"ai_tech", "ai_medicine"},
    "medical": {"medicine_health", "ai_medicine", "biomedical_research"},
    "trends": {"trend_signal_only"},
}


def load_sources_catalog(path: Optional[Path] = None) -> list[dict[str, Any]]:
    yaml_path = path or Path(settings.sources_yaml_path)
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    return list(data.get("sources", []))


def _matches_group(src: dict[str, Any], group: Optional[str]) -> bool:
    if not group or group == "all":
        return True
    if group == "trends":
        return src.get("tier") == "trend_signal_only"
    allowed = GROUP_DOMAINS.get(group)
    if not allowed:
        return False
    return src.get("domain") in allowed and src.get("tier") != "trend_signal_only"


async def _dispatch_source(
    client: httpx.AsyncClient,
    src: dict[str, Any],
    max_items: int,
) -> SourceIngestionResult:
    source_id = str(src["id"])
    domain = Domain(src["domain"])
    method = str(src.get("method", ""))
    can_be_primary = bool(src.get("can_be_primary_source", True))
    force_risk = RiskLevel(src["force_risk_level"]) if src.get("force_risk_level") else None
    pub_status = (
        PublicationStatus(src["default_publication_status"])
        if src.get("default_publication_status")
        else PublicationStatus.CORPORATE_WHITEPAPER
    )

    if method == "rss":
        feeds = src.get("feeds") or ([src["url"]] if src.get("url") else [])
        if not feeds:
            return SourceIngestionResult(
                source_id=source_id,
                ok=False,
                error="no_direct_rss_url_configured",
                fetched_at=datetime.now(timezone.utc),
            )
        combined: list[NewsCandidate] = []
        errors: list[str] = []
        for feed_url in feeds:
            res = await fetch_rss_source(
                client,
                source_id=source_id,
                url=feed_url,
                domain=domain,
                max_items=max_items,
                publication_status=pub_status,
                force_risk_level=force_risk,
                can_be_primary_source=can_be_primary,
            )
            combined.extend(res.candidates)
            if not res.ok and res.error:
                errors.append(res.error)
        return SourceIngestionResult(
            source_id=source_id,
            ok=bool(combined) or not errors,
            candidate_count=len(combined),
            candidates=combined[:max_items],
            error="; ".join(errors) if errors else None,
            fetched_at=datetime.now(timezone.utc),
        )

    if source_id == "anthropic_watch":
        gh_res = await fetch_rss_source(
            client,
            source_id=source_id,
            url=src["github_releases_atom"],
            domain=domain,
            max_items=max_items,
        )
        sm_res = await fetch_sitemap_watch(
            client,
            source_id=source_id,
            sitemap_url=src["sitemap_url"],
            domain=domain,
            max_items=max_items,
        )
        merged = (gh_res.candidates + sm_res.candidates)[:max_items]
        errs = [e for e in (gh_res.error, sm_res.error) if e]
        return SourceIngestionResult(
            source_id=source_id,
            ok=gh_res.ok or sm_res.ok,
            candidate_count=len(merged),
            candidates=merged,
            error="; ".join(errs) if errs else None,
            fetched_at=datetime.now(timezone.utc),
        )

    if source_id == "meta_ai_watch":
        return await fetch_rss_source(
            client,
            source_id=source_id,
            url=src["github_releases_atom"],
            domain=domain,
            max_items=max_items,
        )

    if source_id == "arxiv_ai_bio":
        return await fetch_arxiv_papers(
            client,
            source_id=source_id,
            base_url=src["url"],
            categories=list(src.get("categories", ["cs.AI"])),
            max_items=max_items,
        )

    if source_id == "pubmed_ncbi":
        return await fetch_pubmed_recent(
            client,
            source_id=source_id,
            base_url=src["base_url"],
            max_items=max_items,
            api_key=settings.ncbi_api_key,
            tool_name=settings.ncbi_tool_name,
            contact_email=settings.ncbi_contact_email,
        )

    if source_id == "europe_pmc":
        return await fetch_europe_pmc_recent(
            client,
            source_id=source_id,
            base_url=src["base_url"],
            max_items=max_items,
        )

    if source_id == "clinicaltrials_v2":
        return await fetch_clinicaltrials_recent(
            client,
            source_id=source_id,
            base_url=src["base_url"],
            max_items=max_items,
        )

    if source_id == "medrxiv_biorxiv":
        return await fetch_biorxiv_medrxiv_recent(
            client,
            source_id=source_id,
            base_url=src["base_url"],
            window_days=int(src.get("max_window_days", 7)),
            max_items=max_items,
        )

    if source_id == "openfda":
        return await fetch_openfda_enforcement(
            client,
            source_id=source_id,
            base_url=src["base_url"],
            max_items=max_items,
            api_key=settings.openfda_api_key,
        )

    if source_id == "aemps_cima_rss":
        cima_res = await fetch_aemps_cima_updates(
            client,
            source_id=source_id,
            base_url=src["base_url"],
            max_items=max_items,
        )
        all_candidates = list(cima_res.candidates)
        errs = [cima_res.error] if cima_res.error else []
        for rss_url in src.get("rss_urls", []):
            rss_res = await fetch_rss_source(
                client,
                source_id=source_id,
                url=rss_url,
                domain=domain,
                max_items=max_items,
                publication_status=PublicationStatus.REGULATORY_ALERT,
                force_risk_level=RiskLevel.HIGH,
            )
            all_candidates.extend(rss_res.candidates)
            if rss_res.error:
                errs.append(rss_res.error)
        return SourceIngestionResult(
            source_id=source_id,
            ok=bool(all_candidates) or not errs,
            candidate_count=len(all_candidates),
            candidates=all_candidates[:max_items],
            error="; ".join(errs) if errs else None,
            fetched_at=datetime.now(timezone.utc),
        )

    if source_id == "hacker_news":
        return await fetch_hacker_news_top(
            client,
            source_id=source_id,
            base_url=src["base_url"],
            max_items=max_items,
        )

    return SourceIngestionResult(
        source_id=source_id,
        ok=False,
        error=f"unsupported_connector:{source_id}",
        fetched_at=datetime.now(timezone.utc),
    )


async def run_ingest_preview(
    req: IngestPreviewRequest,
    *,
    client: Optional[httpx.AsyncClient] = None,
    sources_path: Optional[Path] = None,
) -> IngestPreviewResponse:
    catalog = load_sources_catalog(sources_path)
    selected = [
        src
        for src in catalog
        if src.get("enabled", True)
        and src.get("role") != "verifier_only"
        and (
            (req.source_ids and src["id"] in req.source_ids)
            or (not req.source_ids and _matches_group(src, req.group))
        )
    ]

    async def _execute(http_client: httpx.AsyncClient) -> list[SourceIngestionResult]:
        results: list[SourceIngestionResult] = []
        for src in selected:
            results.append(await _dispatch_source(http_client, src, req.max_items_per_source))
        return results

    if client is not None:
        source_results = await _execute(client)
    else:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0)) as managed_client:
            source_results = await _execute(managed_client)

    deduped: dict[str, NewsCandidate] = {}
    total_candidates = 0
    for res in source_results:
        total_candidates += len(res.candidates)
        for cand in res.candidates:
            deduped.setdefault(cand.dedup_hash, cand)

    sources_ok = sum(1 for r in source_results if r.ok)
    return IngestPreviewResponse(
        sources_attempted=len(source_results),
        sources_ok=sources_ok,
        sources_failed=len(source_results) - sources_ok,
        total_candidates=total_candidates,
        deduplicated_candidates=len(deduped),
        candidates=list(deduped.values()),
        source_results=source_results,
    )
