from __future__ import annotations

from fastapi import Depends, FastAPI, Header, HTTPException, status

from app.config import settings
from app.gatekeeper import evaluate_gate
from app.grounding import run_grounding_check
from app.ingestion.models import IngestPreviewRequest, IngestPreviewResponse
from app.ingestion.registry import load_sources_catalog, run_ingest_preview
from app.kill_switch import KillSwitchGuard
from app.schemas import EvidenceDossier, GateDecision, GroundingCheckRequest, GroundingCheckResponse
from app.verifiers import (
    IdentifierVerificationRequest,
    IdentifierVerificationResponse,
    verify_identifiers_bundle,
)
from app.voice import VoiceEstimateRequest, VoiceEstimateResponse, estimate_teleprompter_script

app = FastAPI(title=settings.app_name, version="0.2.0")

# Fail-closed until Redis/PG live clients are wired in Phase 2.
_kill_switch_guard = KillSwitchGuard(fail_closed=settings.validator_fail_closed)


def require_internal_token(authorization: str | None = Header(default=None)) -> None:
    if not settings.validator_api_token:
        return
    expected = f"Bearer {settings.validator_api_token}"
    if authorization != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid_internal_token",
        )


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "validator-api",
        "version": "0.2.0",
        "voice_mode": settings.voice_mode,
    }


@app.get("/v1/kill-switch/status")
def kill_switch_status(_: None = Depends(require_internal_token)) -> dict[str, object]:
    result = _kill_switch_guard.check()
    return {
        "active": result.active,
        "source": result.source,
        "reason": result.reason,
        "initial_default_active": settings.initial_kill_switch_active,
    }


@app.get("/v1/sources")
def list_sources(_: None = Depends(require_internal_token)) -> dict[str, object]:
    catalog = load_sources_catalog()
    return {
        "count": len(catalog),
        "enabled_count": sum(1 for s in catalog if s.get("enabled", True)),
        "sources": [
            {
                "id": s.get("id"),
                "name": s.get("name"),
                "domain": s.get("domain"),
                "tier": s.get("tier"),
                "method": s.get("method"),
                "can_be_primary_source": s.get("can_be_primary_source", True),
                "force_risk_level": s.get("force_risk_level"),
                "enabled": s.get("enabled", True),
            }
            for s in catalog
        ],
    }


@app.post("/v1/ingest/preview", response_model=IngestPreviewResponse)
async def ingest_preview(
    req: IngestPreviewRequest, _: None = Depends(require_internal_token)
) -> IngestPreviewResponse:
    return await run_ingest_preview(req)


@app.post("/v1/verify/identifiers", response_model=IdentifierVerificationResponse)
async def verify_identifiers(
    req: IdentifierVerificationRequest, _: None = Depends(require_internal_token)
) -> IdentifierVerificationResponse:
    return await verify_identifiers_bundle(req)


@app.post("/v1/gate/evaluate", response_model=GateDecision)
def gate_evaluate(
    dossier: EvidenceDossier, _: None = Depends(require_internal_token)
) -> GateDecision:
    return evaluate_gate(dossier)


@app.post("/v1/grounding/check", response_model=GroundingCheckResponse)
def grounding_check(
    req: GroundingCheckRequest, _: None = Depends(require_internal_token)
) -> GroundingCheckResponse:
    return run_grounding_check(req)


@app.post("/v1/voice/estimate", response_model=VoiceEstimateResponse)
def voice_estimate(
    req: VoiceEstimateRequest, _: None = Depends(require_internal_token)
) -> VoiceEstimateResponse:
    return estimate_teleprompter_script(req)
