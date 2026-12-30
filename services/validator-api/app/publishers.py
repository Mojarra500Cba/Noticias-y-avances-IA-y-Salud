from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from app.editorial_store import EditorialStory
from app.kill_switch import KillSwitchGuard
from app.schemas import MEDICAL_DOMAINS, EditorialState, RiskLevel

PlatformName = Literal["youtube", "instagram", "tiktok", "facebook", "x", "linkedin"]

X_COST_POST_NO_LINK_USD = 0.015
X_COST_POST_WITH_LINK_USD = 0.20
MIN_LINKEDIN_MARKETING_VERSION = "202611"


class PublishStatus(str, Enum):
    QUEUED = "queued"
    SHADOW_PUBLISHED = "shadow_published"
    PUBLISHED = "published"
    RETRY_SCHEDULED = "retry_scheduled"
    DLQ = "dlq"
    BLOCKED_KILL_SWITCH = "blocked_kill_switch"
    BLOCKED_POLICY = "blocked_policy"


class ErrorCategory(str, Enum):
    TRANSIENT_RETRYABLE = "transient_retryable"
    PERMANENT_DLQ = "permanent_dlq"


class TikTokAuditContext(BaseModel):
    app_audited: bool = False
    creator_info_queried: bool = False
    privacy_level_explicitly_selected: bool = False
    commercial_disclosure_checked: bool = False
    user_consent_confirmed: bool = False
    use_draft_upload_mode: bool = True


class PublishExecuteRequest(BaseModel):
    story_id: UUID
    platform: PlatformName
    format: str = Field(..., min_length=2)
    version: str = Field(default="v1", min_length=1)
    caption_text: str = Field(..., min_length=3)
    contains_external_link: bool = False
    contains_synthetic_visuals: bool = False
    ai_disclosure_applied: bool = True
    shadow_mode: bool = True
    daily_posts_already_sent_today: int = Field(default=0, ge=0)
    linkedin_api_version: str = Field(default=MIN_LINKEDIN_MARKETING_VERSION)
    linkedin_has_legal_entity: bool = False
    facebook_target_type: Literal["page", "personal_profile"] = "page"
    instagram_account_type: Literal["business", "creator", "personal"] = "business"
    tiktok_context: TikTokAuditContext = Field(default_factory=TikTokAuditContext)
    simulated_http_error: Optional[int] = Field(
        default=None,
        description=("Optional HTTP error code (429, 503, 401, 403) for retry/DLQ chaos testing"),
    )


class PublishRecord(BaseModel):
    pub_id: UUID
    story_id: UUID
    platform: PlatformName
    format: str
    idempotency_key: str
    status: PublishStatus
    shadow_mode: bool
    external_post_id: Optional[str] = None
    external_url: Optional[str] = None
    estimated_api_cost_usd: float = 0.0
    retry_count: int = 0
    next_retry_backoff_seconds: Optional[int] = None
    validation_warnings: list[str] = Field(default_factory=list)
    error_detail: Optional[str] = None
    idempotency_replayed: bool = False
    verified_post_exists: bool = False
    created_at: datetime


def build_idempotency_key(story_id: UUID, platform: str, fmt: str, version: str) -> str:
    return f"{story_id}:{platform}:{fmt}:{version}"


def classify_http_error(http_status: int) -> tuple[ErrorCategory, Optional[int]]:
    """Classify API failure into exponential-backoff retry vs immediate DLQ."""
    if http_status in {408, 429} or http_status >= 500:
        return ErrorCategory.TRANSIENT_RETRYABLE, 60
    return ErrorCategory.PERMANENT_DLQ, None


