from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field

from app.config import settings
from app.ingestion.connectors import USER_AGENT
from app.schemas import AccessType
from app.security import UnsafeUrlError, validate_public_http_url

HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


class IdentifierVerificationRequest(BaseModel):
    primary_url: Optional[str] = None
    doi: Optional[str] = None
    pmid: Optional[str] = None
    resolve_dns: bool = True


class PrimaryUrlCheck(BaseModel):
    url: str
    verified: bool
    http_status: Optional[int] = None
    final_url: Optional[str] = None
    content_sha256: Optional[str] = None
    extracted_title: Optional[str] = None
    access_type: AccessType = AccessType.UNREACHABLE
    error: Optional[str] = None


class DoiCheck(BaseModel):
    doi: str
    verified_crossref: bool = False
    verified_openalex: bool = False
    title: Optional[str] = None
    publisher: Optional[str] = None
    is_retracted: bool = False
    is_open_access: Optional[bool] = None
    oa_url: Optional[str] = None
    error: Optional[str] = None


class PmidCheck(BaseModel):
    pmid: str
    verified_pubmed: bool = False
    title: Optional[str] = None
    journal: Optional[str] = None
    pubdate: Optional[str] = None
    doi: Optional[str] = None
    is_retracted: bool = False
    error: Optional[str] = None


class IdentifierVerificationResponse(BaseModel):
    all_provided_verified: bool
    any_retracted: bool
    url_check: Optional[PrimaryUrlCheck] = None
    doi_check: Optional[DoiCheck] = None
    pmid_check: Optional[PmidCheck] = None
    verified_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


