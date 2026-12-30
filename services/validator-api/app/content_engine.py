from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.adapters_base import should_include_link_in_x_main_post
from app.gatekeeper import evaluate_gate
from app.grounding import run_grounding_check
from app.schemas import (
    MEDICAL_DOMAINS,
    EvidenceDossier,
    GroundingCheckRequest,
    PublicationStatus,
    StudyType,
)
from app.voice import VoiceEstimateRequest, estimate_teleprompter_script

MEDICAL_DISCLAIMER_ES = (
    "Información divulgativa basada en la fuente primaria citada; "
    "no sustituye el diagnóstico ni la prescripción médica."
)

VISUAL_AI_NOTICE_ES = (
    "Voz humana del propietario. Gráficos propios generados programáticamente "
    "(aviso EU AI Act Art. 50 aplicable solo si se añaden imágenes/clips de IA)."
)

PREPRINT_BADGE_ES = "PREPRINT · PENDIENTE DE REVISIÓN POR PARES"
PRECLINICAL_BADGE_ES = "ESTUDIO PRECLÍNICO · NO PROBADO EN HUMANOS"


class CarouselSlide(BaseModel):
    slide_number: int
    role: Literal["hook", "context", "results", "limitations", "coi_certainty", "sources"]
    eyebrow: str
    headline: str
    body: str
    badge: Optional[str] = None


class PlatformPiece(BaseModel):
    platform: Literal["youtube", "instagram", "tiktok", "facebook", "x", "linkedin"]
    format: str
    text_body: str
    thread_posts: list[str] = Field(default_factory=list)
    carousel_slides: list[CarouselSlide] = Field(default_factory=list)
    contains_external_link_in_main_post: bool = False
    estimated_voice_seconds: Optional[float] = None
    grounding_passed: bool = True
    ungrounded_numbers: list[str] = Field(default_factory=list)
    plagiarized_spans: list[str] = Field(default_factory=list)
    required_labels: list[str] = Field(default_factory=list)


class ContentBundleRequest(BaseModel):
    title: str = Field(..., min_length=3)
    dossier: EvidenceDossier
    reference_texts: list[str] = Field(default_factory=list)
    cost_sensitive_x_links: bool = True


class ContentBundleResponse(BaseModel):
    story_id: UUID
    blocked: bool
    blocked_reasons: list[str] = Field(default_factory=list)
    voice_mode: str = "human_owner_recording"
    eu_ai_act_notice: str = VISUAL_AI_NOTICE_ES
    medical_disclaimer: Optional[str] = None
    required_cintillos: list[str] = Field(default_factory=list)
    pieces: list[PlatformPiece] = Field(default_factory=list)
    all_grounding_passed: bool = True
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def _format_identifier_line(dossier: EvidenceDossier) -> str:
    ids = dossier.identifiers
    parts: list[str] = []
    if ids.doi:
        parts.append(f"DOI: {ids.doi}")
    if ids.pmid:
        parts.append(f"PMID: {ids.pmid}")
    if ids.nct_id:
        parts.append(f"NCT: {ids.nct_id}")
    if ids.arxiv_id:
        parts.append(f"arXiv: {ids.arxiv_id}")
    if ids.regulatory_ref:
        parts.append(f"Ref: {ids.regulatory_ref}")
    return " · ".join(parts) if parts else str(dossier.primary_source.canonical_url)


def _evidence_cintillos(dossier: EvidenceDossier) -> list[str]:
    meta = dossier.evidence_metadata
    cintillos: list[str] = []
    if meta.publication_status == PublicationStatus.PREPRINT:
        cintillos.append(PREPRINT_BADGE_ES)
    if meta.study_type in {StudyType.ANIMAL, StudyType.IN_VITRO, StudyType.IN_SILICO}:
        cintillos.append(PRECLINICAL_BADGE_ES)
    if not cintillos:
        cintillos.append(
            "REVISADO POR PARES"
            if meta.publication_status == PublicationStatus.PEER_REVIEWED
            else "FUENTE PRIMARIA OFICIAL"
        )
    return cintillos


def _collect_evidence_spans(dossier: EvidenceDossier) -> list[str]:
    spans: list[str] = []
    meta = dossier.evidence_metadata
    if meta.sample_size_n is not None:
        spans.append(f"n={meta.sample_size_n}")
    for kr in meta.key_results:
        spans.append(kr.evidence_span)
        spans.append(f"{kr.metric}: {kr.value}")
        if kr.ci_95:
            spans.append(kr.ci_95)
        if kr.p_value:
            spans.append(kr.p_value)
    for cl in dossier.claims_audit:
        if cl.evidence_span:
            spans.append(cl.evidence_span)
    spans.append(meta.methodology_summary)
    spans.extend(meta.limitations)
    return spans