def validate_platform_rules(req: PublishExecuteRequest) -> tuple[list[str], list[str], float]:
    """Validate platform-specific 2026 rules. Returns (hard_errors, warnings, est_cost_usd)."""
    errors: list[str] = []
    warnings: list[str] = []
    est_cost = 0.0

    if req.contains_synthetic_visuals and not req.ai_disclosure_applied:
        errors.append("eu_ai_act_art50_disclosure_missing_for_synthetic_visuals")

    if req.platform == "youtube":
        if req.daily_posts_already_sent_today >= 100:
            errors.append("youtube_default_daily_upload_quota_100_reached")
    elif req.platform == "instagram":
        if req.instagram_account_type == "personal":
            errors.append("instagram_requires_business_or_creator_account")
        if req.daily_posts_already_sent_today >= 100:
            errors.append("instagram_24h_publishing_limit_100_reached")
    elif req.platform == "facebook":
        if req.facebook_target_type != "page":
            errors.append("facebook_api_only_supports_pages_not_personal_profiles")
    elif req.platform == "tiktok":
        ctx = req.tiktok_context
        if not ctx.app_audited and not ctx.use_draft_upload_mode:
            errors.append("tiktok_unaudited_client_restricted_to_self_only_or_drafts")
        if ctx.app_audited:
            if not ctx.creator_info_queried:
                errors.append("tiktok_must_query_creator_info_before_init")
            if not ctx.privacy_level_explicitly_selected:
                errors.append("tiktok_privacy_level_must_not_be_defaulted")
            if not ctx.user_consent_confirmed:
                errors.append("tiktok_explicit_user_consent_required")
        else:
            warnings.append("tiktok_unaudited_running_in_draft_upload_contingency_mode")
    elif req.platform == "x":
        if len(req.caption_text) > 280 and req.format != "thread":
            errors.append("x_single_post_exceeds_280_chars")
        if req.contains_external_link:
            est_cost = X_COST_POST_WITH_LINK_USD
            warnings.append("x_link_post_billed_at_0.20_usd_instead_of_0.015_usd")
        else:
            est_cost = X_COST_POST_NO_LINK_USD
    elif req.platform == "linkedin":
        if req.linkedin_api_version < MIN_LINKEDIN_MARKETING_VERSION:
            errors.append("linkedin_marketing_version_deprecated_must_be_ge_202611")
        if not req.linkedin_has_legal_entity:
            warnings.append(
                "linkedin_company_api_requires_registered_legal_entity_fallback_manual_or_personal"
            )

    return errors, warnings, est_cost


