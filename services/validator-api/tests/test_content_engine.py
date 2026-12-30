from uuid import uuid4

from fastapi.testclient import TestClient

from app.content_engine import (
    PRECLINICAL_BADGE_ES,
    PREPRINT_BADGE_ES,
    ContentBundleRequest,
    build_content_bundle,
)
from app.main import app
from app.schemas import (
    AccessType,
    CoiStatus,
    ConflictsOfInterest,
    DecoupledScores,
    Domain,
    EvidenceDossier,
    EvidenceMetadata,
    KeyResult,
    PrimarySource,
    PublicationStatus,
    StudyType,
)


def _sample_dossier(
    *,
    reliability: int = 84,
    pub_status: PublicationStatus = PublicationStatus.PEER_REVIEWED,
    study_type: StudyType = StudyType.RCT,
) -> EvidenceDossier:
    return EvidenceDossier(
        story_id=uuid4(),
        domain=Domain.AI_MEDICINE,
        primary_source=PrimarySource(
            title="Clinical AI Validation",
            publisher="Lancet Digital Health",
            canonical_url="https://pubmed.ncbi.nlm.nih.gov/12345678/",
            http_status=200,
            access_type=AccessType.OPEN_ACCESS,
        ),
        evidence_metadata=EvidenceMetadata(
            publication_status=pub_status,
            study_type=study_type,
            methodology_summary="Ensayo multicéntrico doble ciego.",
            sample_size_n=500,
            key_results=[
                KeyResult(
                    metric="Sensibilidad",
                    value="89.5%",
                    ci_95="85.0-93.1%",
                    p_value="p<0.01",
                    evidence_span="Sensitivity was 89.5% (95% CI 85.0-93.1%, p<0.01) in n=500.",
                )
            ],
            limitations=["Cohorte única de validación."],
            conflicts_of_interest=ConflictsOfInterest(status=CoiStatus.DECLARED_NONE),
        ),
        scores=DecoupledScores(viral_potential_score=90, scientific_reliability_score=reliability),
    )


def test_content_bundle_blocks_low_reliability_viral_story() -> None:
    res = build_content_bundle(
        ContentBundleRequest(
            title="Supuesta cura viral",
            dossier=_sample_dossier(reliability=30),
        )
    )
    assert res.blocked is True
    assert res.pieces == []


def test_content_bundle_builds_all_6_networks_with_cintillos_and_x_link_policy() -> None:
    res = build_content_bundle(
        ContentBundleRequest(
            title="Modelo de cribado preclínico",
            dossier=_sample_dossier(
                reliability=65,
                pub_status=PublicationStatus.PREPRINT,
                study_type=StudyType.ANIMAL,
            ),
            cost_sensitive_x_links=True,
        )
    )
    assert res.blocked is False
    assert PREPRINT_BADGE_ES in res.required_cintillos
    assert PRECLINICAL_BADGE_ES in res.required_cintillos
    assert res.all_grounding_passed is True
    platforms = {p.platform for p in res.pieces}
    assert platforms == {"youtube", "instagram", "tiktok", "facebook", "x", "linkedin"}

    x_piece = next(p for p in res.pieces if p.platform == "x")
    assert x_piece.contains_external_link_in_main_post is False
    assert "http" not in x_piece.thread_posts[0]

    ig_piece = next(p for p in res.pieces if p.platform == "instagram")
    assert len(ig_piece.carousel_slides) == 6

    client = TestClient(app)
    api_resp = client.post(
        "/v1/content/bundle",
        json={
            "title": "Estudio clínico validado",
            "dossier": _sample_dossier().model_dump(mode="json"),
        },
    )
    assert api_resp.status_code == 200
    assert api_resp.json()["blocked"] is False
