from __future__ import annotations

import asyncio

import httpx

from app.verifiers import (
    IdentifierVerificationRequest,
    verify_doi,
    verify_identifiers_bundle,
    verify_pmid,
    verify_primary_url,
)


def test_ssrf_blocks_private_loopback_and_metadata_ips() -> None:
    async def _run() -> None:
        async with httpx.AsyncClient() as client:
            for bad_url in (
                "http://127.0.0.1:8000/healthz",
                "http://169.254.169.254/latest/meta-data/",
                "http://10.0.0.5/internal",
                "http://localhost/admin",
                "file:///etc/passwd",
            ):
                res = await verify_primary_url(bad_url, client, resolve_dns=False)
                assert res.verified is False
                assert res.error is not None

    asyncio.run(_run())


def test_crossref_openalex_pubmed_and_retraction_detection() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "example.org/paper" in url:
            return httpx.Response(200, text="<html><title>Primary Study Title</title></html>")
        if "api.crossref.org/works/10.1000%2Fretracted" in url:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "title": ["Old Claim Study"],
                        "publisher": "Test Press",
                        "update-to": [{"type": "retraction", "label": "Retraction"}],
                    }
                },
            )
        if "api.openalex.org" in url:
            return httpx.Response(
                200,
                json={
                    "title": "Old Claim Study",
                    "is_retracted": True,
                    "open_access": {"is_oa": True, "oa_url": "https://example.org/paper"},
                },
            )
        if "esummary.fcgi" in url:
            return httpx.Response(
                200,
                json={
                    "result": {
                        "987654": {
                            "title": "Verified PubMed Entry",
                            "fulljournalname": "NEJM AI",
                            "pubdate": "2026 Dec",
                            "articleids": [{"idtype": "doi", "value": "10.1000/retracted"}],
                            "pubtype": ["Journal Article"],
                        }
                    }
                },
            )
        return httpx.Response(404)

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            doi_res = await verify_doi("10.1000/retracted", client)
            assert doi_res.verified_crossref is True
            assert doi_res.verified_openalex is True
            assert doi_res.is_retracted is True
            assert doi_res.is_open_access is True

            pmid_res = await verify_pmid("987654", client)
            assert pmid_res.verified_pubmed is True
            assert pmid_res.is_retracted is False

            bundle = await verify_identifiers_bundle(
                IdentifierVerificationRequest(
                    primary_url="https://example.org/paper",
                    doi="10.1000/retracted",
                    pmid="987654",
                    resolve_dns=False,
                ),
                client=client,
            )
            assert bundle.any_retracted is True
            assert bundle.all_provided_verified is False

    asyncio.run(_run())
