from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl


class Domain(str, Enum):
    AI_TECH = "ai_tech"
    MEDICINE_HEALTH = "medicine_health"
    AI_MEDICINE = "ai_medicine"
    BIOMEDICAL_RESEARCH = "biomedical_research"


MEDICAL_DOMAINS = {
    Domain.MEDICINE_HEALTH,
    Domain.AI_MEDICINE,
    Domain.BIOMEDICAL_RESEARCH,
}


class EditorialState(str, Enum):
    DRAFT_GENERATED = "draft_generated"
    PENDING_HUMAN_REVIEW = "pending_human_review"
    APPROVED_FOR_PUBLISH = "approved_for_publish"
    PUBLISHING_LOCKED = "publishing_locked"
    PUBLISHED = "published"
    PUBLISH_FAILED = "publish_failed"
    REJECTED_EDITORIAL = "rejected_editorial"
    DISCARDED = "discarded"
    RETRACTED = "retracted"


class AccessType(str, Enum):
    OPEN_ACCESS = "open_access"
    ABSTRACT_ONLY = "abstract_only"
    REGULATORY_NOTICE = "regulatory_notice"
    PRESS_RELEASE = "press_release"
    UNREACHABLE = "unreachable"


class PublicationStatus(str, Enum):
    PEER_REVIEWED = "peer_reviewed"
    PREPRINT = "preprint"
    REGULATORY_ALERT = "regulatory_alert"
    CLINICAL_TRIAL_REGISTRY = "clinical_trial_registry"
    CORPORATE_WHITEPAPER = "corporate_whitepaper"
    RETRACTED = "retracted"


class StudyType(str, Enum):
    SYSTEMATIC_REVIEW_META_ANALYSIS = "systematic_review_meta_analysis"
    RCT = "rct"
    COHORT = "cohort"
    CASE_CONTROL = "case_control"
    OBSERVATIONAL = "observational"
    DIAGNOSTIC_AI_VALIDATION = "diagnostic_ai_validation"
    CASE_REPORT = "case_report"
    ANIMAL = "animal"
    IN_VITRO = "in_vitro"
    IN_SILICO = "in_silico"
    GUIDELINE = "guideline"
    TECH_ANNOUNCEMENT = "tech_announcement"
    UNKNOWN = "unknown"


class ClaimStatus(str, Enum):
    VERIFIED = "verified"
    PARTIALLY_SUPPORTED = "partially_supported"
    UNCORROBORATED = "uncorroborated"
    CONTRADICTED = "contradicted"
    SENSATIONALIZED = "sensationalized"


class RiskLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class CoiStatus(str, Enum):
    DECLARED_PRESENT = "declared_present"
    DECLARED_NONE = "declared_none"
    UNAVAILABLE = "unavailable"


class PrimarySource(BaseModel):
    title: str = Field(..., min_length=3)
    publisher: str = Field(..., min_length=2)
    canonical_url: HttpUrl
    http_status: Optional[int] = Field(default=None, ge=100, le=599)
    verified_at: Optional[datetime] = None
    content_sha256: Optional[str] = None
    access_type: AccessType


class SourceIdentifiers(BaseModel):
    doi: Optional[str] = None
    doi_verified_crossref: Optional[bool] = None
    pmid: Optional[str] = None
    pmid_verified_pubmed: Optional[bool] = None
    nct_id: Optional[str] = None
    arxiv_id: Optional[str] = None
    regulatory_ref: Optional[str] = None


class SourceDates(BaseModel):
    event_date: Optional[date] = None
    publication_date: Optional[date] = None


class KeyResult(BaseModel):
    metric: str
    value: str
    ci_95: Optional[str] = None
    p_value: Optional[str] = None
    absolute_vs_relative: str = "not_applicable"
    evidence_span: str = Field(..., min_length=5)


class ConflictsOfInterest(BaseModel):
    status: CoiStatus = CoiStatus.UNAVAILABLE
    details: str = ""
    funding_source: str = ""


class EvidenceMetadata(BaseModel):
    publication_status: PublicationStatus
    study_type: StudyType
    methodology_summary: str = Field(..., min_length=5)
    sample_size_n: Optional[int] = Field(default=None, ge=0)
    sample_size_note: Optional[str] = None
    key_results: list[KeyResult] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    conflicts_of_interest: ConflictsOfInterest = Field(default_factory=ConflictsOfInterest)


class ClaimAudit(BaseModel):
    claim_text: str = Field(..., min_length=3)
    status: ClaimStatus
    supporting_url: Optional[HttpUrl] = None
    evidence_span: Optional[str] = None


class DecoupledScores(BaseModel):
    # Strictly decoupled: viral potential NEVER offsets scientific reliability
    viral_potential_score: int = Field(..., ge=0, le=100)
    scientific_reliability_score: int = Field(..., ge=0, le=100)
    score_formula_version: str = "v1.0"


class PublishingPolicySnapshot(BaseModel):
    global_auto_publish_kill_switch: bool = True
    tech_auto_publish_enabled: bool = False
    medical_auto_publish_enabled: bool = False
    min_reliability_hard_block: int = Field(default=50, ge=0, le=100)
    min_reliability_tech_auto: int = Field(default=75, ge=50, le=100)
    min_reliability_medical: int = Field(default=70, ge=50, le=100)
    min_viral_threshold: int = Field(default=40, ge=0, le=100)


class EvidenceDossier(BaseModel):
    story_id: UUID
    domain: Domain
    primary_source: PrimarySource
    identifiers: SourceIdentifiers = Field(default_factory=SourceIdentifiers)
    dates: SourceDates = Field(default_factory=SourceDates)
    evidence_metadata: EvidenceMetadata
    claims_audit: list[ClaimAudit] = Field(default_factory=list)
    scores: DecoupledScores
    risk_triggers: list[str] = Field(default_factory=list)
    policy: PublishingPolicySnapshot = Field(default_factory=PublishingPolicySnapshot)


class GateDecision(BaseModel):
    story_id: UUID
    passed: bool
    recommended_state: EditorialState
    risk_level: RiskLevel
    mandatory_human_review: bool
    auto_publish_eligible: bool
    required_labels: list[str] = Field(default_factory=list)
    blocked_reasons: list[str] = Field(default_factory=list)
    viral_potential_score: int
    scientific_reliability_score: int


class GroundingCheckRequest(BaseModel):
    draft_text: str = Field(..., min_length=1)
    evidence_spans: list[str] = Field(default_factory=list)
    reference_texts: list[str] = Field(default_factory=list)
    max_ngram_words: int = Field(default=12, ge=6, le=30)


class GroundingCheckResponse(BaseModel):
    passed: bool
    ungrounded_numbers: list[str] = Field(default_factory=list)
    plagiarized_spans: list[str] = Field(default_factory=list)
