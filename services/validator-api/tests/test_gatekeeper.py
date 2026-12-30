from uuid import uuid4

from app.gatekeeper import evaluate_gate
from app.schemas import (
    AccessType,
    ClaimAudit,
    ClaimStatus,
    CoiStatus,
    ConflictsOfInterest,
    DecoupledScores,
    Domain,
    EditorialState,
    EvidenceDossier,
    EvidenceMetadata,
    PrimarySource,
    PublicationStatus,
    PublishingPolicySnapshot,
    RiskLevel,
    SourceIdentifiers,
    StudyType,
)


def _base_dossier(**overrides) -> EvidenceDossier:
    payload = {
        "story_id": uuid4(),
        "domain": Domain.AI_MEDICINE,
        "primary_source": PrimarySource(
            title="Estudio clínico de validación de IA diagnóstica",
            publisher="PubMed / Revista revisada",
            canonical_url="https://pubmed.ncbi.nlm.nih.gov/12345678/",
            http_status=200,
            access_type=AccessType.OPEN_ACCESS,
        ),
        "identifiers": SourceIdentifiers(
            doi="10.1000/test-doi",
            doi_verified_crossref=True,
            pmid="12345678",
            pmid_verified_pubmed=True,
        ),
        "evidence_metadata": EvidenceMetadata(
            publication_status=PublicationStatus.PEER_REVIEWED,
            study_type=StudyType.RCT,
            methodology_summary="Ensayo clínico aleatorizado multicéntrico doble ciego.",
            sample_size_n=1240,
            limitations=["Cohorte mayoritariamente europea."],
            conflicts_of_interest=ConflictsOfInterest(status=CoiStatus.DECLARED_NONE),
        ),
        "scores": DecoupledScores(viral_potential_score=85, scientific_reliability_score=84),
        "policy": PublishingPolicySnapshot(
            global_auto_publish_kill_switch=False,
            tech_auto_publish_enabled=True,
            medical_auto_publish_enabled=False,
        ),
    }
    payload.update(overrides)
    return EvidenceDossier(**payload)


def test_viral_score_100_cannot_override_low_reliability() -> None:
    dossier = _base_dossier(
        scores=DecoupledScores(viral_potential_score=100, scientific_reliability_score=32)
    )
    decision = evaluate_gate(dossier)
    assert decision.passed is False
    assert decision.recommended_state == EditorialState.DISCARDED
    assert decision.auto_publish_eligible is False
    assert any("reliability_below_hard_block" in r for r in decision.blocked_reasons)


def test_fake_unverified_doi_triggers_hard_block() -> None:
    dossier = _base_dossier(
        identifiers=SourceIdentifiers(doi="10.9999/fake-doi", doi_verified_crossref=False)
    )
    decision = evaluate_gate(dossier)
    assert decision.passed is False
    assert "doi_failed_crossref_verification" in decision.blocked_reasons


def test_retracted_paper_is_blocked_even_if_viral() -> None:
    dossier = _base_dossier(
        evidence_metadata=EvidenceMetadata(
            publication_status=PublicationStatus.RETRACTED,
            study_type=StudyType.RCT,
            methodology_summary="Ensayo posteriormente retractado.",
            limitations=["Retractación editorial."],
            conflicts_of_interest=ConflictsOfInterest(status=CoiStatus.DECLARED_NONE),
        ),
        scores=DecoupledScores(viral_potential_score=98, scientific_reliability_score=80),
    )
    decision = evaluate_gate(dossier)
    assert decision.passed is False
    assert "publication_retracted" in decision.blocked_reasons


def test_contradicted_claim_blocks_publication() -> None:
    dossier = _base_dossier(
        claims_audit=[
            ClaimAudit(
                claim_text="Reduce mortalidad en un 90%",
                status=ClaimStatus.CONTRADICTED,
            )
        ]
    )
    decision = evaluate_gate(dossier)
    assert decision.passed is False
    assert "claim_contradicted_by_primary_source" in decision.blocked_reasons


def test_preprint_mouse_study_requires_human_review_and_labels() -> None:
    dossier = _base_dossier(
        evidence_metadata=EvidenceMetadata(
            publication_status=PublicationStatus.PREPRINT,
            study_type=StudyType.ANIMAL,
            methodology_summary="Estudio experimental en modelo murino.",
            sample_size_n=40,
            limitations=["No probado en humanos.", "Pendiente revisión por pares."],
            conflicts_of_interest=ConflictsOfInterest(status=CoiStatus.DECLARED_NONE),
        ),
        scores=DecoupledScores(viral_potential_score=95, scientific_reliability_score=65),
    )
    decision = evaluate_gate(dossier)
    assert decision.passed is True
    assert decision.risk_level == RiskLevel.HIGH
    assert decision.mandatory_human_review is True
    assert decision.auto_publish_eligible is False
    assert decision.recommended_state == EditorialState.PENDING_HUMAN_REVIEW
    assert "PREPRINT_NOT_PEER_REVIEWED" in decision.required_labels
    assert "PRECLINICAL_NOT_PROVEN_IN_HUMANS" in decision.required_labels
    assert "EU_AI_ACT_ART50_DISCLOSURE" in decision.required_labels


def test_high_risk_medical_always_requires_human_even_if_auto_medical_enabled() -> None:
    dossier = _base_dossier(
        risk_triggers=["treatment_claim", "aemps_alert"],
        policy=PublishingPolicySnapshot(
            global_auto_publish_kill_switch=False,
            tech_auto_publish_enabled=True,
            medical_auto_publish_enabled=True,
        ),
    )
    decision = evaluate_gate(dossier)
    assert decision.passed is True
    assert decision.risk_level == RiskLevel.HIGH
    assert decision.mandatory_human_review is True
    assert decision.auto_publish_eligible is False


def test_tech_low_risk_auto_publish_respects_kill_switch() -> None:
    tech_base = {
        "domain": Domain.AI_TECH,
        "evidence_metadata": EvidenceMetadata(
            publication_status=PublicationStatus.CORPORATE_WHITEPAPER,
            study_type=StudyType.TECH_ANNOUNCEMENT,
            methodology_summary="Publicación oficial de pesos abiertos y evaluación reproducible.",
            limitations=["Evaluación inicial sin réplica externa."],
            conflicts_of_interest=ConflictsOfInterest(status=CoiStatus.DECLARED_PRESENT),
        ),
        "scores": DecoupledScores(viral_potential_score=80, scientific_reliability_score=82),
    }

    with_kill_on = _base_dossier(
        **tech_base,
        policy=PublishingPolicySnapshot(
            global_auto_publish_kill_switch=True,
            tech_auto_publish_enabled=True,
            medical_auto_publish_enabled=False,
        ),
    )
    dec_on = evaluate_gate(with_kill_on)
    assert dec_on.auto_publish_eligible is False
    assert dec_on.recommended_state == EditorialState.PENDING_HUMAN_REVIEW

    with_kill_off = _base_dossier(
        **tech_base,
        policy=PublishingPolicySnapshot(
            global_auto_publish_kill_switch=False,
            tech_auto_publish_enabled=True,
            medical_auto_publish_enabled=False,
        ),
    )
    dec_off = evaluate_gate(with_kill_off)
    assert dec_off.auto_publish_eligible is True
    assert dec_off.recommended_state == EditorialState.APPROVED_FOR_PUBLISH
