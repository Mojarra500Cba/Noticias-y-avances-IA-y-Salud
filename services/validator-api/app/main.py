from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from uuid import UUID

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.analytics import (
    AnalyticsEngine,
    EditorialInsightsResponse,
    MetricSnapshotInput,
    NormalizedMetricSnapshot,
)
from app.config import settings
from app.content_engine import ContentBundleRequest, ContentBundleResponse, build_content_bundle
from app.editorial_store import (
    CreateStoryFromDossierRequest,
    EditorialPolicyError,
    EditorialStory,
    InMemoryEditorialStore,
    PolicyUpdateRequest,
    StoryTransitionRequest,
)
from app.gatekeeper import evaluate_gate
from app.grounding import run_grounding_check
from app.ingestion.models import IngestPreviewRequest, IngestPreviewResponse
from app.ingestion.registry import load_sources_catalog, run_ingest_preview
from app.kill_switch import KillSwitchGuard
from app.llm_router import LlmRouteDecision, LlmRouteRequest, route_llm_call
from app.publishers import PublishExecuteRequest, PublishRecord, ShadowPublisherEngine
from app.schemas import (
    Domain,
    EditorialState,
    EvidenceDossier,
    GateDecision,
    GroundingCheckRequest,
    GroundingCheckResponse,
)
from app.telegram_kill import TelegramUpdate, handle_telegram_command
from app.verifiers import (
    IdentifierVerificationRequest,
    IdentifierVerificationResponse,
    verify_identifiers_bundle,
)
from app.voice import VoiceEstimateRequest, VoiceEstimateResponse, estimate_teleprompter_script

app = FastAPI(title=settings.app_name, version="0.4.0")

_store = InMemoryEditorialStore(
    initial_kill_switch=settings.initial_kill_switch_active,
    seed_samples=settings.seed_demo_stories,
)

# Guard checks both store state and fail-closed semantics.
_kill_switch_guard = KillSwitchGuard(
    redis_reader=lambda: _store.get_kill_switch(),
    postgres_reader=lambda: _store.get_kill_switch(),
    fail_closed=settings.validator_fail_closed,
)
_publisher = ShadowPublisherEngine(store=_store, guard=_kill_switch_guard)
_analytics = AnalyticsEngine()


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
        "version": "0.4.0",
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


@app.post("/v1/kill-switch/enable")
def kill_switch_enable(
    actor: str = "editorial_panel", _: None = Depends(require_internal_token)
) -> dict[str, object]:
    policy = _store.set_kill_switch(True, actor=actor, source="api")
    return {"active": True, "policy": policy}


@app.post("/v1/kill-switch/disable")
def kill_switch_disable(
    actor: str = "editorial_panel", _: None = Depends(require_internal_token)
) -> dict[str, object]:
    policy = _store.set_kill_switch(False, actor=actor, source="api")
    return {"active": False, "policy": policy}


@app.get("/v1/policies")
def get_policies(_: None = Depends(require_internal_token)) -> dict[str, object]:
    return _store.policy.model_dump()


@app.put("/v1/policies")
def update_policies(
    req: PolicyUpdateRequest, _: None = Depends(require_internal_token)
) -> dict[str, object]:
    return _store.update_policy(req).model_dump()


@app.get("/v1/stories")
def list_stories(
    state: Optional[EditorialState] = None,
    domain: Optional[Domain] = None,
    _: None = Depends(require_internal_token),
) -> dict[str, object]:
    items = _store.list_stories(state=state, domain=domain)
    return {"count": len(items), "stories": [s.model_dump(mode="json") for s in items]}


@app.post("/v1/stories", status_code=status.HTTP_201_CREATED)
def create_story(
    req: CreateStoryFromDossierRequest, _: None = Depends(require_internal_token)
) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    decision = evaluate_gate(req.dossier)
    story = EditorialStory(
        story_id=req.dossier.story_id,
        title=req.title,
        domain=req.dossier.domain,
        editorial_state=decision.recommended_state,
        viral_potential_score=decision.viral_potential_score,
        scientific_reliability_score=decision.scientific_reliability_score,
        risk_level=decision.risk_level,
        mandatory_human_review=decision.mandatory_human_review,
        required_labels=decision.required_labels,
        blocked_reasons=decision.blocked_reasons,
        primary_source=req.dossier.primary_source,
        identifiers=req.dossier.identifiers,
        dates=req.dossier.dates,
        evidence_metadata=req.dossier.evidence_metadata,
        claims_audit=req.dossier.claims_audit,
        draft_script=req.draft_script,
        social_copy_summary=req.social_copy_summary,
        is_sample=False,
        created_at=now,
        updated_at=now,
    )
    created = _store.create_story(story)
    return {"story": created.model_dump(mode="json"), "gate_decision": decision.model_dump()}