class ShadowPublisherEngine:
    """Deterministic multiplatform publisher with fail-closed kill switch, idempotency, and DLQ."""

    def __init__(self, store: object, guard: KillSwitchGuard) -> None:
        self._store: Any = store
        self._guard = guard
        self._records_by_key: dict[str, PublishRecord] = {}
        self._dlq: list[PublishRecord] = []
        self._external_call_count: int = 0

    @property
    def external_call_count(self) -> int:
        return self._external_call_count

    def _has_pg_pub_persistence(self) -> bool:
        return hasattr(self._store, "save_publication") and hasattr(
            self._store, "get_publication_by_key"
        )

    def _get_existing(self, idem_key: str) -> Optional[PublishRecord]:
        if self._has_pg_pub_persistence():
            return self._store.get_publication_by_key(idem_key)
        return self._records_by_key.get(idem_key)

    def _persist(self, rec: PublishRecord, caption_text: str) -> None:
        if self._has_pg_pub_persistence():
            self._store.save_publication(rec, caption_text)
        else:
            self._records_by_key[rec.idempotency_key] = rec
            if rec.status == PublishStatus.DLQ:
                self._dlq.append(rec)

    def list_records(self) -> list[PublishRecord]:
        if self._has_pg_pub_persistence():
            return self._store.list_publications(dlq_only=False)
        return sorted(self._records_by_key.values(), key=lambda r: r.created_at, reverse=True)

    def list_dlq(self) -> list[PublishRecord]:
        if self._has_pg_pub_persistence():
            return self._store.list_publications(dlq_only=True)
        return list(reversed(self._dlq))

    def _check_editorial_permission(self, story: EditorialStory) -> Optional[str]:
        if story.blocked_reasons:
            return "story_has_scientific_hard_blocks"
        if story.scientific_reliability_score < self._store.policy.min_reliability_hard_block:
            return "story_reliability_below_hard_block"
        if story.editorial_state != EditorialState.APPROVED_FOR_PUBLISH:
            return f"story_not_approved_state:{story.editorial_state.value}"
        is_medical = story.domain in MEDICAL_DOMAINS
        if is_medical and story.risk_level in {RiskLevel.MEDIUM, RiskLevel.HIGH}:
            if not story.approved_by:
                return "medical_medium_high_risk_requires_human_approver"
        return None

    def execute(self, req: PublishExecuteRequest) -> PublishRecord:
        now = datetime.now(timezone.utc)
        idem_key = build_idempotency_key(req.story_id, req.platform, req.format, req.version)

        # Optional Redis distributed lock prevents concurrent double-publish races
        has_lock = hasattr(self._store, "acquire_publish_lock")
        if has_lock and not self._store.acquire_publish_lock(idem_key, ttl_seconds=30):
            existing = self._get_existing(idem_key)
            if existing:
                return existing.model_copy(update={"idempotency_replayed": True})
            return PublishRecord(
                pub_id=uuid4(),
                story_id=req.story_id,
                platform=req.platform,
                format=req.format,
                idempotency_key=idem_key,
                status=PublishStatus.QUEUED,
                shadow_mode=req.shadow_mode,
                error_detail="publish_lock_busy_retry_shortly",
                created_at=now,
            )

        try:
            return self._execute_locked(req, idem_key, now)
        finally:
            if has_lock:
                self._store.release_publish_lock(idem_key)

    def _execute_locked(
        self, req: PublishExecuteRequest, idem_key: str, now: datetime
    ) -> PublishRecord:
        # 1. Idempotency check (anti-double publish)
        existing = self._get_existing(idem_key)
        if existing and existing.status in {
            PublishStatus.SHADOW_PUBLISHED,
            PublishStatus.PUBLISHED,
        }:
            return existing.model_copy(update={"idempotency_replayed": True})

        # 2. Atomic pre-flight Kill Switch check (fail-closed)
        ks = self._guard.check()
        if ks.active:
            rec = PublishRecord(
                pub_id=uuid4(),
                story_id=req.story_id,
                platform=req.platform,
                format=req.format,
                idempotency_key=idem_key,
                status=PublishStatus.BLOCKED_KILL_SWITCH,
                shadow_mode=req.shadow_mode,
                error_detail=f"kill_switch_active:{ks.source}:{ks.reason}",
                created_at=now,
            )
            self._store._record_audit(
                actor="publisher",
                action="publish_blocked_kill_switch",
                entity_type="publications",
                entity_id=str(rec.pub_id),
                detail={"platform": req.platform, "reason": rec.error_detail},
            )
            return rec

        # 3. Story state & medical human-approval policy check
        story = self._store.get_story(req.story_id)
        policy_err = self._check_editorial_permission(story)
        if policy_err:
            rec = PublishRecord(
                pub_id=uuid4(),
                story_id=req.story_id,
                platform=req.platform,
                format=req.format,
                idempotency_key=idem_key,
                status=PublishStatus.BLOCKED_POLICY,
                shadow_mode=req.shadow_mode,
                error_detail=policy_err,
                created_at=now,
            )
            self._store._record_audit(
                actor="publisher",
                action="publish_blocked_policy",
                entity_type="publications",
                entity_id=str(rec.pub_id),
                detail={"platform": req.platform, "reason": policy_err},
            )
            return rec

        # 4. Platform-specific 2026 validation rules
        hard_errors, warnings, est_cost = validate_platform_rules(req)
        if hard_errors:
            rec = PublishRecord(
                pub_id=uuid4(),
                story_id=req.story_id,
                platform=req.platform,
                format=req.format,
                idempotency_key=idem_key,
                status=PublishStatus.DLQ,
                shadow_mode=req.shadow_mode,
                estimated_api_cost_usd=est_cost,
                validation_warnings=warnings,
                error_detail="; ".join(hard_errors),
                created_at=now,
            )
            self._persist(rec, req.caption_text)
            self._store._record_audit(
                actor="publisher",
                action="publish_rejected_platform_rules",
                entity_type="publications",
                entity_id=str(rec.pub_id),
                detail={"platform": req.platform, "errors": hard_errors},
            )
            return rec

        # 5. Live mode safeguard (blocked until OAuth credentials are explicitly provisioned)
        if not req.shadow_mode:
            return PublishRecord(
                pub_id=uuid4(),
                story_id=req.story_id,
                platform=req.platform,
                format=req.format,
                idempotency_key=idem_key,
                status=PublishStatus.BLOCKED_POLICY,
                shadow_mode=False,
                error_detail="live_oauth_credentials_not_connected_use_shadow_mode",
                created_at=now,
            )

        # 6. Simulated HTTP chaos / Retry vs DLQ path
        if req.simulated_http_error is not None:
            category, backoff = classify_http_error(req.simulated_http_error)
            prior_retries = existing.retry_count if existing else 0
            if category == ErrorCategory.TRANSIENT_RETRYABLE and prior_retries < 3:
                next_retry = prior_retries + 1
                rec = PublishRecord(
                    pub_id=existing.pub_id if existing else uuid4(),
                    story_id=req.story_id,
                    platform=req.platform,
                    format=req.format,
                    idempotency_key=idem_key,
                    status=PublishStatus.RETRY_SCHEDULED,
                    shadow_mode=True,
                    retry_count=next_retry,
                    next_retry_backoff_seconds=(backoff or 60) * (2 ** (next_retry - 1)),
                    validation_warnings=warnings,
                    error_detail=f"transient_http_{req.simulated_http_error}",
                    created_at=now,
                )
                self._persist(rec, req.caption_text)
                return rec
            rec = PublishRecord(
                pub_id=existing.pub_id if existing else uuid4(),
                story_id=req.story_id,
                platform=req.platform,
                format=req.format,
                idempotency_key=idem_key,
                status=PublishStatus.DLQ,
                shadow_mode=True,
                retry_count=prior_retries,
                validation_warnings=warnings,
                error_detail=f"dlq_http_{req.simulated_http_error}",
                created_at=now,
            )
            self._persist(rec, req.caption_text)
            self._store._record_audit(
                actor="publisher",
                action="publish_routed_to_dlq",
                entity_type="publications",
                entity_id=str(rec.pub_id),
                detail={"platform": req.platform, "http_error": req.simulated_http_error},
            )
            return rec

        # 7. Shadow publish execution (0 real external network calls)
        pub_id = uuid4()
        ext_id = f"shadow-{req.platform}-{str(pub_id)[:8]}"
        rec = PublishRecord(
            pub_id=pub_id,
            story_id=req.story_id,
            platform=req.platform,
            format=req.format,
            idempotency_key=idem_key,
            status=PublishStatus.SHADOW_PUBLISHED,
            shadow_mode=True,
            external_post_id=ext_id,
            external_url=f"https://shadow.local/{req.platform}/{ext_id}",
            estimated_api_cost_usd=est_cost,
            validation_warnings=warnings,
            verified_post_exists=True,
            created_at=now,
        )
        self._persist(rec, req.caption_text)
        self._store._record_audit(
            actor="publisher",
            action="shadow_published",
            entity_type="publications",
            entity_id=str(pub_id),
            detail={
                "platform": req.platform,
                "format": req.format,
                "idempotency_key": idem_key,
                "estimated_api_cost_usd": est_cost,
            },
        )
        return rec
