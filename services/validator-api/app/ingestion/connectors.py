from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from app.ingestion.feeds import (
    canonicalize_url,
    compute_dedup_hash,
    extract_arxiv_id,
    extract_doi,
    extract_pmid,
    parse_date_safe,
    parse_feed_xml,
    parse_sitemap_news_urls,
    strip_html,
)
from app.ingestion.models import FeedConditionalState, NewsCandidate, SourceIngestionResult
from app.schemas import Domain, PublicationStatus, RiskLevel, SourceIdentifiers

USER_AGENT = (
    "AI-Medical-Newsroom/0.1 (+https://github.com/Mojarra500Cba/Noticias-y-avances-IA-y-Salud)"
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cond_headers(state: Optional[FeedConditionalState]) -> dict[str, str]:
    headers = {"User-Agent": USER_AGENT}
    if state:
        if state.etag:
            headers["If-None-Match"] = state.etag
        if state.last_modified:
            headers["If-Modified-Since"] = state.last_modified
    return headers


def _candidate(
    *,
    source_id: str,
    domain: Domain,
    title: str,
    url: str,
    summary: str = "",
    pub_date: Optional[date] = None,
    event_date: Optional[date] = None,
    identifiers: Optional[SourceIdentifiers] = None,
    publication_status: PublicationStatus = PublicationStatus.CORPORATE_WHITEPAPER,
    force_risk_level: Optional[RiskLevel] = None,
    can_be_primary_source: bool = True,
    raw_metadata: Optional[dict[str, Any]] = None,
) -> NewsCandidate:
    canon = canonicalize_url(url)
    ids = identifiers or SourceIdentifiers(
        doi=extract_doi(f"{url} {summary}"),
        arxiv_id=extract_arxiv_id(url),
        pmid=extract_pmid(url),
    )
    return NewsCandidate(
        source_id=source_id,
        domain=domain,
        title=title.strip(),
        canonical_url=canon,
        dedup_hash=compute_dedup_hash(canon, title),
        publication_date=pub_date,
        event_date=event_date or pub_date,
        summary=summary,
        identifiers=ids,
        publication_status=publication_status,
        force_risk_level=force_risk_level,
        can_be_primary_source=can_be_primary_source,
        raw_metadata=raw_metadata or {},
    )


async def fetch_rss_source(
    client: httpx.AsyncClient,
    *,
    source_id: str,
    url: str,
    domain: Domain,
    max_items: int = 10,
    state: Optional[FeedConditionalState] = None,
    publication_status: PublicationStatus = PublicationStatus.CORPORATE_WHITEPAPER,
    force_risk_level: Optional[RiskLevel] = None,
    can_be_primary_source: bool = True,
) -> SourceIngestionResult:
    try:
        resp = await client.get(url, headers=_cond_headers(state), follow_redirects=True)
        if resp.status_code == 304:
            return SourceIngestionResult(
                source_id=source_id,
                ok=True,
                not_modified=True,
                etag=state.etag if state else None,
                last_modified=state.last_modified if state else None,
                fetched_at=_now(),
            )
        resp.raise_for_status()
        parsed = parse_feed_xml(resp.text, max_items=max_items)
        items = [
            _candidate(
                source_id=source_id,
                domain=domain,
                title=row["title"] or "",
                url=row["url"] or "",
                summary=row.get("summary") or "",
                pub_date=parse_date_safe(row.get("pub_date")),
                publication_status=publication_status,
                force_risk_level=force_risk_level,
                can_be_primary_source=can_be_primary_source,
            )
            for row in parsed
            if row.get("title") and row.get("url")
        ]
        return SourceIngestionResult(
            source_id=source_id,
            ok=True,
            candidate_count=len(items),
            candidates=items,
            etag=resp.headers.get("etag"),
            last_modified=resp.headers.get("last-modified"),
            fetched_at=_now(),
        )
    except Exception as exc:
        return SourceIngestionResult(
            source_id=source_id,
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            fetched_at=_now(),
        )


async def fetch_sitemap_watch(
    client: httpx.AsyncClient,
    *,
    source_id: str,
    sitemap_url: str,
    domain: Domain,
    max_items: int = 10,
    state: Optional[FeedConditionalState] = None,
) -> SourceIngestionResult:
    """Compliant ETag/If-Modified-Since sitemap watcher (e.g. Anthropic without official RSS)."""
    try:
        resp = await client.get(sitemap_url, headers=_cond_headers(state), follow_redirects=True)
        if resp.status_code == 304:
            return SourceIngestionResult(
                source_id=source_id,
                ok=True,
                not_modified=True,
                etag=state.etag if state else None,
                last_modified=state.last_modified if state else None,
                fetched_at=_now(),
            )
        resp.raise_for_status()
        urls = parse_sitemap_news_urls(resp.text, max_items=max_items)
        items = [
            _candidate(
                source_id=source_id,
                domain=domain,
                title=row["url"].rstrip("/").split("/")[-1].replace("-", " ").capitalize(),
                url=row["url"] or "",
                pub_date=parse_date_safe(row.get("lastmod")),
                publication_status=PublicationStatus.CORPORATE_WHITEPAPER,
            )
            for row in urls
            if row.get("url")
        ]
        return SourceIngestionResult(
            source_id=source_id,
            ok=True,
            candidate_count=len(items),
            candidates=items,
            etag=resp.headers.get("etag"),
            last_modified=resp.headers.get("last-modified"),
            fetched_at=_now(),
        )
    except Exception as exc:
        return SourceIngestionResult(
            source_id=source_id,
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            fetched_at=_now(),
        )


async def fetch_arxiv_papers(
    client: httpx.AsyncClient,
    *,
    source_id: str,
    base_url: str,
    categories: list[str],
    max_items: int = 10,
) -> SourceIngestionResult:
    query = " OR ".join(f"cat:{cat}" for cat in categories)
    params = {
        "search_query": query,
        "sortBy": "submittedDate",
        "sortOrder": "descending",
        "max_results": str(max_items),
    }
    try:
        resp = await client.get(
            base_url,
            params=params,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )
        resp.raise_for_status()
        parsed = parse_feed_xml(resp.text, max_items=max_items)
        items = [
            _candidate(
                source_id=source_id,
                domain=Domain.AI_TECH,
                title=row["title"] or "",
                url=row["url"] or "",
                summary=row.get("summary") or "",
                pub_date=parse_date_safe(row.get("pub_date")),
                identifiers=SourceIdentifiers(arxiv_id=extract_arxiv_id(row["url"] or "")),
                publication_status=PublicationStatus.PREPRINT,
            )
            for row in parsed
            if row.get("title") and row.get("url")
        ]
        return SourceIngestionResult(
            source_id=source_id,
            ok=True,
            candidate_count=len(items),
            candidates=items,
            fetched_at=_now(),
        )
    except Exception as exc:
        return SourceIngestionResult(
            source_id=source_id,
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            fetched_at=_now(),
        )


async def fetch_pubmed_recent(
    client: httpx.AsyncClient,
    *,
    source_id: str,
    base_url: str,
    term: str = '("artificial intelligence"[Title/Abstract] OR "clinical trial"[Publication Type])',
    max_items: int = 10,
    api_key: str = "",
    tool_name: str = "ai-medical-newsroom",
    contact_email: str = "editorial@example.com",
) -> SourceIngestionResult:
    try:
        search_params: dict[str, str] = {
            "db": "pubmed",
            "term": term,
            "retmax": str(max_items),
            "sort": "pub_date",
            "retmode": "json",
            "tool": tool_name,
            "email": contact_email,
        }
        if api_key:
            search_params["api_key"] = api_key
        esearch = await client.get(
            f"{base_url.rstrip('/')}/esearch.fcgi",
            params=search_params,
            headers={"User-Agent": USER_AGENT},
        )
        esearch.raise_for_status()
        id_list: list[str] = esearch.json().get("esearchresult", {}).get("idlist", [])
        if not id_list:
            return SourceIngestionResult(source_id=source_id, ok=True, fetched_at=_now())

        summary_params: dict[str, str] = {
            "db": "pubmed",
            "id": ",".join(id_list),
            "retmode": "json",
            "tool": tool_name,
            "email": contact_email,
        }
        if api_key:
            summary_params["api_key"] = api_key
        esummary = await client.get(
            f"{base_url.rstrip('/')}/esummary.fcgi",
            params=summary_params,
            headers={"User-Agent": USER_AGENT},
        )
        esummary.raise_for_status()
        result_map = esummary.json().get("result", {})

        items: list[NewsCandidate] = []
        for pmid in id_list:
            rec = result_map.get(pmid)
            if not isinstance(rec, dict):
                continue
            title = strip_html(rec.get("title") or "")
            if not title:
                continue
            article_ids = rec.get("articleids") or []
            doi = next(
                (aid.get("value") for aid in article_ids if aid.get("idtype") == "doi"),
                None,
            )
            pubtypes = [pt.lower() for pt in (rec.get("pubtype") or [])]
            status = (
                PublicationStatus.RETRACTED
                if any("retracted publication" in pt for pt in pubtypes)
                else PublicationStatus.PEER_REVIEWED
            )
            items.append(
                _candidate(
                    source_id=source_id,
                    domain=Domain.BIOMEDICAL_RESEARCH,
                    title=title,
                    url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    pub_date=parse_date_safe(rec.get("pubdate")),
                    identifiers=SourceIdentifiers(pmid=str(pmid), doi=doi),
                    publication_status=status,
                    raw_metadata={"journal": rec.get("fulljournalname"), "pubtype": pubtypes},
                )
            )
        return SourceIngestionResult(
            source_id=source_id,
            ok=True,
            candidate_count=len(items),
            candidates=items,
            fetched_at=_now(),
        )
    except Exception as exc:
        return SourceIngestionResult(
            source_id=source_id,
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            fetched_at=_now(),
        )


async def fetch_europe_pmc_recent(
    client: httpx.AsyncClient,
    *,
    source_id: str,
    base_url: str,
    query: str = '"artificial intelligence" AND OPEN_ACCESS:Y',
    max_items: int = 10,
) -> SourceIngestionResult:
    try:
        resp = await client.get(
            f"{base_url.rstrip('/')}/search",
            params={
                "query": query,
                "format": "json",
                "pageSize": str(max_items),
                "sort": "P_PDATE_D desc",
            },
            headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        records = resp.json().get("resultList", {}).get("result", [])
        items: list[NewsCandidate] = []
        for rec in records[:max_items]:
            pmid = rec.get("pmid")
            doi = rec.get("doi")
            pmcid = rec.get("pmcid")
            url = (
                f"https://europepmc.org/article/PMC/{pmcid}"
                if pmcid
                else f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
                if pmid
                else f"https://doi.org/{doi}"
                if doi
                else ""
            )
            title = strip_html(rec.get("title") or "")
            if not title or not url:
                continue
            is_preprint = str(rec.get("source") or "").upper() == "PPR"
            items.append(
                _candidate(
                    source_id=source_id,
                    domain=Domain.BIOMEDICAL_RESEARCH,
                    title=title,
                    url=url,
                    summary=strip_html(rec.get("abstractText") or ""),
                    pub_date=parse_date_safe(rec.get("firstPublicationDate")),
                    identifiers=SourceIdentifiers(pmid=pmid, doi=doi),
                    publication_status=(
                        PublicationStatus.PREPRINT
                        if is_preprint
                        else PublicationStatus.PEER_REVIEWED
                    ),
                    raw_metadata={"isOpenAccess": rec.get("isOpenAccess"), "pmcid": pmcid},
                )
            )
        return SourceIngestionResult(
            source_id=source_id,
            ok=True,
            candidate_count=len(items),
            candidates=items,
            fetched_at=_now(),
        )
    except Exception as exc:
        return SourceIngestionResult(
            source_id=source_id,
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            fetched_at=_now(),
        )


async def fetch_clinicaltrials_recent(
    client: httpx.AsyncClient,
    *,
    source_id: str,
    base_url: str,
    query: str = "artificial intelligence",
    max_items: int = 10,
) -> SourceIngestionResult:
    try:
        resp = await client.get(
            base_url,
            params={
                "query.term": query,
                "pageSize": str(max_items),
                "sort": "LastUpdatePostDate:desc",
            },
            headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        studies = resp.json().get("studies", [])
        items: list[NewsCandidate] = []
        for study in studies[:max_items]:
            proto = study.get("protocolSection", {})
            ident = proto.get("identificationModule", {})
            status_mod = proto.get("statusModule", {})
            nct_id = ident.get("nctId")
            title = ident.get("briefTitle") or ident.get("officialTitle") or ""
            if not nct_id or not title:
                continue
            last_update = status_mod.get("lastUpdatePostDateStruct", {}).get("date")
            items.append(
                _candidate(
                    source_id=source_id,
                    domain=Domain.MEDICINE_HEALTH,
                    title=title,
                    url=f"https://clinicaltrials.gov/study/{nct_id}",
                    pub_date=parse_date_safe(last_update),
                    identifiers=SourceIdentifiers(nct_id=nct_id),
                    publication_status=PublicationStatus.CLINICAL_TRIAL_REGISTRY,
                    raw_metadata={
                        "overallStatus": status_mod.get("overallStatus"),
                        "hasResults": study.get("hasResults", False),
                    },
                )
            )
        return SourceIngestionResult(
            source_id=source_id,
            ok=True,
            candidate_count=len(items),
            candidates=items,
            fetched_at=_now(),
        )
    except Exception as exc:
        return SourceIngestionResult(
            source_id=source_id,
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            fetched_at=_now(),
        )


async def fetch_biorxiv_medrxiv_recent(
    client: httpx.AsyncClient,
    *,
    source_id: str,
    base_url: str,
    server: str = "medrxiv",
    window_days: int = 7,
    max_items: int = 10,
) -> SourceIngestionResult:
    bounded_days = max(1, min(window_days, 7))
    end_date = date.today()
    start_date = end_date - timedelta(days=bounded_days)
    url = f"{base_url.rstrip('/')}/{server}/{start_date.isoformat()}/{end_date.isoformat()}/0"
    try:
        resp = await client.get(url, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
        collection = resp.json().get("collection", [])
        items: list[NewsCandidate] = []
        for rec in collection[:max_items]:
            doi = rec.get("doi")
            title = strip_html(rec.get("title") or "")
            if not doi or not title:
                continue
            items.append(
                _candidate(
                    source_id=source_id,
                    domain=Domain.BIOMEDICAL_RESEARCH,
                    title=title,
                    url=f"https://doi.org/{doi}",
                    summary=strip_html(rec.get("abstract") or ""),
                    pub_date=parse_date_safe(rec.get("date")),
                    identifiers=SourceIdentifiers(doi=doi),
                    publication_status=PublicationStatus.PREPRINT,
                    force_risk_level=RiskLevel.HIGH,
                    raw_metadata={"server": server, "category": rec.get("category")},
                )
            )
        return SourceIngestionResult(
            source_id=source_id,
            ok=True,
            candidate_count=len(items),
            candidates=items,
            fetched_at=_now(),
        )
    except Exception as exc:
        return SourceIngestionResult(
            source_id=source_id,
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            fetched_at=_now(),
        )


async def fetch_openfda_enforcement(
    client: httpx.AsyncClient,
    *,
    source_id: str,
    base_url: str,
    max_items: int = 10,
    api_key: str = "",
) -> SourceIngestionResult:
    params: dict[str, str] = {"sort": "report_date:desc", "limit": str(max_items)}
    if api_key:
        params["api_key"] = api_key
    try:
        resp = await client.get(
            f"{base_url.rstrip('/')}/drug/enforcement.json",
            params=params,
            headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
        items: list[NewsCandidate] = []
        for rec in results[:max_items]:
            recall_num = rec.get("recall_number") or "unknown"
            reason = strip_html(rec.get("reason_for_recall") or "")
            prod = strip_html(rec.get("product_description") or "")
            raw_date = rec.get("report_date")
            iso_date = (
                f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}"
                if raw_date and len(raw_date) == 8
                else None
            )
            items.append(
                _candidate(
                    source_id=source_id,
                    domain=Domain.MEDICINE_HEALTH,
                    title=f"FDA Recall {recall_num}: {prod[:110]}",
                    url=f"https://api.fda.gov/drug/enforcement.json?search=recall_number:{recall_num}",
                    summary=reason,
                    pub_date=parse_date_safe(iso_date),
                    identifiers=SourceIdentifiers(regulatory_ref=f"FDA {recall_num}"),
                    publication_status=PublicationStatus.REGULATORY_ALERT,
                    force_risk_level=RiskLevel.HIGH,
                    raw_metadata={"classification": rec.get("classification")},
                )
            )
        return SourceIngestionResult(
            source_id=source_id,
            ok=True,
            candidate_count=len(items),
            candidates=items,
            fetched_at=_now(),
        )
    except Exception as exc:
        return SourceIngestionResult(
            source_id=source_id,
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            fetched_at=_now(),
        )


async def fetch_aemps_cima_updates(
    client: httpx.AsyncClient,
    *,
    source_id: str,
    base_url: str,
    max_items: int = 10,
) -> SourceIngestionResult:
    try:
        resp = await client.get(
            f"{base_url.rstrip('/')}/medicamentos",
            params={"pagina": "1", "tamanioPagina": str(max_items)},
            headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        results = resp.json().get("resultados", [])
        items: list[NewsCandidate] = []
        for rec in results[:max_items]:
            nregistro = str(rec.get("nregistro") or "").strip()
            nombre = str(rec.get("nombre") or "").strip()
            if not nregistro or not nombre:
                continue
            items.append(
                _candidate(
                    source_id=source_id,
                    domain=Domain.MEDICINE_HEALTH,
                    title=f"AEMPS CIMA: {nombre}",
                    url=f"https://cima.aemps.es/cima/publico/detalle.html?nregistro={nregistro}",
                    identifiers=SourceIdentifiers(regulatory_ref=f"AEMPS {nregistro}"),
                    publication_status=PublicationStatus.REGULATORY_ALERT,
                    force_risk_level=RiskLevel.HIGH,
                    raw_metadata={
                        "notas": rec.get("notas"),
                        "comerc": rec.get("comerc"),
                        "labtitular": rec.get("labtitular"),
                    },
                )
            )
        return SourceIngestionResult(
            source_id=source_id,
            ok=True,
            candidate_count=len(items),
            candidates=items,
            fetched_at=_now(),
        )
    except Exception as exc:
        return SourceIngestionResult(
            source_id=source_id,
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            fetched_at=_now(),
        )


async def fetch_hacker_news_top(
    client: httpx.AsyncClient,
    *,
    source_id: str,
    base_url: str,
    max_items: int = 10,
) -> SourceIngestionResult:
    try:
        resp = await client.get(f"{base_url.rstrip('/')}/topstories.json")
        resp.raise_for_status()
        ids = resp.json()[:max_items]
        items: list[NewsCandidate] = []
        for item_id in ids:
            detail_resp = await client.get(f"{base_url.rstrip('/')}/item/{item_id}.json")
            if detail_resp.status_code != 200:
                continue
            detail = detail_resp.json() or {}
            title = detail.get("title")
            url = detail.get("url") or f"https://news.ycombinator.com/item?id={item_id}"
            if not title:
                continue
            ts = detail.get("time")
            pub_date = datetime.fromtimestamp(ts, tz=timezone.utc).date() if ts else None
            items.append(
                _candidate(
                    source_id=source_id,
                    domain=Domain.AI_TECH,
                    title=title,
                    url=url,
                    pub_date=pub_date,
                    can_be_primary_source=False,
                    raw_metadata={
                        "hn_score": detail.get("score"),
                        "comments": detail.get("descendants"),
                    },
                )
            )
        return SourceIngestionResult(
            source_id=source_id,
            ok=True,
            candidate_count=len(items),
            candidates=items,
            fetched_at=_now(),
        )
    except Exception as exc:
        return SourceIngestionResult(
            source_id=source_id,
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            fetched_at=_now(),
        )