def _build_slides(
    title: str, dossier: EvidenceDossier, cintillos: list[str]
) -> list[CarouselSlide]:
    meta = dossier.evidence_metadata
    badge = cintillos[0]
    first_result = meta.key_results[0] if meta.key_results else None
    result_text = (
        f"{first_result.metric}: {first_result.value}"
        + (f" (IC 95 %: {first_result.ci_95})" if first_result.ci_95 else "")
        if first_result
        else "Ver detalle cuantitativo en la fuente primaria citada."
    )
    limits_text = (
        " · ".join(meta.limitations[:3])
        if meta.limitations
        else "Limitaciones no detalladas en el extracto; requiere lectura crítica."
    )
    coi_text = (
        f"Conflictos de interés: {meta.conflicts_of_interest.status.value}."
        + (f" {meta.conflicts_of_interest.details}" if meta.conflicts_of_interest.details else "")
    )
    is_medical = dossier.domain in MEDICAL_DOMAINS
    disclaimer = f"\n\n{MEDICAL_DISCLAIMER_ES}" if is_medical else ""

    return [
        CarouselSlide(
            slide_number=1,
            role="hook",
            eyebrow="CLAVES EN 60 SEGUNDOS",
            headline=title,
            body="Análisis basado en evidencia verificable, sin titulares sensacionalistas.",
            badge=badge,
        ),
        CarouselSlide(
            slide_number=2,
            role="context",
            eyebrow="DISEÑO DEL ESTUDIO",
            headline=meta.study_type.value.replace("_", " ").upper(),
            body=(
                f"{meta.methodology_summary}"
                + (f" Muestra reportada: n={meta.sample_size_n}." if meta.sample_size_n else "")
            ),
            badge=badge,
        ),
        CarouselSlide(
            slide_number=3,
            role="results",
            eyebrow="RESULTADOS PRINCIPALES",
            headline="Qué muestran los datos",
            body=result_text,
        ),
        CarouselSlide(
            slide_number=4,
            role="limitations",
            eyebrow="LIMITACIONES CLAVE",
            headline="Qué NO demuestra todavía",
            body=limits_text,
        ),
        CarouselSlide(
            slide_number=5,
            role="coi_certainty",
            eyebrow="TRANSPARENCIA",
            headline="Financiación y certeza",
            body=(
                f"Estado: {meta.publication_status.value}. {coi_text} "
                f"Rigor científico: {dossier.scores.scientific_reliability_score}/100."
            ),
        ),
        CarouselSlide(
            slide_number=6,
            role="sources",
            eyebrow="FUENTE PRIMARIA",
            headline=dossier.primary_source.publisher,
            body=f"{_format_identifier_line(dossier)}\n{dossier.primary_source.canonical_url}{disclaimer}",
        ),
    ]


