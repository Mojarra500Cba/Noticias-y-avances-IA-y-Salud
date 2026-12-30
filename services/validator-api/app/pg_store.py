from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from uuid import UUID, uuid4

import psycopg
import redis
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.analytics import (
    PLATFORM_METRIC_AVAILABILITY,
    MetricSnapshotInput,
    NormalizedMetricSnapshot,
)
from app.crypto import EncryptedTokenBundle, OAuthTokenVault
from app.editorial_store import (
    ALLOWED_AUDIO_EXTENSIONS,
    MAX_VOICEOVER_BYTES,
    AuditEventRecord,
    EditorialPolicyError,
    EditorialStory,
    PolicyUpdateRequest,
    StoryTransitionRequest,
    VoiceoverRecord,
)
from app.publishers import PublishRecord, PublishStatus
from app.schemas import (
    MEDICAL_DOMAINS,
    AccessType,
    ClaimAudit,
    ConflictsOfInterest,
    Domain,
    EditorialState,
    EvidenceMetadata,
    KeyResult,
    PrimarySource,
    PublicationStatus,
    PublishingPolicySnapshot,
    RiskLevel,
    SourceDates,
    SourceIdentifiers,
    StudyType,
)
from app.storage_r2 import CloudflareR2Storage
from app.voice import VoiceEstimateRequest, estimate_teleprompter_script

