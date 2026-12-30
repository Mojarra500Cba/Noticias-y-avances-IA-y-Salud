from __future__ import annotations

import asyncio

import httpx

from app.ingestion.connectors import (
    fetch_aemps_cima_updates,
    fetch_arxiv_papers,
    fetch_biorxiv_medrxiv_recent,
    fetch_clinicaltrials_recent,
    fetch_openfda_enforcement,
    fetch_pubmed_recent,
    fetch_rss_source,
    fetch_sitemap_watch,
)
from app.ingestion.feeds import canonicalize_url, compute_dedup_hash, parse_feed_xml
from app.ingestion.models import FeedConditionalState
from app.schemas import Domain, PublicationStatus, RiskLevel

SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>OpenAI News</title>
<item>
  <title>New benchmark release</title>
  <link>https://openai.com/index/new-benchmark/?utm_source=rss&amp;fbclid=abc</link>
  <pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate>
  <description><![CDATA[<p>Evaluation summary with 10.1000/xyz123</p>]]></description>
</item>
</channel></rss>"""

SAMPLE_ARXIV_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>Clinical Reasoning Benchmark</title>
    <link rel="alternate" href="https://arxiv.org/abs/2612.01234v1" />
    <published>2026-12-29T08:00:00Z</published>
    <summary>Preprint abstract evaluating medical reasoning.</summary>
  </entry>
</feed>"""

SAMPLE_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://www.anthropic.com/pricing</loc><lastmod>2026-12-01</lastmod></url>
  <url><loc>https://www.anthropic.com/news/safety-update</loc><lastmod>2026-12-28</lastmod></url>
</urlset>"""


def test_canonicalize_url_and_dedup_hash_strip_tracking() -> None:
    u1 = canonicalize_url("https://Example.COM/path/?utm_source=x&id=42&fbclid=zzz")
    u2 = canonicalize_url("https://example.com/path?id=42")
    assert u1 == u2
    assert compute_dedup_hash(u1, "Título") == compute_dedup_hash(u2, "título")


def test_parse_rss_and_xxe_safety() -> None:
    items = parse_feed_xml(SAMPLE_RSS, max_items=5)
    assert len(items) == 1
    assert "Evaluation summary" in (items[0]["summary"] or "")

    malicious_xxe = """<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
    <rss><channel><item><title>&xxe;</title><link>https://evil.test</link></item></channel></rss>"""
    try:
        parse_feed_xml(malicious_xxe)
        raise AssertionError("Expected defusedxml to reject DTD/XXE payload")
    except Exception as exc:
        assert "EntitiesForbidden" in type(exc).__name__ or "DTD" in type(exc).__name__


def test_rss_304_not_modified_and_sitemap_watch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "rss.xml" in str(request.url):
            if request.headers.get("if-none-match") == '"v1"':
                return httpx.Response(304)
            return httpx.Response(200, text=SAMPLE_RSS, headers={"ETag": '"v1"'})
        return httpx.Response(200, text=SAMPLE_SITEMAP)

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            r1 = await fetch_rss_source(
                client,
                source_id="openai_news",
                url="https://openai.com/news/rss.xml",
                domain=Domain.AI_TECH,
            )
            assert r1.ok and r1.candidate_count == 1
            assert r1.candidates[0].canonical_url == "https://openai.com/index/new-benchmark"
            assert r1.candidates[0].identifiers.doi == "10.1000/xyz123"

            r2 = await fetch_rss_source(
                client,
                source_id="openai_news",
                url="https://openai.com/news/rss.xml",
                domain=Domain.AI_TECH,
                state=FeedConditionalState(etag='"v1"'),
            )
            assert r2.ok and r2.not_modified is True and r2.candidate_count == 0

            sm = await fetch_sitemap_watch(
                client,
                source_id="anthropic_watch",
                sitemap_url="https://www.anthropic.com/sitemap.xml",
                domain=Domain.AI_TECH,
            )
            assert sm.ok and sm.candidate_count == 1
            assert sm.candidates[0].canonical_url.endswith("/news/safety-update")

    asyncio.run(_run())


