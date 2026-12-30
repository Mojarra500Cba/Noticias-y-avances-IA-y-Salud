from __future__ import annotations

from app.schemas import (
    MEDICAL_DOMAINS,
    AccessType,
    ClaimStatus,
    CoiStatus,
    EditorialState,
    EvidenceDossier,
    GateDecision,
    PublicationStatus,
    RiskLevel,
    StudyType,
)

HIGH_RISK_TRIGGERS = {
    "treatment_claim",
    "drug_dosage",
    "diagnostic_tool",
    "clinical_triage",
    "regulatory_safety_alert",
    "aemps_alert",
    "ema_alert",
    "fda_recall",
    "who_emergency",
    "oncology",
    "acute_cardiology",
    "mental_health",
    "pregnancy",
    "pediatrics",
    "vaccines",
    "preprint_clinical_claim",
    "contradicted_sources",
}

PRECLINICAL_STUDY_TYPES = {
    StudyType.ANIMAL,
    StudyType.IN_VITRO,
    StudyType.IN_SILICO,
}


def evaluate_gate(dossier: EvidenceDossier) -> GateDecision:
    """Deterministic scientific rigor gatekeeper.

    Core invariants:
    1. viral_potential_score NEVER compensates for insufficient scientific_reliability_score.
    2. Retracted studies, unreachable sources, unverified provided DOI/PMID, or contradicted
       claims cause a hard block regardless of virality.
    3. Medical/biomedical/AI-medicine content with MEDIUM or HIGH risk always requires
       mandatory human review.
    4. Global Kill Switch blocks auto-publish eligible transitions immediately.
    """
    blocked_reasons: list[str] = []
    required_labels: list[str] = []
    risk_triggers = set(dossier.risk_triggers)
    is_medical = dossier.domain in MEDICAL_DOMAINS
    meta = dossier.evidence_metadata
    policy = dossier.policy

    # --- 1. Hard integrity checks (cannot be overridden by virality) ---
    if dossier.primary_source.access_type == AccessType.UNREACHABLE:
        blocked_reasons.append("primary_source_unreachable")
    elif (
        dossier.primary_source.http_status is not None
        and dossier.primary_source.http_status >= 400
    ):
        blocked_reasons.append(f"primary_source_http_{dossier.primary_source.http_status}")

    if meta.publication_status == PublicationStatus.RETRACTED:
        blocked_reasons.append("publication_retracted")

    if dossier.identifiers.doi and dossier.identifiers.doi_verified_crossref is False:
        blocked_reasons.append("doi_failed_crossref_verification")

    if dossier.identifiers.pmid and dossier.identifiers.pmid_verified_pubmed is False:
        blocked_reasons.append("pmid_failed_pubmed_verification")

    if any(claim.status == ClaimStatus.CONTRADICTED for claim in dossier.claims_audit):
        blocked_reasons.append("claim_contradicted_by_primary_source")

    if dossier.scores.scientific_reliability_score < policy.min_reliability_hard_block:
        blocked_reasons.append(
            f"reliability_below_hard_block({dossier.scores.scientific_reliability_score}"
            f"<{policy.min_reliability_hard_block})"
        )

    # Uncorroborated claims must be surfaced and prevent automatic publishing
    has_uncorroborated = any(
        claim.status in {ClaimStatus.UNCORROBORATED, ClaimStatus.SENSATIONALIZED}
        for claim in dossier.claims_audit
    )
    if has_uncorroborated:
        required_labels.append("contains_uncorroborated_or_sensationalized_claims")

    # --- 2. Mandatory transparency labels (scientific & EU AI Act Art. 50) ---
    if meta.publication_status == PublicationStatus.PREPRINT:
        required_labels.append("PREPRINT_NOT_PEER_REVIEWED")
        if is_medical:
            risk_triggers.add("preprint_clinical_claim")

    if meta.study_type in PRECLINICAL_STUDY_TYPES:
        required_labels.append("PRECLINICAL_NOT_PROVEN_IN_HUMANS")

    if meta.conflicts_of_interest.status == CoiStatus.DECLARED_PRESENT:
        required_labels.append("COI_DECLARED")
    elif is_medical and meta.conflicts_of_interest.status == CoiStatus.UNAVAILABLE:
        required_labels.append("COI_UNAVAILABLE")

    required_labels.append("EU_AI_ACT_ART50_DISCLOSURE")

    # --- 3. Risk classification ---
    if blocked_reasons:
        return GateDecision(
            story_id=dossier.story_id,
            passed=False,
            recommended_state=EditorialState.DISCARDED,
            risk_level=RiskLevel.HIGH if is_medical else RiskLevel.MEDIUM,
            mandatory_human_review=True,
            auto_publish_eligible=False,
            required_labels=required_labels,
            blocked_reasons=blocked_reasons,
            viral_potential_score=dossier.scores.viral_potential_score,
            scientific_reliability_score=dossier.scores.scientific_reliability_score,
        )

    if is_medical and (
        risk_triggers & HIGH_RISK_TRIGGERS
        or meta.publication_status == PublicationStatus.REGULATORY_ALERT
        or (
            meta.publication_status == PublicationStatus.PREPRINT
            and meta.study_type not in {StudyType.IN_SILICO}
        )
        or meta.conflicts_of_interest.status == CoiStatus.UNAVAILABLE
    ):
        risk_level = RiskLevel.HIGH
    elif is_medical and (
        dossier.scores.scientific_reliability_score < policy.min_reliability_medical
        or has_uncorroborated
        or meta.study_type in PRECLINICAL_STUDY_TYPES
        or not meta.limitations
    ):
        risk_level = RiskLevel.MEDIUM
    elif not is_medical and (
        dossier.scores.scientific_reliability_score < policy.min_reliability_tech_auto
        or has_uncorroborated
        or bool(risk_triggers & HIGH_RISK_TRIGGERS)
    ):
        risk_level = RiskLevel.MEDIUM
    else:
        risk_level = RiskLevel.LOW

    # --- 4. Editorial routing & auto-publish eligibility ---
    viral_ok = dossier.scores.viral_potential_score >= policy.min_viral_threshold
    if is_medical:
        mandatory_human_review = (
            risk_level in {RiskLevel.MEDIUM, RiskLevel.HIGH}
            or not policy.medical_auto_publish_enabled
            or policy.global_auto_publish_kill_switch
        )
        auto_publish_eligible = (
            not mandatory_human_review
            and policy.medical_auto_publish_enabled
            and not policy.global_auto_publish_kill_switch
            and dossier.scores.scientific_reliability_score >= policy.min_reliability_medical
            and viral_ok
        )
    else:
        mandatory_human_review = (
            risk_level in {RiskLevel.MEDIUM, RiskLevel.HIGH}
            or not policy.tech_auto_publish_enabled
            or policy.global_auto_publish_kill_switch
        )
        auto_publish_eligible = (
            not mandatory_human_review
            and policy.tech_auto_publish_enabled
            and not policy.global_auto_publish_kill_switch
            and dossier.scores.scientific_reliability_score >= policy.min_reliability_tech_auto
            and viral_ok
        )

    return GateDecision(
        story_id=dossier.story_id,
        passed=True,
        recommended_state=(
            EditorialState.APPROVED_FOR_PUBLISH
            if auto_publish_eligible
            else EditorialState.PENDING_HUMAN_REVIEW
        ),
        risk_level=risk_level,
        mandatory_human_review=mandatory_human_review,
        auto_publish_eligible=auto_publish_eligible,
        required_labels=required_labels,
        blocked_reasons=[],
        viral_potential_score=dossier.scores.viral_potential_score,
        scientific_reliability_score=dossier.scores.scientific_reliability_score,
    )