async def verify_primary_url(
    url: str,
    client: httpx.AsyncClient,
    *,
    resolve_dns: bool = True,
) -> PrimaryUrlCheck:
    try:
        safe_url = validate_public_http_url(url, resolve_dns=resolve_dns)
    except UnsafeUrlError as exc:
        return PrimaryUrlCheck(
            url=url,
            verified=False,
            access_type=AccessType.UNREACHABLE,
            error=str(exc),
        )

    try:
        resp = await client.get(safe_url, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
        final_url = str(resp.url)
        # Re-validate redirect target to prevent SSRF via 302 -> 169.254.169.254
        try:
            validate_public_http_url(final_url, resolve_dns=resolve_dns)
        except UnsafeUrlError as exc:
            return PrimaryUrlCheck(
                url=url,
                final_url=final_url,
                http_status=resp.status_code,
                verified=False,
                access_type=AccessType.UNREACHABLE,
                error=f"unsafe_redirect:{exc}",
            )

        digest = hashlib.sha256(resp.content).hexdigest()
        title_match = HTML_TITLE_RE.search(resp.text[:20_000])
        title = re.sub(r"\s+", " ", title_match.group(1)).strip()[:300] if title_match else None
        ok = 200 <= resp.status_code < 300
        return PrimaryUrlCheck(
            url=url,
            verified=ok,
            http_status=resp.status_code,
            final_url=final_url,
            content_sha256=digest,
            extracted_title=title,
            access_type=AccessType.OPEN_ACCESS if ok else AccessType.UNREACHABLE,
        )
    except Exception as exc:
        return PrimaryUrlCheck(
            url=url,
            verified=False,
            access_type=AccessType.UNREACHABLE,
            error=f"{type(exc).__name__}: {exc}",
        )


async def verify_doi(
    doi: str,
    client: httpx.AsyncClient,
    *,
    crossref_mailto: str = "",
    openalex_mailto: str = "",
) -> DoiCheck:
    clean_doi = doi.strip()
    encoded = quote(clean_doi, safe="")
    out = DoiCheck(doi=clean_doi)
    errors: list[str] = []

    # 1. Crossref authority check + retraction updates
    try:
        mailto = crossref_mailto or settings.crossref_mailto
        headers = {"User-Agent": f"{USER_AGENT} (mailto:{mailto})"}
        cr = await client.get(f"https://api.crossref.org/works/{encoded}", headers=headers)
        if cr.status_code == 200:
            msg = cr.json().get("message", {})
            out.verified_crossref = True
            titles = msg.get("title") or []
            out.title = titles[0] if titles else None
            out.publisher = msg.get("publisher")
            updates = msg.get("update-to") or []
            for upd in updates:
                upd_type = str(upd.get("type") or "").lower()
                upd_label = str(upd.get("label") or "").lower()
                if "retract" in upd_type or "retract" in upd_label:
                    out.is_retracted = True
            relations = msg.get("relation") or {}
            if "is-retracted-by" in relations:
                out.is_retracted = True
        elif cr.status_code == 404:
            errors.append("crossref_404_not_found")
        else:
            errors.append(f"crossref_http_{cr.status_code}")
    except Exception as exc:
        errors.append(f"crossref_{type(exc).__name__}")

    # 2. OpenAlex OA + retraction cross-check
    try:
        oa_params = {"mailto": openalex_mailto or settings.openalex_mailto}
        oa = await client.get(
            f"https://api.openalex.org/works/https://doi.org/{encoded}",
            params=oa_params,
            headers={"User-Agent": USER_AGENT},
        )
        if oa.status_code == 200:
            data = oa.json()
            out.verified_openalex = True
            if not out.title:
                out.title = data.get("title")
            if data.get("is_retracted") is True:
                out.is_retracted = True
            oa_info = data.get("open_access") or {}
            out.is_open_access = oa_info.get("is_oa")
            out.oa_url = oa_info.get("oa_url")
    except Exception as exc:
        errors.append(f"openalex_{type(exc).__name__}")

    if errors and not (out.verified_crossref or out.verified_openalex):
        out.error = "; ".join(errors)
    return out


async def verify_pmid(
    pmid: str,
    client: httpx.AsyncClient,
    *,
    api_key: str = "",
) -> PmidCheck:
    clean_pmid = pmid.strip()
    if not clean_pmid.isdigit():
        return PmidCheck(pmid=clean_pmid, verified_pubmed=False, error="invalid_pmid_format")

    params: dict[str, str] = {
        "db": "pubmed",
        "id": clean_pmid,
        "retmode": "json",
        "tool": settings.ncbi_tool_name,
        "email": settings.ncbi_contact_email,
    }
    if api_key or settings.ncbi_api_key:
        params["api_key"] = api_key or settings.ncbi_api_key

    try:
        resp = await client.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
            params=params,
            headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        rec = resp.json().get("result", {}).get(clean_pmid)
        if not isinstance(rec, dict) or rec.get("error"):
            return PmidCheck(pmid=clean_pmid, verified_pubmed=False, error="pubmed_not_found")

        pubtypes = [str(pt).lower() for pt in (rec.get("pubtype") or [])]
        retracted = any(
            "retracted publication" in pt or "retraction of publication" in pt for pt in pubtypes
        )
        article_ids = rec.get("articleids") or []
        doi = next(
            (aid.get("value") for aid in article_ids if aid.get("idtype") == "doi"),
            None,
        )
        return PmidCheck(
            pmid=clean_pmid,
            verified_pubmed=True,
            title=rec.get("title"),
            journal=rec.get("fulljournalname"),
            pubdate=rec.get("pubdate"),
            doi=doi,
            is_retracted=retracted,
        )
    except Exception as exc:
        return PmidCheck(
            pmid=clean_pmid,
            verified_pubmed=False,
            error=f"{type(exc).__name__}: {exc}",
        )


async def verify_identifiers_bundle(
    req: IdentifierVerificationRequest,
    *,
    client: Optional[httpx.AsyncClient] = None,
) -> IdentifierVerificationResponse:
    async def _run(http_client: httpx.AsyncClient) -> IdentifierVerificationResponse:
        url_check = (
            await verify_primary_url(req.primary_url, http_client, resolve_dns=req.resolve_dns)
            if req.primary_url
            else None
        )
        doi_check = await verify_doi(req.doi, http_client) if req.doi else None
        pmid_check = await verify_pmid(req.pmid, http_client) if req.pmid else None

        checks_ok: list[bool] = []
        if url_check is not None:
            checks_ok.append(url_check.verified)
        if doi_check is not None:
            checks_ok.append(doi_check.verified_crossref or doi_check.verified_openalex)
        if pmid_check is not None:
            checks_ok.append(pmid_check.verified_pubmed)

        any_retracted = bool(
            (doi_check and doi_check.is_retracted) or (pmid_check and pmid_check.is_retracted)
        )
        return IdentifierVerificationResponse(
            all_provided_verified=bool(checks_ok) and all(checks_ok) and not any_retracted,
            any_retracted=any_retracted,
            url_check=url_check,
            doi_check=doi_check,
            pmid_check=pmid_check,
        )

    if client is not None:
        return await _run(client)
    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0)) as managed_client:
        return await _run(managed_client)
