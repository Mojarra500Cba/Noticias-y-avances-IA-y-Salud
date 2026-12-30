from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from pydantic import BaseModel, Field

AgentTask = Literal[
    "triage",
    "trend_scoring",
    "strategy",
    "social_writing",
    "fact_check",
    "scientific_review",
    "analytics_summary",
]
ProviderName = Literal["anthropic", "gemini", "openai"]


@dataclass(frozen=True)
class ModelSpec:
    provider: ProviderName
    model: str
    tier: Literal["tier_1", "tier_2", "tier_3"]
    input_usd_per_million: float
    output_usd_per_million: float


# Verified December 2026 reference rate cards (USD / 1M tokens)
TIER_FALLBACK_CHAINS: dict[str, list[ModelSpec]] = {
    "tier_1": [
        ModelSpec("anthropic", "claude-haiku-5.5", "tier_1", 0.10, 0.50),
        ModelSpec("gemini", "gemini-2.5-flash-lite", "tier_1", 0.10, 0.40),
        ModelSpec("openai", "gpt-5-mini", "tier_1", 0.25, 2.00),
    ],
    "tier_2": [
        ModelSpec("anthropic", "claude-sonnet-5.6", "tier_2", 2.00, 10.00),
        ModelSpec("gemini", "gemini-4-hydrogen", "tier_2", 1.50, 7.50),
        ModelSpec("openai", "gpt-4.1-mini", "tier_2", 0.40, 1.60),
    ],
    "tier_3": [
        ModelSpec("anthropic", "claude-opus-5.6", "tier_3", 4.00, 20.00),
        ModelSpec("gemini", "gemini-4-carbon", "tier_3", 4.00, 20.00),
        ModelSpec("openai", "gpt-6.3-astra", "tier_3", 8.00, 40.00),
    ],
}

TASK_TO_TIER: dict[AgentTask, str] = {
    "triage": "tier_1",
    "trend_scoring": "tier_1",
    "analytics_summary": "tier_1",
    "strategy": "tier_2",
    "social_writing": "tier_2",
    "fact_check": "tier_3",
    "scientific_review": "tier_3",
}


class LlmRouteRequest(BaseModel):
    task: AgentTask
    estimated_input_tokens: int = Field(..., ge=1)
    estimated_output_tokens: int = Field(..., ge=1)
    daily_spend_so_far_usd: float = Field(default=0.0, ge=0.0)
    daily_budget_usd: float = Field(default=10.0, gt=0.0)
    unhealthy_providers: list[ProviderName] = Field(default_factory=list)
    use_batch_api: bool = False


class LlmRouteDecision(BaseModel):
    allowed: bool
    tier: str
    selected_provider: Optional[ProviderName] = None
    selected_model: Optional[str] = None
    estimated_call_cost_usd: float = 0.0
    projected_daily_spend_usd: float = 0.0
    budget_warning_80pct: bool = False
    fallback_applied: bool = False
    blocked_reason: Optional[str] = None


def estimate_call_cost(
    spec: ModelSpec,
    input_tokens: int,
    output_tokens: int,
    *,
    use_batch_api: bool = False,
) -> float:
    raw = (
        input_tokens * spec.input_usd_per_million + output_tokens * spec.output_usd_per_million
    ) / 1_000_000.0
    if use_batch_api:
        raw *= 0.5
    return round(raw, 6)


def route_llm_call(req: LlmRouteRequest) -> LlmRouteDecision:
    """Select optimal model tier with circuit-breaker failover and hard daily budget cap."""
    tier = TASK_TO_TIER[req.task]
    chain = TIER_FALLBACK_CHAINS[tier]
    unhealthy = set(req.unhealthy_providers)

    chosen: Optional[ModelSpec] = None
    fallback_applied = False
    for idx, candidate in enumerate(chain):
        if candidate.provider not in unhealthy:
            chosen = candidate
            fallback_applied = idx > 0
            break

    if chosen is None:
        return LlmRouteDecision(
            allowed=False,
            tier=tier,
            projected_daily_spend_usd=req.daily_spend_so_far_usd,
            blocked_reason="all_providers_circuit_open",
        )

    call_cost = estimate_call_cost(
        chosen,
        req.estimated_input_tokens,
        req.estimated_output_tokens,
        use_batch_api=req.use_batch_api,
    )
    projected = round(req.daily_spend_so_far_usd + call_cost, 6)
    if projected > req.daily_budget_usd:
        return LlmRouteDecision(
            allowed=False,
            tier=tier,
            selected_provider=chosen.provider,
            selected_model=chosen.model,
            estimated_call_cost_usd=call_cost,
            projected_daily_spend_usd=projected,
            budget_warning_80pct=True,
            fallback_applied=fallback_applied,
            blocked_reason="daily_llm_budget_exceeded",
        )

    return LlmRouteDecision(
        allowed=True,
        tier=tier,
        selected_provider=chosen.provider,
        selected_model=chosen.model,
        estimated_call_cost_usd=call_cost,
        projected_daily_spend_usd=projected,
        budget_warning_80pct=(projected / req.daily_budget_usd) >= 0.80,
        fallback_applied=fallback_applied,
    )
