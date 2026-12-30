from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient

from app.analytics import AnalyticsEngine, MetricSnapshotInput
from app.llm_router import LlmRouteRequest, route_llm_call
from app.main import app
from app.schemas import Domain


def test_analytics_preserves_null_for_unavailable_platform_metrics() -> None:
    engine = AnalyticsEngine()

    # TikTok API does not expose official reach or retention_pct -> MUST stay None, never 0
    tt_snap = engine.record_snapshot(
        MetricSnapshotInput(
            pub_id=uuid4(),
            story_id=uuid4(),
            platform="tiktok",
            domain=Domain.AI_MEDICINE,
            format="video_9_16",
            snapshot_window="T+24h",
            reach=9999,  # Should be nulled because official TikTok API lacks reach
            views=4200,
            retention_pct=55.0,
            avg_watch_seconds=21.4,
            shares=110,
            comments=24,
            followers_gained=38,
        )
    )
    assert tt_snap.reach is None
    assert tt_snap.retention_pct is None
    assert tt_snap.views == 4200
    assert tt_snap.availability["reach"] is False

    # Manual CSV import from Creator Studio IS allowed to store retention_pct
    csv_snap = engine.record_snapshot(
        MetricSnapshotInput(
            pub_id=uuid4(),
            story_id=uuid4(),
            platform="tiktok",
            domain=Domain.AI_MEDICINE,
            format="video_9_16",
            snapshot_window="manual_csv",
            views=5000,
            retention_pct=62.5,
            followers_gained=45,
        )
    )
    assert csv_snap.retention_pct == 62.5

    # YouTube retains full official retention and reach
    yt_snap = engine.record_snapshot(
        MetricSnapshotInput(
            pub_id=uuid4(),
            story_id=uuid4(),
            platform="youtube",
            domain=Domain.AI_TECH,
            format="short_9_16",
            snapshot_window="T+24h",
            reach=12000,
            views=8900,
            retention_pct=71.2,
            avg_watch_seconds=34.0,
            shares=190,
            saves=50,  # Nulled: YT API lacks direct saves metric
            comments=41,
            followers_gained=82,
        )
    )
    assert yt_snap.reach == 12000
    assert yt_snap.retention_pct == 71.2
    assert yt_snap.saves is None

    insights = engine.build_insights()
    assert insights.total_snapshots == 3
    assert insights.guardrails_enforced is True
    assert insights.policy_mutations_allowed is False
    assert insights.by_format[0].key == "short_9_16"


def test_llm_router_tiers_failover_and_budget_guardrails() -> None:
    # Tier 3 scientific review defaults to Anthropic Opus 5.6
    d1 = route_llm_call(
        LlmRouteRequest(
            task="scientific_review",
            estimated_input_tokens=12_000,
            estimated_output_tokens=2_000,
            daily_spend_so_far_usd=1.0,
            daily_budget_usd=10.0,
        )
    )
    assert d1.allowed is True
    assert d1.tier == "tier_3"
    assert d1.selected_provider == "anthropic"
    assert d1.fallback_applied is False

    # Circuit breaker trips on Anthropic -> automatic failover to Gemini 4 Carbon
    d2 = route_llm_call(
        LlmRouteRequest(
            task="scientific_review",
            estimated_input_tokens=12_000,
            estimated_output_tokens=2_000,
            unhealthy_providers=["anthropic"],
        )
    )
    assert d2.allowed is True
    assert d2.selected_provider == "gemini"
    assert d2.fallback_applied is True

    # 80% warning vs 100% hard stop
    d_warn = route_llm_call(
        LlmRouteRequest(
            task="triage",
            estimated_input_tokens=3_000,
            estimated_output_tokens=500,
            daily_spend_so_far_usd=8.5,
            daily_budget_usd=10.0,
        )
    )
    assert d_warn.allowed is True
    assert d_warn.budget_warning_80pct is True

    d_stop = route_llm_call(
        LlmRouteRequest(
            task="scientific_review",
            estimated_input_tokens=100_000,
            estimated_output_tokens=20_000,
            daily_spend_so_far_usd=9.9,
            daily_budget_usd=10.0,
        )
    )
    assert d_stop.allowed is False
    assert d_stop.blocked_reason == "daily_llm_budget_exceeded"

    # API smoke test for /v1/llm/route and /v1/analytics/insights
    client = TestClient(app)
    r_route = client.post(
        "/v1/llm/route",
        json={
            "task": "fact_check",
            "estimated_input_tokens": 10000,
            "estimated_output_tokens": 2000,
        },
    )
    assert r_route.status_code == 200
    assert r_route.json()["tier"] == "tier_3"

    r_ins = client.get("/v1/analytics/insights")
    assert r_ins.status_code == 200
    assert r_ins.json()["policy_mutations_allowed"] is False