REDIS_KILL_SWITCH_KEY = "newsroom:kill_switch"


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PostgresRedisEditorialStore:
    """Production persistence layer backed by PostgreSQL 16 + pgvector and Redis 7."""

    def __init__(
        self,
        *,
        database_url: str,
        redis_url: str,
        r2_storage: Optional[CloudflareR2Storage] = None,
        token_vault: Optional[OAuthTokenVault] = None,
        min_pool_size: int = 1,
        max_pool_size: int = 10,
    ) -> None:
        self._pool = ConnectionPool(
            conninfo=database_url,
            min_size=min_pool_size,
            max_size=max_pool_size,
            kwargs={"row_factory": dict_row},
            open=True,
        )
        self._redis = redis.Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        self._r2 = r2_storage or CloudflareR2Storage()
        self._vault = token_vault
        # Sync Redis kill switch from PostgreSQL authoritative default at boot (fail-closed)
        try:
            pg_ks = self.get_kill_switch_postgres()
            self._redis.set(REDIS_KILL_SWITCH_KEY, "1" if pg_ks else "0")
        except Exception:
            pass

    def close(self) -> None:
        self._pool.close()
        self._redis.close()

    def check_readiness(self) -> dict[str, object]:
        pg_ok = False
        redis_ok = False
        errors: list[str] = []
        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 AS ok")
                    row = cur.fetchone()
                    pg_ok = bool(row and row["ok"] == 1)
        except Exception as exc:
            errors.append(f"postgres:{type(exc).__name__}")
        try:
            redis_ok = bool(self._redis.ping())
        except Exception as exc:
            errors.append(f"redis:{type(exc).__name__}")
        return {
            "ready": pg_ok and redis_ok,
            "backend": "postgres_redis",
            "postgres": pg_ok,
            "redis": redis_ok,
            "r2_configured": self._r2.is_configured,
            "errors": errors,
        }

    # --- Kill Switch (dual-backend fail-closed) ---

    def get_kill_switch_redis(self) -> Optional[bool]:
        val = self._redis.get(REDIS_KILL_SWITCH_KEY)
        if val is None:
            return None
        return str(val).strip() in {"1", "true", "True"}

    def get_kill_switch_postgres(self) -> bool:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT global_auto_publish_kill_switch FROM publishing_policies WHERE id = 1"
                )
                row = cur.fetchone()
                if not row:
                    return True
                return bool(row["global_auto_publish_kill_switch"])

    def get_kill_switch(self) -> bool:
        return self.get_kill_switch_postgres()

    @property
    def policy(self) -> PublishingPolicySnapshot:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT global_auto_publish_kill_switch,
                           tech_auto_publish_enabled,
                           medical_auto_publish_enabled,
                           min_reliability_hard_block,
                           min_reliability_tech_auto,
                           min_reliability_medical,
                           min_viral_threshold
                    FROM publishing_policies
                    WHERE id = 1
                    """
                )
                row = cur.fetchone()
                if not row:
                    return PublishingPolicySnapshot()
                return PublishingPolicySnapshot(**row)

    def _insert_audit(
        self,
        cur: psycopg.Cursor[Any],
        *,
        actor: str,
        action: str,
        entity_type: str,
        entity_id: str,
        detail: dict[str, object],
    ) -> None:
        cur.execute(
            """
            INSERT INTO audit_events (trace_id, actor, action, entity_type, entity_id, payload_json)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (uuid4(), actor, action, entity_type, entity_id, Jsonb(detail)),
        )

    def _record_audit(
        self,
        *,
        actor: str,
        action: str,
        entity_type: str,
        entity_id: str,
        detail: Optional[dict[str, object]] = None,
    ) -> None:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                self._insert_audit(
                    cur,
                    actor=actor,
                    action=action,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    detail=detail or {},
                )
            conn.commit()

    def set_kill_switch(self, active: bool, actor: str, source: str = "panel") -> dict[str, object]:
        # Enable in Redis FIRST for sub-millisecond halt; disable in Postgres FIRST for safety
        if active:
            self._redis.set(REDIS_KILL_SWITCH_KEY, "1")
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE publishing_policies
                    SET global_auto_publish_kill_switch = %s, updated_by = %s
                    WHERE id = 1
                    """,
                    (active, actor),
                )
                self._insert_audit(
                    cur,
                    actor=actor,
                    action="kill_switch_enabled" if active else "kill_switch_disabled",
                    entity_type="publishing_policies",
                    entity_id="1",
                    detail={"source": source, "active": active},
                )
            conn.commit()
        if not active:
            self._redis.set(REDIS_KILL_SWITCH_KEY, "0")
        return self.policy.model_dump()

    def update_policy(self, req: PolicyUpdateRequest) -> PublishingPolicySnapshot:
        updates = req.model_dump(exclude_none=True, exclude={"actor"})
        if not updates:
            return self.policy
        allowed_cols = {
            "global_auto_publish_kill_switch",
            "tech_auto_publish_enabled",
            "medical_auto_publish_enabled",
            "min_reliability_tech_auto",
            "min_reliability_medical",
            "min_viral_threshold",
        }
        filtered = {k: v for k, v in updates.items() if k in allowed_cols}
        if not filtered:
            return self.policy

        if filtered.get("global_auto_publish_kill_switch") is True:
            self._redis.set(REDIS_KILL_SWITCH_KEY, "1")

        set_clauses = [f"{col} = %s" for col in filtered]
        set_clauses.append("updated_by = %s")
        values = list(filtered.values()) + [req.actor]

        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"UPDATE publishing_policies SET {', '.join(set_clauses)} WHERE id = 1",
                    values,
                )
                self._insert_audit(
                    cur,
                    actor=req.actor,
                    action="policy_updated",
                    entity_type="publishing_policies",
                    entity_id="1",
                    detail=filtered,
                )
            conn.commit()

        if filtered.get("global_auto_publish_kill_switch") is False:
            self._redis.set(REDIS_KILL_SWITCH_KEY, "0")
        return self.policy

    # --- Stories & Scientific Evidence ---

    def _row_to_story(self, row: dict[str, Any]) -> EditorialStory:
        results_raw = row.get("results_json") or []
        coi_raw = row.get("coi_json") or {}
        claims_raw = row.get("claims_audit_json") or []
        vo_raw = row.get("voiceover_json")
        return EditorialStory(
            story_id=row["story_id"],
            title=row["title"],
            domain=Domain(row["domain"]),
            editorial_state=EditorialState(row["editorial_state"]),
            viral_potential_score=int(row["viral_potential_score"] or 0),
            scientific_reliability_score=int(row["scientific_reliability_score"] or 0),
            risk_level=RiskLevel(row["risk_level"]),
            mandatory_human_review=bool(row["mandatory_human_review"]),
            required_labels=list(row.get("required_labels_json") or []),
            blocked_reasons=list(row.get("blocked_reasons_json") or []),
            primary_source=PrimarySource(
                title=row.get("primary_source_title") or row["title"],
                publisher=row.get("primary_source_publisher") or "Desconocido",
                canonical_url=row.get("primary_url") or row["canonical_url"],
                http_status=row.get("primary_http_status"),
                verified_at=row.get("verified_at"),
                content_sha256=row.get("content_sha256"),
                access_type=AccessType(row.get("access_type") or "open_access"),
            ),
            identifiers=SourceIdentifiers(
                doi=row.get("doi"),
                doi_verified_crossref=row.get("doi_verified_crossref"),
                pmid=row.get("pmid"),
                pmid_verified_pubmed=row.get("pmid_verified_pubmed"),
                nct_id=row.get("nct_id"),
                arxiv_id=row.get("arxiv_id"),
                regulatory_ref=row.get("regulatory_ref"),
            ),
            dates=SourceDates(
                event_date=row.get("event_date"),
                publication_date=row.get("publication_date"),
            ),
            evidence_metadata=EvidenceMetadata(
                publication_status=PublicationStatus(
                    row.get("publication_status") or "corporate_whitepaper"
                ),
                study_type=StudyType(row.get("study_type") or "unknown"),
                methodology_summary=row.get("methodology_summary") or "Sin resumen.",
                sample_size_n=row.get("sample_size_n"),
                sample_size_note=row.get("sample_size_note"),
                key_results=[KeyResult(**kr) for kr in results_raw],
                limitations=list(row.get("limitations_json") or []),
                conflicts_of_interest=ConflictsOfInterest(**coi_raw)
                if coi_raw
                else ConflictsOfInterest(),
            ),
            claims_audit=[ClaimAudit(**c) for c in claims_raw],
            draft_script=row.get("draft_script") or "",
            social_copy_summary=dict(row.get("social_copy_summary_json") or {}),
            voiceover=VoiceoverRecord(**vo_raw) if vo_raw else None,
            approved_by=row.get("approved_by"),
            approved_at=row.get("approved_at"),
            rejection_reason=row.get("rejection_reason"),
            is_sample=bool(row.get("is_sample", False)),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def create_story(
        self, story: EditorialStory, actor: str = "editorial_pipeline"
    ) -> EditorialStory:
        dedup_hash = hashlib.sha256(
            f"{story.primary_source.canonical_url}|{story.title}".encode("utf-8")
        ).hexdigest()
        meta = story.evidence_metadata
        ids = story.identifiers
        src = story.primary_source

        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO stories (
                        story_id, source_id, domain, editorial_state, title, canonical_url,
                        event_date, publication_date, viral_potential_score,
                        scientific_reliability_score, risk_level, mandatory_human_review,
                        dedup_hash, rejection_reason, approved_by, approved_at,
                        draft_script, social_copy_summary_json, required_labels_json,
                        blocked_reasons_json, voiceover_json, is_sample
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s
                    )
                    """,
                    (
                        story.story_id,
                        "editorial_api",
                        story.domain.value,
                        story.editorial_state.value,
                        story.title,
                        str(src.canonical_url),
                        story.dates.event_date,
                        story.dates.publication_date,
                        story.viral_potential_score,
                        story.scientific_reliability_score,
                        story.risk_level.value,
                        story.mandatory_human_review,
                        dedup_hash,
                        story.rejection_reason,
                        story.approved_by,
                        story.approved_at,
                        story.draft_script,
                        Jsonb(story.social_copy_summary),
                        Jsonb(story.required_labels),
                        Jsonb(story.blocked_reasons),
                        Jsonb(story.voiceover.model_dump(mode="json")) if story.voiceover else None,
                        story.is_sample,
                    ),
                )
                cur.execute(
                    """
                    INSERT INTO scientific_evidence (
                        story_id, primary_source_title, primary_source_publisher, primary_url,
                        primary_http_status, content_sha256, access_type,
                        doi, doi_verified_crossref, pmid, pmid_verified_pubmed,
                        nct_id, arxiv_id, regulatory_ref,
                        publication_status, study_type, methodology_summary,
                        sample_size_n, sample_size_note,
                        results_json, limitations_json, coi_json, claims_audit_json,
                        gate_passed, blocked_reasons_json, verified_at
                    ) VALUES (
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s,
                        %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s
                    )
                    """,
                    (
                        story.story_id,
                        src.title,
                        src.publisher,
                        str(src.canonical_url),
                        src.http_status,
                        src.content_sha256,
                        src.access_type.value,
                        ids.doi,
                        ids.doi_verified_crossref,
                        ids.pmid,
                        ids.pmid_verified_pubmed,
                        ids.nct_id,
                        ids.arxiv_id,
                        ids.regulatory_ref,
                        meta.publication_status.value,
                        meta.study_type.value,
                        meta.methodology_summary,
                        meta.sample_size_n,
                        meta.sample_size_note,
                        Jsonb([kr.model_dump(mode="json") for kr in meta.key_results]),
                        Jsonb(meta.limitations),
                        Jsonb(meta.conflicts_of_interest.model_dump(mode="json")),
                        Jsonb([c.model_dump(mode="json") for c in story.claims_audit]),
                        not bool(story.blocked_reasons),
                        Jsonb(story.blocked_reasons),
                        src.verified_at or _now(),
                    ),
                )
                self._insert_audit(
                    cur,
                    actor=actor,
                    action="story_created",
                    entity_type="stories",
                    entity_id=str(story.story_id),
                    detail={
                        "state": story.editorial_state.value,
                        "risk_level": story.risk_level.value,
                    },
                )
            conn.commit()
        return self.get_story(story.story_id)

    def list_stories(
        self,
        *,
        state: Optional[EditorialState] = None,
        domain: Optional[Domain] = None,
    ) -> list[EditorialStory]:
        clauses: list[str] = []
        params: list[Any] = []
        if state is not None:
            clauses.append("s.editorial_state = %s")
            params.append(state.value)
        if domain is not None:
            clauses.append("s.domain = %s")
            params.append(domain.value)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT s.*, e.primary_source_title, e.primary_source_publisher, e.primary_url,
                   e.primary_http_status, e.content_sha256, e.access_type,
                   e.doi, e.doi_verified_crossref, e.pmid, e.pmid_verified_pubmed,
                   e.nct_id, e.arxiv_id, e.regulatory_ref, e.publication_status,
                   e.study_type, e.methodology_summary, e.sample_size_n, e.sample_size_note,
                   e.results_json, e.limitations_json, e.coi_json, e.claims_audit_json,
                   e.verified_at
            FROM stories s
            LEFT JOIN LATERAL (
                SELECT * FROM scientific_evidence se
                WHERE se.story_id = s.story_id
                ORDER BY se.verified_at DESC LIMIT 1
            ) e ON TRUE
            {where_sql}
            ORDER BY s.updated_at DESC
        """
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return [self._row_to_story(r) for r in cur.fetchall()]

    def get_story(self, story_id: UUID) -> EditorialStory:
        sql = """
            SELECT s.*, e.primary_source_title, e.primary_source_publisher, e.primary_url,
                   e.primary_http_status, e.content_sha256, e.access_type,
                   e.doi, e.doi_verified_crossref, e.pmid, e.pmid_verified_pubmed,
                   e.nct_id, e.arxiv_id, e.regulatory_ref, e.publication_status,
                   e.study_type, e.methodology_summary, e.sample_size_n, e.sample_size_note,
                   e.results_json, e.limitations_json, e.coi_json, e.claims_audit_json,
                   e.verified_at
            FROM stories s
            LEFT JOIN LATERAL (
                SELECT * FROM scientific_evidence se
                WHERE se.story_id = s.story_id
                ORDER BY se.verified_at DESC LIMIT 1
            ) e ON TRUE
            WHERE s.story_id = %s
        """
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (story_id,))
                row = cur.fetchone()
                if not row:
                    raise KeyError(str(story_id))
                return self._row_to_story(row)

    def transition_story(self, story_id: UUID, req: StoryTransitionRequest) -> EditorialStory:
        story = self.get_story(story_id)
        target = req.target_state
        pol = self.policy

        allowed = {
            EditorialState.DRAFT_GENERATED,
            EditorialState.PENDING_HUMAN_REVIEW,
            EditorialState.APPROVED_FOR_PUBLISH,
            EditorialState.REJECTED_EDITORIAL,
            EditorialState.DISCARDED,
        }
        if target not in allowed:
            raise EditorialPolicyError(f"unsupported_editorial_transition:{target.value}")

        if target == EditorialState.APPROVED_FOR_PUBLISH:
            if story.scientific_reliability_score < pol.min_reliability_hard_block:
                raise EditorialPolicyError("cannot_approve_low_reliability_below_hard_block")
            if story.blocked_reasons:
                raise EditorialPolicyError("cannot_approve_story_with_hard_blocks")
            if (
                story.domain in MEDICAL_DOMAINS
                and story.risk_level in {RiskLevel.MEDIUM, RiskLevel.HIGH}
                and not req.actor.strip()
            ):
                raise EditorialPolicyError("human_approver_required_for_medical_risk")

        approved_by = (
            req.actor.strip()
            if target == EditorialState.APPROVED_FOR_PUBLISH
            else story.approved_by
        )
        approved_at = _now() if target == EditorialState.APPROVED_FOR_PUBLISH else story.approved_at
        rejection_reason = (
            req.reason or "rejected_in_panel"
            if target in {EditorialState.REJECTED_EDITORIAL, EditorialState.DISCARDED}
            else None
        )

        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE stories
                    SET editorial_state = %s,
                        approved_by = %s,
                        approved_at = %s,
                        rejection_reason = %s
                    WHERE story_id = %s
                    """,
                    (target.value, approved_by, approved_at, rejection_reason, story_id),
                )
                self._insert_audit(
                    cur,
                    actor=req.actor.strip(),
                    action="story_transitioned",
                    entity_type="stories",
                    entity_id=str(story_id),
                    detail={
                        "from": story.editorial_state.value,
                        "to": target.value,
                        "reason": req.reason,
                    },
                )
            conn.commit()
        return self.get_story(story_id)

    def attach_voiceover(
        self,
        *,
        story_id: UUID,
        filename: str,
        content: bytes,
        mime_type: str,
        uploaded_by: str,
        upload_dir: Path,
    ) -> EditorialStory:
        _ = self.get_story(story_id)
        if len(content) == 0:
            raise EditorialPolicyError("empty_audio_file")
        if len(content) > MAX_VOICEOVER_BYTES:
            raise EditorialPolicyError("voiceover_exceeds_25mb_limit")
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_AUDIO_EXTENSIONS:
            raise EditorialPolicyError(f"unsupported_audio_extension:{ext or 'none'}")

        upload_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(content).hexdigest()
        safe_name = f"{story_id}_{digest[:12]}{ext}"
        dest = (upload_dir / safe_name).resolve()
        if upload_dir.resolve() not in dest.parents:
            raise EditorialPolicyError("invalid_upload_destination")
        dest.write_bytes(content)

        # Optional upload to Cloudflare R2 if configured (dry-run otherwise)
        r2_key = f"voiceovers/{story_id}/{safe_name}"
        r2_receipt = self._r2.put_bytes(
            object_key=r2_key,
            data=content,
            content_type=mime_type or "audio/wav",
            metadata={"eu-ai-act-synthetic-voice": "false", "uploaded-by": uploaded_by},
        )

        record = VoiceoverRecord(
            filename=Path(filename).name,
            stored_path=r2_receipt.object_key if r2_receipt.uploaded else str(dest),
            mime_type=mime_type or "audio/wav",
            size_bytes=len(content),
            sha256=digest,
            uploaded_by=uploaded_by,
            uploaded_at=_now(),
            eu_ai_act_synthetic_voice=False,
        )
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE stories SET voiceover_json = %s WHERE story_id = %s",
                    (Jsonb(record.model_dump(mode="json")), story_id),
                )
                self._insert_audit(
                    cur,
                    actor=uploaded_by,
                    action="voiceover_uploaded",
                    entity_type="stories",
                    entity_id=str(story_id),
                    detail={
                        "filename": record.filename,
                        "size_bytes": record.size_bytes,
                        "sha256": digest,
                        "r2_uploaded": r2_receipt.uploaded,
                        "eu_ai_act_synthetic_voice": False,
                    },
                )
            conn.commit()
        return self.get_story(story_id)

    def build_teleprompter_view(self, story_id: UUID) -> dict[str, object]:
        story = self.get_story(story_id)
        estimate = estimate_teleprompter_script(
            VoiceEstimateRequest(script_text=story.draft_script or story.title)
        )
        return estimate.model_dump()

    @property
    def audit_events(self) -> list[AuditEventRecord]:
        return self.list_audit_events(limit=50)

    def list_audit_events(self, limit: int = 50) -> list[AuditEventRecord]:
        bounded = max(1, min(limit, 200))
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT event_id, actor, action, entity_type, entity_id,
                           payload_json, created_at
                    FROM audit_events
                    ORDER BY event_id DESC
                    LIMIT %s
                    """,
                    (bounded,),
                )
                return [
                    AuditEventRecord(
                        event_id=r["event_id"],
                        actor=r["actor"],
                        action=r["action"],
                        entity_type=r["entity_type"],
                        entity_id=str(r["entity_id"] or ""),
                        detail=dict(r["payload_json"] or {}),
                        created_at=r["created_at"],
                    )
                    for r in cur.fetchall()
                ]

    # --- Publications & Redis Distributed Idempotency Lock ---

    def acquire_publish_lock(self, idempotency_key: str, ttl_seconds: int = 30) -> bool:
        return bool(
            self._redis.set(f"newsroom:publock:{idempotency_key}", "1", nx=True, ex=ttl_seconds)
        )

    def release_publish_lock(self, idempotency_key: str) -> None:
        self._redis.delete(f"newsroom:publock:{idempotency_key}")

    def get_publication_by_key(self, idempotency_key: str) -> Optional[PublishRecord]:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM publications WHERE idempotency_key = %s",
                    (idempotency_key,),
                )
                row = cur.fetchone()
                return self._row_to_pub(row) if row else None

    def save_publication(self, rec: PublishRecord, caption_text: str) -> PublishRecord:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO publications (
                        pub_id, story_id, platform, format, idempotency_key,
                        caption_text, external_post_id, external_url, status,
                        retry_count, shadow_mode, estimated_api_cost_usd,
                        validation_warnings_json, next_retry_backoff_seconds,
                        error_detail, published_at
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s,
                        %s, %s
                    )
                    ON CONFLICT (idempotency_key) DO UPDATE SET
                        status = EXCLUDED.status,
                        retry_count = EXCLUDED.retry_count,
                        next_retry_backoff_seconds = EXCLUDED.next_retry_backoff_seconds,
                        error_detail = EXCLUDED.error_detail,
                        external_post_id = COALESCE(
                            EXCLUDED.external_post_id, publications.external_post_id
                        ),
                        external_url = COALESCE(EXCLUDED.external_url, publications.external_url)
                    """,
                    (
                        rec.pub_id,
                        rec.story_id,
                        rec.platform,
                        rec.format,
                        rec.idempotency_key,
                        caption_text,
                        rec.external_post_id,
                        rec.external_url,
                        rec.status.value,
                        rec.retry_count,
                        rec.shadow_mode,
                        rec.estimated_api_cost_usd,
                        Jsonb(rec.validation_warnings),
                        rec.next_retry_backoff_seconds,
                        rec.error_detail,
                        _now()
                        if rec.status in {PublishStatus.SHADOW_PUBLISHED, PublishStatus.PUBLISHED}
                        else None,
                    ),
                )
            conn.commit()
        return rec

    def _row_to_pub(self, row: dict[str, Any]) -> PublishRecord:
        return PublishRecord(
            pub_id=row["pub_id"],
            story_id=row["story_id"],
            platform=row["platform"],
            format=row["format"],
            idempotency_key=row["idempotency_key"],
            status=PublishStatus(row["status"]),
            shadow_mode=bool(row.get("shadow_mode", True)),
            external_post_id=row.get("external_post_id"),
            external_url=row.get("external_url"),
            estimated_api_cost_usd=float(row.get("estimated_api_cost_usd") or 0.0),
            retry_count=int(row.get("retry_count") or 0),
            next_retry_backoff_seconds=row.get("next_retry_backoff_seconds"),
            validation_warnings=list(row.get("validation_warnings_json") or []),
            error_detail=row.get("error_detail"),
            verified_post_exists=row["status"] in {"shadow_published", "published"},
            created_at=row["created_at"],
        )

    def list_publications(self, *, dlq_only: bool = False) -> list[PublishRecord]:
        where = "WHERE status = 'dlq'" if dlq_only else ""
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT * FROM publications {where} ORDER BY created_at DESC LIMIT 200"
                )
                return [self._row_to_pub(r) for r in cur.fetchall()]

    # --- Analytics Snapshots (NULL-preserving) ---

    def save_metric_snapshot(self, inp: MetricSnapshotInput) -> NormalizedMetricSnapshot:
        avail = dict(PLATFORM_METRIC_AVAILABILITY[inp.platform])
        data = inp.model_dump()
        if inp.snapshot_window != "manual_csv":
            for metric_name, is_avail in avail.items():
                if not is_avail:
                    data[metric_name] = None
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO metric_snapshots (
                        pub_id, story_id, platform, domain, format, snapshot_window,
                        reach, views, retention_pct, avg_watch_seconds,
                        shares, saves, comments, followers_gained, availability_json
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s, %s
                    )
                    ON CONFLICT (pub_id, snapshot_window) DO UPDATE SET
                        reach = EXCLUDED.reach,
                        views = EXCLUDED.views,
                        retention_pct = EXCLUDED.retention_pct,
                        avg_watch_seconds = EXCLUDED.avg_watch_seconds,
                        shares = EXCLUDED.shares,
                        saves = EXCLUDED.saves,
                        comments = EXCLUDED.comments,
                        followers_gained = EXCLUDED.followers_gained,
                        availability_json = EXCLUDED.availability_json,
                        captured_at = NOW()
                    RETURNING captured_at
                    """,
                    (
                        data["pub_id"],
                        data["story_id"],
                        data["platform"],
                        data["domain"].value
                        if isinstance(data["domain"], Domain)
                        else data["domain"],
                        data["format"],
                        data["snapshot_window"],
                        data["reach"],
                        data["views"],
                        data["retention_pct"],
                        data["avg_watch_seconds"],
                        data["shares"],
                        data["saves"],
                        data["comments"],
                        data["followers_gained"],
                        Jsonb(avail),
                    ),
                )
                row = cur.fetchone()
            conn.commit()
        return NormalizedMetricSnapshot(
            **data,
            availability=avail,
            captured_at=row["captured_at"] if row else _now(),
        )

    def list_metric_snapshots(self) -> list[NormalizedMetricSnapshot]:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM metric_snapshots ORDER BY captured_at DESC LIMIT 500")
                out: list[NormalizedMetricSnapshot] = []
                for r in cur.fetchall():
                    out.append(
                        NormalizedMetricSnapshot(
                            pub_id=r["pub_id"],
                            story_id=r["story_id"],
                            platform=r["platform"],
                            domain=Domain(r["domain"]),
                            format=r["format"],
                            snapshot_window=r["snapshot_window"],
                            reach=r["reach"],
                            views=r["views"],
                            retention_pct=float(r["retention_pct"])
                            if r["retention_pct"] is not None
                            else None,
                            avg_watch_seconds=float(r["avg_watch_seconds"])
                            if r["avg_watch_seconds"] is not None
                            else None,
                            shares=r["shares"],
                            saves=r["saves"],
                            comments=r["comments"],
                            followers_gained=r["followers_gained"],
                            availability=dict(r.get("availability_json") or {}),
                            captured_at=r["captured_at"],
                        )
                    )
                return out

    # --- LLM Daily Spend Ledger ---

    def record_llm_usage(
        self,
        *,
        agent_name: str,
        provider: str,
        model: str,
        input_tokens: int,
        cached_input_tokens: int,
        output_tokens: int,
        estimated_cost_usd: float,
    ) -> None:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO llm_usage_ledger (
                        trace_id, agent_name, provider, model,
                        input_tokens, cached_input_tokens, output_tokens, estimated_cost_usd
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        uuid4(),
                        agent_name,
                        provider,
                        model,
                        input_tokens,
                        cached_input_tokens,
                        output_tokens,
                        estimated_cost_usd,
                    ),
                )
            conn.commit()

    def get_daily_llm_spend_usd(self) -> float:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COALESCE(SUM(estimated_cost_usd), 0) AS total
                    FROM llm_usage_ledger
                    WHERE created_at >= date_trunc('day', NOW() AT TIME ZONE 'UTC')
                    """
                )
                row = cur.fetchone()
                return float(row["total"]) if row else 0.0

    # --- Encrypted OAuth Token Vault in PostgreSQL ---

    def store_oauth_token(
        self,
        *,
        platform: str,
        account_ref: str,
        access_token: str,
        refresh_token: Optional[str] = None,
        scopes: Optional[list[str]] = None,
        expires_at: Optional[datetime] = None,
    ) -> None:
        if self._vault is None:
            raise EditorialPolicyError("oauth_token_vault_not_configured")
        bundle = self._vault.encrypt_pair(
            platform=platform,
            account_ref=account_ref,
            access_token=access_token,
            refresh_token=refresh_token,
        )
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO oauth_tokens (
                        platform, account_ref, access_token_ciphertext,
                        refresh_token_ciphertext, nonce, scopes, expires_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (platform) DO UPDATE SET
                        account_ref = EXCLUDED.account_ref,
                        access_token_ciphertext = EXCLUDED.access_token_ciphertext,
                        refresh_token_ciphertext = EXCLUDED.refresh_token_ciphertext,
                        nonce = EXCLUDED.nonce,
                        scopes = EXCLUDED.scopes,
                        expires_at = EXCLUDED.expires_at,
                        rotated_at = NOW(),
                        updated_at = NOW()
                    """,
                    (
                        platform,
                        account_ref,
                        bundle.access_token_ciphertext,
                        bundle.refresh_token_ciphertext,
                        bundle.nonce,
                        scopes or [],
                        expires_at,
                    ),
                )
                self._insert_audit(
                    cur,
                    actor="oauth_vault",
                    action="oauth_token_stored",
                    entity_type="oauth_tokens",
                    entity_id=platform,
                    detail={"account_ref": account_ref, "scopes": scopes or []},
                )
            conn.commit()

    def load_oauth_token(self, platform: str) -> Optional[dict[str, Any]]:
        if self._vault is None:
            raise EditorialPolicyError("oauth_token_vault_not_configured")
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM oauth_tokens WHERE platform = %s", (platform,))
                row = cur.fetchone()
                if not row:
                    return None
                bundle = EncryptedTokenBundle(
                    access_token_ciphertext=bytes(row["access_token_ciphertext"]),
                    refresh_token_ciphertext=(
                        bytes(row["refresh_token_ciphertext"])
                        if row["refresh_token_ciphertext"] is not None
                        else None
                    ),
                    nonce=bytes(row["nonce"]),
                )
                access_plain, refresh_plain = self._vault.decrypt_pair(
                    platform=platform,
                    account_ref=row["account_ref"],
                    bundle=bundle,
                )
                return {
                    "platform": platform,
                    "account_ref": row["account_ref"],
                    "access_token": access_plain,
                    "refresh_token": refresh_plain,
                    "scopes": list(row["scopes"] or []),
                    "expires_at": row["expires_at"],
                }


# Avoid unused import lint warning while documenting JSON serialization availability
_ = json.dumps
