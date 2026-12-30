from __future__ import annotations

from fastapi import Depends, FastAPI, Header, HTTPException, status

from app.config import settings
from app.gatekeeper import evaluate_gate
from app.grounding import run_grounding_check
from app.kill_switch import KillSwitchGuard
from app.schemas import EvidenceDossier, GateDecision, GroundingCheckRequest, GroundingCheckResponse

app = FastAPI(title=settings.app_name, version="0.1.0")

# In Phase 0 no live Redis/PG client is wired; fail-closed returns kill_switch active=True.
_kill_switch_guard = KillSwitchGuard(fail_closed=settings.validator_fail_closed)


def require_internal_token(authorization: str | None = Header(default=None)) -> None:
    if not settings.validator_api_token:
        # Unconfigured token stays allowed only for local Phase 0 smoke checks unless enforced.
        return
    expected = f"Bearer {settings.validator_api_token}"
    if authorization != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid_internal_token",
        )


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "validator-api"}


@app.get("/v1/kill-switch/status")
def kill_switch_status(_: None = Depends(require_internal_token)) -> dict[str, object]:
    result = _kill_switch_guard.check()
    return {
        "active": result.active,
        "source": result.source,
        "reason": result.reason,
        "initial_default_active": settings.initial_kill_switch_active,
    }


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