def test_arxiv_pubmed_ctgov_medrxiv_fda_aemps_connectors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "arxiv.org" in url:
            return httpx.Response(200, text=SAMPLE_ARXIV_ATOM)
        if "esearch.fcgi" in url:
            return httpx.Response(200, json={"esearchresult": {"idlist": ["111", "222"]}})
        if "esummary.fcgi" in url:
            return httpx.Response(
                200,
                json={
                    "result": {
                        "111": {
                            "title": "Valid AI Trial",
                            "pubdate": "2026 Dec 28",
                            "fulljournalname": "Lancet Digital Health",
                            "articleids": [{"idtype": "doi", "value": "10.1016/test"}],
                            "pubtype": ["Randomized Controlled Trial"],
                        },
                        "222": {
                            "title": "Retracted Trial",
                            "pubdate": "2026 Dec 20",
                            "articleids": [],
                            "pubtype": ["Retracted Publication"],
                        },
                    }
                },
            )
        if "clinicaltrials.gov" in url:
            return httpx.Response(
                200,
                json={
                    "studies": [
                        {
                            "hasResults": True,
                            "protocolSection": {
                                "identificationModule": {
                                    "nctId": "NCT01234567",
                                    "briefTitle": "AI ECG Study",
                                },
                                "statusModule": {
                                    "overallStatus": "COMPLETED",
                                    "lastUpdatePostDateStruct": {"date": "2026-12-27"},
                                },
                            },
                        }
                    ]
                },
            )
        if "api.biorxiv.org" in url:
            return httpx.Response(
                200,
                json={
                    "collection": [
                        {
                            "doi": "10.1101/2026.12.28.123456",
                            "title": "Preprint Med Study",
                            "abstract": "Preliminary finding.",
                            "date": "2026-12-28",
                            "category": "health informatics",
                        }
                    ]
                },
            )
        if "api.fda.gov" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "recall_number": "D-001-2026",
                            "product_description": "Sample Drug 50mg",
                            "reason_for_recall": "Label error",
                            "report_date": "20261229",
                            "classification": "Class II",
                        }
                    ]
                },
            )
        if "cima.aemps.es" in url:
            return httpx.Response(
                200,
                json={
                    "resultados": [
                        {
                            "nregistro": "88990",
                            "nombre": "MEDICAMENTO EJEMPLO 10 MG",
                            "notas": True,
                            "comerc": True,
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            ax = await fetch_arxiv_papers(
                client,
                source_id="arxiv_ai_bio",
                base_url="https://export.arxiv.org/api/query",
                categories=["cs.AI"],
            )
            assert ax.candidates[0].publication_status == PublicationStatus.PREPRINT
            assert ax.candidates[0].identifiers.arxiv_id == "2612.01234v1"

            pm = await fetch_pubmed_recent(
                client,
                source_id="pubmed_ncbi",
                base_url="https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
            )
            assert pm.candidate_count == 2
            assert pm.candidates[0].publication_status == PublicationStatus.PEER_REVIEWED
            assert pm.candidates[1].publication_status == PublicationStatus.RETRACTED

            ct = await fetch_clinicaltrials_recent(
                client,
                source_id="clinicaltrials_v2",
                base_url="https://clinicaltrials.gov/api/v2/studies",
            )
            assert ct.candidates[0].identifiers.nct_id == "NCT01234567"

            mx = await fetch_biorxiv_medrxiv_recent(
                client,
                source_id="medrxiv_biorxiv",
                base_url="https://api.biorxiv.org/details",
            )
            assert mx.candidates[0].publication_status == PublicationStatus.PREPRINT
            assert mx.candidates[0].force_risk_level == RiskLevel.HIGH

            fda = await fetch_openfda_enforcement(
                client, source_id="openfda", base_url="https://api.fda.gov"
            )
            assert fda.candidates[0].publication_status == PublicationStatus.REGULATORY_ALERT
            assert fda.candidates[0].force_risk_level == RiskLevel.HIGH

            aemps = await fetch_aemps_cima_updates(
                client,
                source_id="aemps_cima_rss",
                base_url="https://cima.aemps.es/cima/rest",
            )
            assert aemps.candidates[0].force_risk_level == RiskLevel.HIGH
            assert aemps.candidates[0].identifiers.regulatory_ref == "AEMPS 88990"

    asyncio.run(_run())