def build_content_bundle(req: ContentBundleRequest) -> ContentBundleResponse:
    """Build tailored, non-duplicated multiplatform content pieces only if rigor gate passes."""
    decision = evaluate_gate(req.dossier)
    if not decision.passed:
        return ContentBundleResponse(
            story_id=req.dossier.story_id,
            blocked=True,
            blocked_reasons=decision.blocked_reasons,
            required_cintillos=_evidence_cintillos(req.dossier),
            all_grounding_passed=False,
        )

    dossier = req.dossier
    meta = dossier.evidence_metadata
    is_medical = dossier.domain in MEDICAL_DOMAINS
    disclaimer = MEDICAL_DISCLAIMER_ES if is_medical else None
    cintillos = _evidence_cintillos(dossier)
    lead_cintillo = cintillos[0]
    spans = _collect_evidence_spans(dossier)
    id_line = _format_identifier_line(dossier)
    src_url = str(dossier.primary_source.canonical_url)

    sample_clause = f" Muestra: n={meta.sample_size_n}." if meta.sample_size_n else ""
    first_kr = meta.key_results[0] if meta.key_results else None
    kr_clause = (
        f" Resultado principal — {first_kr.metric}: {first_kr.value}."
        if first_kr
        else ""
    )
    limits_clause = (
        f" Limitaciones: {meta.limitations[0]}" if meta.limitations else ""
    )
    disc_suffix = f"\n\n{MEDICAL_DISCLAIMER_ES}" if is_medical else ""

    short_script = (
        f"[{lead_cintillo}] {req.title}. "
        f"{meta.methodology_summary}{sample_clause}{kr_clause}{limits_clause} "
        f"Fuente primaria: {dossier.primary_source.publisher}."
        + (f" {MEDICAL_DISCLAIMER_ES}" if is_medical else "")
    )
    long_script = (
        f"CAPÍTULO 1 — CONTEXTO ({lead_cintillo})\n{req.title}.\n\n"
        f"CAPÍTULO 2 — METODOLOGÍA\n{meta.methodology_summary}{sample_clause}\n\n"
        f"CAPÍTULO 3 — RESULTADOS\n{kr_clause or 'Revisión basada en el resumen verificado.'}\n\n"
        f"CAPÍTULO 4 — LIMITACIONES Y COI\n{limits_clause} "
        f"Conflictos de interés: {meta.conflicts_of_interest.status.value}.\n\n"
        f"FUENTE PRIMARIA\n{id_line}\n{src_url}{disc_suffix}"
    )

    x_include_link = should_include_link_in_x_main_post(
        is_cost_sensitive_mode=req.cost_sensitive_x_links
    )
    x_thread = [
        f"1/4 [{lead_cintillo}] {req.title}",
        f"2/4 Diseño: {meta.study_type.value}.{sample_clause}{kr_clause}",
        (
            f"3/4 Limitaciones y transparencia:{limits_clause} "
            f"COI: {meta.conflicts_of_interest.status.value}. "
            f"Rigor: {dossier.scores.scientific_reliability_score}/100."
        ),
        (
            f"4/4 Fuente primaria ({dossier.primary_source.publisher}): {id_line}"
            + (f" · {src_url}" if x_include_link else " (enlace en respuesta de referencia).")
        ),
    ]

    slides = _build_slides(req.title, dossier, cintillos)

    raw_pieces: list[tuple[PlatformPiece, str]] = [
        (
            PlatformPiece(
                platform="youtube",
                format="long_16_9",
                text_body=long_script,
                estimated_voice_seconds=estimate_teleprompter_script(
                    VoiceEstimateRequest(script_text=long_script)
                ).estimated_duration_seconds,
                required_labels=decision.required_labels,
            ),
            long_script,
        ),
        (
            PlatformPiece(
                platform="youtube",
                format="short_9_16",
                text_body=short_script,
                estimated_voice_seconds=estimate_teleprompter_script(
                    VoiceEstimateRequest(script_text=short_script)
                ).estimated_duration_seconds,
                required_labels=decision.required_labels,
            ),
            short_script,
        ),
        (
            PlatformPiece(
                platform="instagram",
                format="carousel_4_5",
                text_body=(
                    f"{req.title}\n\n{lead_cintillo}. {limits_clause}"
                    f"\nFuente: {id_line}{disc_suffix}"
                ),
                carousel_slides=slides,
                required_labels=decision.required_labels,
            ),
            " ".join([s.body for s in slides]),
        ),
        (
            PlatformPiece(
                platform="tiktok",
                format="video_9_16",
                text_body=f"[{lead_cintillo}] {req.title}.{kr_clause}{limits_clause}",
                estimated_voice_seconds=estimate_teleprompter_script(
                    VoiceEstimateRequest(script_text=short_script)
                ).estimated_duration_seconds,
                required_labels=decision.required_labels,
            ),
            short_script,
        ),
        (
            PlatformPiece(
                platform="facebook",
                format="page_post",
                text_body=(
                    f"{req.title}\n\n[{lead_cintillo}] {meta.methodology_summary}"
                    f"{sample_clause}{kr_clause}{limits_clause}\n\n"
                    f"Fuente verificable: {src_url}{disc_suffix}"
                ),
                contains_external_link_in_main_post=True,
                required_labels=decision.required_labels,
            ),
            f"{meta.methodology_summary}{sample_clause}{kr_clause}{limits_clause}",
        ),
        (
            PlatformPiece(
                platform="x",
                format="thread",
                text_body="\n\n".join(x_thread),
                thread_posts=x_thread,
                contains_external_link_in_main_post=x_include_link,
                required_labels=decision.required_labels,
            ),
            " ".join(x_thread),
        ),
        (
            PlatformPiece(
                platform="linkedin",
                format="post_plus_pdf_carousel",
                text_body=(
                    f"{req.title}\n\n"
                    f"• Evidencia: {meta.publication_status.value} / {meta.study_type.value}\n"
                    f"• Síntesis: {meta.methodology_summary}{sample_clause}{kr_clause}\n"
                    f"• Limitaciones: {limits_clause or 'Revisar documento primario'}\n"
                    f"• COI: {meta.conflicts_of_interest.status.value}\n"
                    f"• Referencia: {id_line} — {src_url}{disc_suffix}"
                ),
                carousel_slides=slides,
                contains_external_link_in_main_post=True,
                required_labels=decision.required_labels,
            ),
            f"{meta.methodology_summary}{sample_clause}{kr_clause}{limits_clause}",
        ),
    ]

    verified_pieces: list[PlatformPiece] = []
    for piece, grounding_text in raw_pieces:
        g_res = run_grounding_check(
            GroundingCheckRequest(
                draft_text=grounding_text,
                evidence_spans=spans,
                reference_texts=req.reference_texts,
            )
        )
        verified_pieces.append(
            piece.model_copy(
                update={
                    "grounding_passed": g_res.passed,
                    "ungrounded_numbers": g_res.ungrounded_numbers,
                    "plagiarized_spans": g_res.plagiarized_spans,
                }
            )
        )

    return ContentBundleResponse(
        story_id=dossier.story_id,
        blocked=False,
        medical_disclaimer=disclaimer,
        required_cintillos=cintillos,
        pieces=verified_pieces,
        all_grounding_passed=all(p.grounding_passed for p in verified_pieces),
    )
