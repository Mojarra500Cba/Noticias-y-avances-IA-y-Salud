from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from app.analytics import AnalyticsEngine, MetricSnapshotInput
from app.crypto import OAuthTokenVault
from app.editorial_store import EditorialStory, StoryTransitionRequest
from app.kill_switch import KillSwitchGuard
from app.pg_store import PostgresRedisEditorialStore
from app.publishers import PublishExecuteRequest, PublishStatus, ShadowPublisherEngine
from app.schemas import (
    AccessType,
    CoiStatus,
    ConflictsOfInterest,
    Domain,
    EditorialState,
    EvidenceMetadata,
    PrimarySource,
    PublicationStatus,
    RiskLevel,
    SourceDates,
    SourceIdentifiers,
    StudyType,
)

RUN_INTEGRATION = os.getenv("RUN_PG_REDIS_INTEGRATION") == "1"


@pytest.mark.skipif(
    not RUN_INTEGRATION,
    reason="Set RUN_PG_REDIS_INTEGRATION=1 with live Postgres 16 + Redis 7 to execute",
)
def test_end_to_end_postgres_redis_persistence_constraints_and_vault(tmp_path: Path) -> None:
    db_url = os.environ["TEST_DATABASE_URL"]
    redis_url = os.environ["TEST_REDIS_URL"]
    vault = OAuthTokenVault(OAuthTokenVault.generate_key_base64())
    store = PostgresRedisEditorialStore(
        database_url=db_url,
        redis_url=redis_url,
        token_vault=vault,
    )
    try:
        # 1. Readiness probe passes against real Postgres 16 + Redis 7
        ready = store.check_readiness()
        assert ready["ready"] is True
        assert ready["postgres"] is True
        assert ready["redis"] is True

        # 2. Kill switch boots ACTIVE in both Postgres and Redis
        guard = KillSwitchGuard(
            redis_reader=store.get_kill_switch_redis,
            postgres_reader=store.get_kill_switch_postgres,
            fail_closed=True,
        )
        assert guard.check().active is True

        # 3. Create verified medical story and persist across stories + scientific_evidence
        now = datetime.now(timezone.utc)
        story_id = uuid4()
        story = EditorialStory(
            story_id=story_id,
            title="Integración real Postgres+Redis — Ensayo clínico IA",
            domain=Domain.AI_MEDICINE,
            editorial_state=EditorialState.PENDING_HUMAN_REVIEW,
            viral_potential_score=80,
            scientific_reliability_score=88,
            risk_level=RiskLevel.HIGH,
            mandatory_human_review=True,
            primary_source=PrimarySource(
                title="Primary clinical paper",
                publisher="NEJM AI",
                canonical_url=f"https://pubmed.ncbi.nlm.nih.gov/{story_id.int % 10_000_000}/",
                http_status=200,
                verified_at=now,
                access_type=AccessType.OPEN_ACCESS,
            ),
            identifiers=SourceIdentifiers(
                doi=f"10.1000/pg-it-{story_id.hex[:8]}",
                doi_verified_crossref=True,
                pmid="12345678",
                pmid_verified_pubmed=True,
            ),
            dates=SourceDates(event_date=now.date(), publication_date=now.date()),
            evidence_metadata=EvidenceMetadata(
                publication_status=PublicationStatus.PEER_REVIEWED,
                study_type=StudyType.RCT,
                methodology_summary="Ensayo clínico multicéntrico real.",
                sample_size_n=850,
                limitations=["Seguimiento a 12 meses."],
                conflicts_of_interest=ConflictsOfInterest(status=CoiStatus.DECLARED_NONE),
            ),
            draft_script="Guion de prueba para grabación con voz humana propia.",
            created_at=now,
            updated_at=now,
        )
        created = store.create_story(story)
        assert created.story_id == story_id

        # 4. Attach owner human voiceover
        with_vo = store.attach_voiceover(
            story_id=story_id,
            filename="mi_voz.wav",
            content=b"RIFF0000WAVEfmt ",
            mime_type="audio/wav",
            uploaded_by="owner",
            upload_dir=tmp_path,
        )
        assert with_vo.voiceover is not None
        assert with_vo.voiceover.eu_ai_act_synthetic_voice is False

        # 5. Approve with human editor & test Kill Switch blocking then Shadow Publish + idempotency
        approved = store.transition_story(
            story_id,
            StoryTransitionRequest(
                target_state=EditorialState.APPROVED_FOR_PUBLISH,
                actor="owner_editor",
            ),
        )
        assert approved.approved_by == "owner_editor"

        publisher = ShadowPublisherEngine(store=store, guard=guard)
        pub_req = PublishExecuteRequest(
            story_id=story_id,
            platform="youtube",
            format="short_9_16",
            version="it-v1",
            caption_text="Resumen clínico verificado.",
            shadow_mode=True,
        )
        # Blocked while Kill Switch ON
        blocked_rec = publisher.execute(pub_req)
        assert blocked_rec.status == PublishStatus.BLOCKED_KILL_SWITCH

        # Disable Kill Switch -> publishes in Shadow Mode and persists in PostgreSQL
        store.set_kill_switch(False, actor="owner_editor", source="integration_test")
        assert guard.check().active is False
        pub_rec = publisher.execute(pub_req)
        assert pub_rec.status == PublishStatus.SHADOW_PUBLISHED
        replayed = publisher.execute(pub_req)
        assert replayed.idempotency_replayed is True
        assert replayed.pub_id == pub_rec.pub_id

        # Re-enable Kill Switch
        store.set_kill_switch(True, actor="owner_editor", source="integration_test")
        assert guard.check().active is True

        # 6. Persist metric snapshot in Postgres (TikTok reach stays NULL)
        analytics = AnalyticsEngine(backing_store=store)
        snap = analytics.record_snapshot(
            MetricSnapshotInput(
                pub_id=pub_rec.pub_id,
                story_id=story_id,
                platform="tiktok",
                domain=Domain.AI_MEDICINE,
                format="video_9_16",
                snapshot_window="T+24h",
                reach=5000,
                views=3100,
                shares=95,
                followers_gained=22,
            )
        )
        assert snap.reach is None
        assert snap.views == 3100
        insights = analytics.build_insights()
        assert insights.total_snapshots >= 1
        assert insights.policy_mutations_allowed is False

        # 7. LLM usage ledger persisted in PostgreSQL
        store.record_llm_usage(
            agent_name="scientific_reviewer",
            provider="anthropic",
            model="claude-opus-5.6",
            input_tokens=10_000,
            cached_input_tokens=0,
            output_tokens=2_000,
            estimated_cost_usd=0.08,
        )
        assert store.get_daily_llm_spend_usd() >= 0.08

        # 8. Encrypted OAuth token vault roundtrip in PostgreSQL
        store.store_oauth_token(
            platform="youtube",
            account_ref="owner_channel",
            access_token="secret-yt-access",
            refresh_token="secret-yt-refresh",
            scopes=["youtube.upload"],
        )
        loaded_tok = store.load_oauth_token("youtube")
        assert loaded_tok is not None
        assert loaded_tok["access_token"] == "secret-yt-access"
        assert loaded_tok["refresh_token"] == "secret-yt-refresh"

        # 9. Verify PostgreSQL append-only immutability trigger on audit_events
        with psycopg.connect(db_url) as raw_conn:
            with raw_conn.cursor() as cur:
                with pytest.raises(psycopg.errors.RaiseException):
                    cur.execute("DELETE FROM audit_events")
            raw_conn.rollback()

            # 10. Verify SQL CHECK constraint rejects approving low-reliability story directly
            with raw_conn.cursor() as cur:
                with pytest.raises(psycopg.errors.CheckViolation):
                    cur.execute(
                        """
                        INSERT INTO stories (
                            source_id, domain, editorial_state, title, canonical_url,
                            viral_potential_score, scientific_reliability_score,
                            risk_level, dedup_hash
                        ) VALUES (
                            'sql_test', 'medicine_health', 'approved_for_publish',
                            'Viral fake', 'https://example.org/sql-fake',
                            100, 20, 'HIGH', 'sql_fake_hash'
                        )
                        """
                    )
            raw_conn.rollback()
    finally:
        store.close()
