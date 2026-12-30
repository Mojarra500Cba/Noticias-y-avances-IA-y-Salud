from __future__ import annotations

from fastapi.testclient import TestClient

from app.editorial_store import InMemoryEditorialStore, StoryTransitionRequest
from app.kill_switch import KillSwitchGuard
from app.main import app
from app.publishers import (
    PublishExecuteRequest,
    PublishStatus,
    ShadowPublisherEngine,
    TikTokAuditContext,
)
from app.schemas import EditorialState


def _prepare_approved_story(store: InMemoryEditorialStore, domain_filter: str = "ai_medicine"):
    story = next(
        s for s in store.list_stories() if s.domain.value == domain_filter and not s.blocked_reasons
    )
    return store.transition_story(
        story.story_id,
        StoryTransitionRequest(
            target_state=EditorialState.APPROVED_FOR_PUBLISH,
            actor="owner_editor",
        ),
    )


def test_kill_switch_blocks_all_6_platforms_with_zero_external_calls() -> None:
    store = InMemoryEditorialStore(initial_kill_switch=True, seed_samples=True)
    story = _prepare_approved_story(store)
    guard = KillSwitchGuard(
        redis_reader=store.get_kill_switch,
        postgres_reader=store.get_kill_switch,
        fail_closed=True,
    )
    engine = ShadowPublisherEngine(store=store, guard=guard)

    for platform in ("youtube", "instagram", "tiktok", "facebook", "x", "linkedin"):
        rec = engine.execute(
            PublishExecuteRequest(
                story_id=story.story_id,
                platform=platform,
                format="short_9_16" if platform != "x" else "thread",
                caption_text="Resumen científico verificado.",
                shadow_mode=True,
            )
        )
        assert rec.status == PublishStatus.BLOCKED_KILL_SWITCH
    assert engine.external_call_count == 0


def test_idempotency_reinjecting_5_times_creates_only_one_publication() -> None:
    store = InMemoryEditorialStore(initial_kill_switch=False, seed_samples=True)
    story = _prepare_approved_story(store)
    guard = KillSwitchGuard(redis_reader=lambda: False, postgres_reader=lambda: False)
    engine = ShadowPublisherEngine(store=store, guard=guard)

    req = PublishExecuteRequest(
        story_id=story.story_id,
        platform="youtube",
        format="short_9_16",
        version="v1",
        caption_text="Estudio clínico revisado por pares.",
        shadow_mode=True,
    )
    first = engine.execute(req)
    assert first.status == PublishStatus.SHADOW_PUBLISHED
    assert first.idempotency_replayed is False

    for _ in range(4):
        replayed = engine.execute(req)
        assert replayed.pub_id == first.pub_id
        assert replayed.idempotency_replayed is True

    assert len(engine.list_records()) == 1


def test_retry_vs_dlq_chaos_classification() -> None:
    store = InMemoryEditorialStore(initial_kill_switch=False, seed_samples=True)
    story = _prepare_approved_story(store)
    guard = KillSwitchGuard(redis_reader=lambda: False, postgres_reader=lambda: False)
    engine = ShadowPublisherEngine(store=store, guard=guard)

    # 429 transient -> retry with exponential backoff until max 3, then DLQ
    req_429 = PublishExecuteRequest(
        story_id=story.story_id,
        platform="instagram",
        format="reel_9_16",
        version="retry-test",
        caption_text="Reel de evidencia.",
        simulated_http_error=429,
    )
    r1 = engine.execute(req_429)
    r2 = engine.execute(req_429)
    r3 = engine.execute(req_429)
    r4 = engine.execute(req_429)
    assert r1.status == PublishStatus.RETRY_SCHEDULED and r1.next_retry_backoff_seconds == 60
    assert r2.status == PublishStatus.RETRY_SCHEDULED and r2.next_retry_backoff_seconds == 120
    assert r3.status == PublishStatus.RETRY_SCHEDULED and r3.next_retry_backoff_seconds == 240
    assert r4.status == PublishStatus.DLQ

    # 401 unauthorized -> immediate DLQ
    req_401 = PublishExecuteRequest(
        story_id=story.story_id,
        platform="facebook",
        format="page_post",
        version="auth-fail",
        caption_text="Post en página.",
        simulated_http_error=401,
    )
    r_auth = engine.execute(req_401)
    assert r_auth.status == PublishStatus.DLQ
    assert len(engine.list_dlq()) == 2


def test_platform_specific_2026_rules_and_x_link_pricing() -> None:
    store = InMemoryEditorialStore(initial_kill_switch=False, seed_samples=True)
    story = _prepare_approved_story(store)
    guard = KillSwitchGuard(redis_reader=lambda: False, postgres_reader=lambda: False)
    engine = ShadowPublisherEngine(store=store, guard=guard)

    # X pricing: $0.015 without link vs $0.20 with link
    x_no_link = engine.execute(
        PublishExecuteRequest(
            story_id=story.story_id,
            platform="x",
            format="thread",
            version="no-link",
            caption_text="Hilo sin enlace externo en el post principal.",
            contains_external_link=False,
        )
    )
    x_with_link = engine.execute(
        PublishExecuteRequest(
            story_id=story.story_id,
            platform="x",
            format="thread",
            version="with-link",
            caption_text="Post con enlace https://pubmed.ncbi.nlm.nih.gov/",
            contains_external_link=True,
        )
    )
    assert x_no_link.estimated_api_cost_usd == 0.015
    assert x_with_link.estimated_api_cost_usd == 0.20

    # TikTok unaudited direct post blocked; draft mode allowed with warning
    tt_direct = engine.execute(
        PublishExecuteRequest(
            story_id=story.story_id,
            platform="tiktok",
            format="video_9_16",
            version="tt-direct",
            caption_text="Video vertical.",
            tiktok_context=TikTokAuditContext(app_audited=False, use_draft_upload_mode=False),
        )
    )
    assert tt_direct.status == PublishStatus.DLQ
    assert "tiktok_unaudited" in (tt_direct.error_detail or "")

    tt_draft = engine.execute(
        PublishExecuteRequest(
            story_id=story.story_id,
            platform="tiktok",
            format="video_9_16",
            version="tt-draft",
            caption_text="Video vertical en borrador.",
            tiktok_context=TikTokAuditContext(app_audited=False, use_draft_upload_mode=True),
        )
    )
    assert tt_draft.status == PublishStatus.SHADOW_PUBLISHED

    # LinkedIn deprecated version 202601 rejected
    li_old = engine.execute(
        PublishExecuteRequest(
            story_id=story.story_id,
            platform="linkedin",
            format="post",
            version="li-old",
            caption_text="Análisis profesional.",
            linkedin_api_version="202601",
        )
    )
    assert li_old.status == PublishStatus.DLQ
    assert "linkedin_marketing_version_deprecated" in (li_old.error_detail or "")

    # FastAPI endpoint check (default Kill Switch active blocks safely)
    client = TestClient(app)
    resp = client.get("/v1/publish/dlq")
    assert resp.status_code == 200