@app.get("/v1/stories/{story_id}")
def get_story(story_id: UUID, _: None = Depends(require_internal_token)) -> dict[str, object]:
    try:
        story = _store.get_story(story_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="story_not_found") from exc
    return {
        "story": story.model_dump(mode="json"),
        "teleprompter": _store.build_teleprompter_view(story_id),
    }


@app.post("/v1/stories/{story_id}/transition")
def transition_story(
    story_id: UUID,
    req: StoryTransitionRequest,
    _: None = Depends(require_internal_token),
) -> dict[str, object]:
    try:
        updated = _store.transition_story(story_id, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="story_not_found") from exc
    except EditorialPolicyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"story": updated.model_dump(mode="json")}


@app.post("/v1/stories/{story_id}/voiceover")
async def upload_voiceover(
    story_id: UUID,
    file: UploadFile = File(...),
    uploaded_by: str = Form(default="owner"),
    _: None = Depends(require_internal_token),
) -> dict[str, object]:
    content = await file.read()
    try:
        updated = _store.attach_voiceover(
            story_id=story_id,
            filename=file.filename or "recording.wav",
            content=content,
            mime_type=file.content_type or "audio/wav",
            uploaded_by=uploaded_by,
            upload_dir=Path(settings.voiceover_upload_dir),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="story_not_found") from exc
    except EditorialPolicyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"story": updated.model_dump(mode="json")}


@app.get("/v1/audit-events")
def list_audit_events(
    limit: int = 50, _: None = Depends(require_internal_token)
) -> dict[str, object]:
    bounded = max(1, min(limit, 200))
    events = list(reversed(_store.audit_events[-bounded:]))
    return {"count": len(events), "events": [e.model_dump(mode="json") for e in events]}


@app.post("/v1/telegram/webhook")
def telegram_webhook(
    update: TelegramUpdate,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict[str, object]:
    if settings.telegram_webhook_secret:
        if x_telegram_bot_api_secret_token != settings.telegram_webhook_secret:
            raise HTTPException(status_code=401, detail="invalid_telegram_secret")
    return handle_telegram_command(
        update,
        store=_store,
        allowed_chat_id=settings.telegram_admin_chat_id,
    )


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


@app.post("/v1/content/bundle", response_model=ContentBundleResponse)
def content_bundle(
    req: ContentBundleRequest, _: None = Depends(require_internal_token)
) -> ContentBundleResponse:
    return build_content_bundle(req)


@app.post("/v1/voice/estimate", response_model=VoiceEstimateResponse)
def voice_estimate(
    req: VoiceEstimateRequest, _: None = Depends(require_internal_token)
) -> VoiceEstimateResponse:
    return estimate_teleprompter_script(req)


@app.post("/v1/publish/execute", response_model=PublishRecord)
def publish_execute(
    req: PublishExecuteRequest, _: None = Depends(require_internal_token)
) -> PublishRecord:
    try:
        return _publisher.execute(req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="story_not_found") from exc


@app.get("/v1/publish/records")
def publish_records(_: None = Depends(require_internal_token)) -> dict[str, object]:
    items = _publisher.list_records()
    return {"count": len(items), "records": [r.model_dump(mode="json") for r in items]}


@app.get("/v1/publish/dlq")
def publish_dlq(_: None = Depends(require_internal_token)) -> dict[str, object]:
    items = _publisher.list_dlq()
    return {"count": len(items), "dlq": [r.model_dump(mode="json") for r in items]}


@app.post("/v1/analytics/snapshots", response_model=NormalizedMetricSnapshot)
def analytics_record_snapshot(
    req: MetricSnapshotInput, _: None = Depends(require_internal_token)
) -> NormalizedMetricSnapshot:
    return _analytics.record_snapshot(req)


@app.get("/v1/analytics/insights", response_model=EditorialInsightsResponse)
def analytics_insights(_: None = Depends(require_internal_token)) -> EditorialInsightsResponse:
    return _analytics.build_insights()


@app.post("/v1/llm/route", response_model=LlmRouteDecision)
def llm_route(
    req: LlmRouteRequest, _: None = Depends(require_internal_token)
) -> LlmRouteDecision:
    return route_llm_call(req)


# Optional static Editorial Panel mount (zero-build preview & local operations)
_panel_dir = Path(settings.panel_static_dir)
if settings.serve_panel_static and _panel_dir.is_dir():
    app.mount("/panel", StaticFiles(directory=str(_panel_dir), html=True), name="editorial-panel")

    @app.get("/", include_in_schema=False)
    def root_redirect() -> RedirectResponse:
        return RedirectResponse(url="/panel/")

    @app.get("/panel/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        svg = _panel_dir / "favicon.svg"
        return FileResponse(str(svg), media_type="image/svg+xml")
