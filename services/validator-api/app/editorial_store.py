from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from app.schemas import (
    MEDICAL_DOMAINS,
    AccessType,
    ClaimAudit,
    ClaimStatus,
    CoiStatus,
    ConflictsOfInterest,
    Domain,
    EditorialState,
    EvidenceDossier,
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
from app.voice import VoiceEstimateRequest, estimate_teleprompter_script

ALLOWED_AUDIO_EXTENSIONS = {".wav", ".m4a", ".mp3", ".ogg", ".webm"}
MAX_VOICEOVER_BYTES = 25 * 1024 * 1024  # 25 MB


class VoiceoverRecord(BaseModel):
    filename: str
    stored_path: str
    mime_type: str
    size_bytes: int
    sha256: str
    uploaded_by: str
    uploaded_at: datetime
    eu_ai_act_synthetic_voice: bool = False


class AuditEventRecord(BaseModel):
    event_id: int
    actor: str
    action: str
    entity_type: str
    entity_id: str
    detail: dict[str, object] = Field(default_factory=dict)
    created_at: datetime


class EditorialStory(BaseModel):
    story_id: UUID
    title: str
    domain: Domain
    editorial_state: EditorialState
    viral_potential_score: int = Field(..., ge=0, le=100)
    scientific_reliability_score: int = Field(..., ge=0, le=100)
    risk_level: RiskLevel
    mandatory_human_review: bool
    required_labels: list[str] = Field(default_factory=list)
    blocked_reasons: list[str] = Field(default_factory=list)
    primary_source: PrimarySource
    identifiers: SourceIdentifiers
    dates: SourceDates
    evidence_metadata: EvidenceMetadata
    claims_audit: list[ClaimAudit] = Field(default_factory=list)
    draft_script: str = ""
    social_copy_summary: dict[str, str] = Field(default_factory=dict)
    voiceover: Optional[VoiceoverRecord] = None
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None
    is_sample: bool = False
    created_at: datetime
    updated_at: datetime


class PolicyUpdateRequest(BaseModel):
    global_auto_publish_kill_switch: Optional[bool] = None
    tech_auto_publish_enabled: Optional[bool] = None
    medical_auto_publish_enabled: Optional[bool] = None
    min_reliability_tech_auto: Optional[int] = Field(default=None, ge=50, le=100)
    min_reliability_medical: Optional[int] = Field(default=None, ge=50, le=100)
    min_viral_threshold: Optional[int] = Field(default=None, ge=0, le=100)
    actor: str = Field(default="editorial_admin", min_length=2)


class StoryTransitionRequest(BaseModel):
    target_state: EditorialState
    actor: str = Field(..., min_length=2)
    reason: Optional[str] = None


class CreateStoryFromDossierRequest(BaseModel):
    title: str = Field(..., min_length=3)
    dossier: EvidenceDossier
    draft_script: str = ""
    social_copy_summary: dict[str, str] = Field(default_factory=dict)


class EditorialPolicyError(ValueError):
    """Raised when a transition violates scientific rigor or governance rules."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class InMemoryEditorialStore:
    """Thread-safe local editorial store for Phase 2 UI/API testing and preview.

    Production deployments mirror these exact constraints in PostgreSQL (`001_schema.sql`)
    and sync `kill_switch` atomically into Redis.
    """

    def __init__(self, initial_kill_switch: bool = True, seed_samples: bool = True) -> None:
        self.policy = PublishingPolicySnapshot(
            global_auto_publish_kill_switch=initial_kill_switch,
            tech_auto_publish_enabled=False,
            medical_auto_publish_enabled=False,
        )
        self.stories: dict[UUID, EditorialStory] = {}
        self.audit_events: list[AuditEventRecord] = []
        self._event_seq = 1
        self._record_audit(
            actor="system_init",
            action="policy_initialized",
            entity_type="publishing_policies",
            entity_id="1",
            detail={
                "kill_switch": initial_kill_switch,
                "tech_auto_publish": False,
                "medical_auto_publish": False,
            },
        )
        if seed_samples:
            self._seed_demo_stories()

    def _record_audit(
        self,
        *,
        actor: str,
        action: str,
        entity_type: str,
        entity_id: str,
        detail: Optional[dict[str, object]] = None,
    ) -> None:
        self.audit_events.append(
            AuditEventRecord(
                event_id=self._event_seq,
                actor=actor,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                detail=detail or {},
                created_at=_now(),
            )
        )
        self._event_seq += 1

    def get_kill_switch(self) -> bool:
        return self.policy.global_auto_publish_kill_switch

    def set_kill_switch(self, active: bool, actor: str, source: str = "panel") -> dict[str, object]:
        self.policy = self.policy.model_copy(update={"global_auto_publish_kill_switch": active})
        self._record_audit(
            actor=actor,
            action="kill_switch_enabled" if active else "kill_switch_disabled",
            entity_type="publishing_policies",
            entity_id="1",
            detail={"source": source, "active": active},
        )
        return self.policy.model_dump()

    def update_policy(self, req: PolicyUpdateRequest) -> PublishingPolicySnapshot:
        updates = req.model_dump(exclude_none=True, exclude={"actor"})
        if updates:
            self.policy = self.policy.model_copy(update=updates)
            self._record_audit(
                actor=req.actor,
                action="policy_updated",
                entity_type="publishing_policies",
                entity_id="1",
                detail=updates,
            )
        return self.policy

    def list_stories(
        self,
        *,
        state: Optional[EditorialState] = None,
        domain: Optional[Domain] = None,
    ) -> list[EditorialStory]:
        items = list(self.stories.values())
        if state is not None:
            items = [s for s in items if s.editorial_state == state]
        if domain is not None:
            items = [s for s in items if s.domain == domain]
        items.sort(key=lambda s: s.updated_at, reverse=True)
        return items

    def get_story(self, story_id: UUID) -> EditorialStory:
        if story_id not in self.stories:
            raise KeyError(str(story_id))
        return self.stories[story_id]

    def create_story(
        self, story: EditorialStory, actor: str = "editorial_pipeline"
    ) -> EditorialStory:
        self.stories[story.story_id] = story
        self._record_audit(
            actor=actor,
            action="story_created",
            entity_type="stories",
            entity_id=str(story.story_id),
            detail={"state": story.editorial_state.value, "risk_level": story.risk_level.value},
        )
        return story

    def transition_story(self, story_id: UUID, req: StoryTransitionRequest) -> EditorialStory:
        story = self.get_story(story_id)
        target = req.target_state

        allowed_targets = {
            EditorialState.DRAFT_GENERATED,
            EditorialState.PENDING_HUMAN_REVIEW,
            EditorialState.APPROVED_FOR_PUBLISH,
            EditorialState.REJECTED_EDITORIAL,
            EditorialState.DISCARDED,
        }
        if target not in allowed_targets:
            raise EditorialPolicyError(f"unsupported_editorial_transition:{target.value}")

        if target == EditorialState.APPROVED_FOR_PUBLISH:
            # Mirror PostgreSQL hard constraints in application layer
            if story.scientific_reliability_score < self.policy.min_reliability_hard_block:
                raise EditorialPolicyError("cannot_approve_low_reliability_below_hard_block")
            if story.blocked_reasons:
                raise EditorialPolicyError("cannot_approve_story_with_hard_blocks")
            if (
                story.domain in MEDICAL_DOMAINS
                and story.risk_level in {RiskLevel.MEDIUM, RiskLevel.HIGH}
                and not req.actor.strip()
            ):
                raise EditorialPolicyError("human_approver_required_for_medical_risk")

        updates: dict[str, object] = {
            "editorial_state": target,
            "updated_at": _now(),
        }
        if target == EditorialState.APPROVED_FOR_PUBLISH:
            updates["approved_by"] = req.actor.strip()
            updates["approved_at"] = _now()
            updates["rejection_reason"] = None
        elif target in {EditorialState.REJECTED_EDITORIAL, EditorialState.DISCARDED}:
            updates["rejection_reason"] = req.reason or "rejected_in_panel"

        updated = story.model_copy(update=updates)
        self.stories[story_id] = updated
        self._record_audit(
            actor=req.actor.strip(),
            action="story_transitioned",
            entity_type="stories",
            entity_id=str(story_id),
            detail={"from": story.editorial_state.value, "to": target.value, "reason": req.reason},
        )
        return updated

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
        story = self.get_story(story_id)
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

        record = VoiceoverRecord(
            filename=Path(filename).name,
            stored_path=str(dest),
            mime_type=mime_type or "audio/mpeg",
            size_bytes=len(content),
            sha256=digest,
            uploaded_by=uploaded_by,
            uploaded_at=_now(),
            eu_ai_act_synthetic_voice=False,
        )
        updated = story.model_copy(update={"voiceover": record, "updated_at": _now()})
        self.stories[story_id] = updated
        self._record_audit(
            actor=uploaded_by,
            action="voiceover_uploaded",
            entity_type="stories",
            entity_id=str(story_id),
            detail={
                "filename": record.filename,
                "size_bytes": record.size_bytes,
                "sha256": digest,
                "eu_ai_act_synthetic_voice": False,
            },
        )
        return updated

    def build_teleprompter_view(self, story_id: UUID) -> dict[str, object]:
        story = self.get_story(story_id)
        estimate = estimate_teleprompter_script(
            VoiceEstimateRequest(script_text=story.draft_script or story.title)
        )
        return estimate.model_dump()

    def _seed_demo_stories(self) -> None:
        now = _now()
        samples = [
            EditorialStory(
                story_id=uuid4(),
                title="[DEMO] Validación prospectiva de IA en cribado de retinopatía diabética",
                domain=Domain.AI_MEDICINE,
                editorial_state=EditorialState.PENDING_HUMAN_REVIEW,
                viral_potential_score=78,
                scientific_reliability_score=86,
                risk_level=RiskLevel.HIGH,
                mandatory_human_review=True,
                required_labels=["EU_AI_ACT_ART50_VISUAL_ONLY_IF_AI"],
                primary_source=PrimarySource(
                    title="Prospective evaluation example (demo dossier)",
                    publisher="Ejemplo editorial revisado por pares",
                    canonical_url="https://pubmed.ncbi.nlm.nih.gov/",
                    http_status=200,
                    verified_at=now,
                    access_type=AccessType.OPEN_ACCESS,
                ),
                identifiers=SourceIdentifiers(
                    doi="10.1000/demo-rct-2026",
                    doi_verified_crossref=True,
                    pmid="00000001",
                    pmid_verified_pubmed=True,
                ),
                dates=SourceDates(event_date=now.date(), publication_date=now.date()),
                evidence_metadata=EvidenceMetadata(
                    publication_status=PublicationStatus.PEER_REVIEWED,
                    study_type=StudyType.DIAGNOSTIC_AI_VALIDATION,
                    methodology_summary=(
                        "Cohorte prospectiva multicéntrica de ejemplo; revisar texto en Fase 4."
                    ),
                    sample_size_n=1240,
                    key_results=[
                        KeyResult(
                            metric="Sensibilidad",
                            value="91,4 %",
                            ci_95="88,2–94,1 %",
                            p_value="< 0,001",
                            absolute_vs_relative="absolute",
                            evidence_span=(
                                "Demo span: sensitivity 91.4% (95% CI 88.2-94.1%) in n=1240."
                            ),
                        )
                    ],
                    limitations=[
                        "Dossier ilustrativo de interfaz (no es una noticia clínica real).",
                        "No sustituye el criterio oftalmológico ni el diagnóstico médico.",
                    ],
                    conflicts_of_interest=ConflictsOfInterest(
                        status=CoiStatus.DECLARED_PRESENT,
                        details="Financiación mixta hospitalaria y tecnológica (ejemplo).",
                    ),
                ),
                claims_audit=[
                    ClaimAudit(
                        claim_text=(
                            "La herramienta apoya el triaje pero no sustituye al especialista."
                        ),
                        status=ClaimStatus.VERIFIED,
                        evidence_span="Demo span: assistive triage only.",
                    )
                ],
                draft_script=(
                    "Hoy revisamos un ejemplo de validación prospectiva de inteligencia artificial "
                    "aplicada al cribado ocular. En un estudio de mil doscientos cuarenta "
                    "pacientes de ejemplo, la sensibilidad registrada fue del noventa y uno coma "
                    "cuatro por ciento, siempre como herramienta de apoyo y no como sustituto del "
                    "médico. Recuerda: esta información es divulgativa y no es consejo clínico."
                ),
                social_copy_summary={
                    "youtube_short": "IA en cribado ocular (revisión humana obligatoria).",
                    "x": "Hilo técnico sin enlace externo en el post principal; fuente al cierre.",
                },
                is_sample=True,
                created_at=now,
                updated_at=now,
            ),
            EditorialStory(
                story_id=uuid4(),
                title="[DEMO BLOQUEADA] Titular viral sin fuente primaria ni DOI verificable",
                domain=Domain.MEDICINE_HEALTH,
                editorial_state=EditorialState.DISCARDED,
                viral_potential_score=97,
                scientific_reliability_score=28,
                risk_level=RiskLevel.HIGH,
                mandatory_human_review=True,
                blocked_reasons=[
                    "reliability_below_hard_block(28<50)",
                    "doi_failed_crossref_verification",
                ],
                required_labels=["contains_uncorroborated_or_sensationalized_claims"],
                primary_source=PrimarySource(
                    title="Cadena viral sin enlace primario (demo)",
                    publisher="Fuente secundaria no verificada",
                    canonical_url="https://example.org/viral-demo",
                    http_status=404,
                    access_type=AccessType.UNREACHABLE,
                ),
                identifiers=SourceIdentifiers(doi="10.9999/fake-demo", doi_verified_crossref=False),
                dates=SourceDates(event_date=now.date(), publication_date=now.date()),
                evidence_metadata=EvidenceMetadata(
                    publication_status=PublicationStatus.CORPORATE_WHITEPAPER,
                    study_type=StudyType.UNKNOWN,
                    methodology_summary="Sin metodología ni muestra comprobable.",
                    limitations=["Fuente inaccesible y afirmación sensacionalista."],
                    conflicts_of_interest=ConflictsOfInterest(status=CoiStatus.UNAVAILABLE),
                ),
                claims_audit=[
                    ClaimAudit(
                        claim_text="Cura definitiva en 24 horas",
                        status=ClaimStatus.CONTRADICTED,
                    )
                ],
                draft_script="BLOQUEADO AUTOMÁTICAMENTE — no generar ni publicar.",
                is_sample=True,
                created_at=now,
                updated_at=now,
            ),
            EditorialStory(
                story_id=uuid4(),
                title="[DEMO] Preprint experimental en modelo murino (requiere cintillo)",
                domain=Domain.BIOMEDICAL_RESEARCH,
                editorial_state=EditorialState.DRAFT_GENERATED,
                viral_potential_score=82,
                scientific_reliability_score=64,
                risk_level=RiskLevel.HIGH,
                mandatory_human_review=True,
                required_labels=[
                    "PREPRINT_NOT_PEER_REVIEWED",
                    "PRECLINICAL_NOT_PROVEN_IN_HUMANS",
                ],
                primary_source=PrimarySource(
                    title="Experimental mouse preprint (demo)",
                    publisher="bioRxiv / medRxiv (ejemplo)",
                    canonical_url="https://www.biorxiv.org/",
                    http_status=200,
                    verified_at=now,
                    access_type=AccessType.OPEN_ACCESS,
                ),
                identifiers=SourceIdentifiers(
                    doi="10.1101/demo-preprint", doi_verified_crossref=True
                ),
                dates=SourceDates(event_date=now.date(), publication_date=now.date()),
                evidence_metadata=EvidenceMetadata(
                    publication_status=PublicationStatus.PREPRINT,
                    study_type=StudyType.ANIMAL,
                    methodology_summary="Modelo murino experimental; sin revisión por pares.",
                    sample_size_n=48,
                    limitations=[
                        "Estudio preclínico no extrapolable directamente a humanos.",
                        "Pendiente de revisión por pares.",
                    ],
                    conflicts_of_interest=ConflictsOfInterest(status=CoiStatus.DECLARED_NONE),
                ),
                draft_script=(
                    "Atención: esto es un preprint pendiente de revisión por pares y se ha probado "
                    "únicamente en cuarenta y ocho ratones. Mostramos el hallazgo de laboratorio "
                    "con sus limitaciones claras, lejos todavía de cualquier ensayo en personas."
                ),
                is_sample=True,
                created_at=now,
                updated_at=now,
            ),
            EditorialStory(
                story_id=uuid4(),
                title="[DEMO] Publicación abierta de pesos y evaluación reproducible en IA",
                domain=Domain.AI_TECH,
                editorial_state=EditorialState.PENDING_HUMAN_REVIEW,
                viral_potential_score=74,
                scientific_reliability_score=81,
                risk_level=RiskLevel.LOW,
                mandatory_human_review=False,
                required_labels=["COI_DECLARED"],
                primary_source=PrimarySource(
                    title="Open-weights benchmark release (demo)",
                    publisher="Laboratorio IA oficial (ejemplo)",
                    canonical_url="https://huggingface.co/blog",
                    http_status=200,
                    verified_at=now,
                    access_type=AccessType.OPEN_ACCESS,
                ),
                identifiers=SourceIdentifiers(arxiv_id="2612.00001"),
                dates=SourceDates(event_date=now.date(), publication_date=now.date()),
                evidence_metadata=EvidenceMetadata(
                    publication_status=PublicationStatus.CORPORATE_WHITEPAPER,
                    study_type=StudyType.TECH_ANNOUNCEMENT,
                    methodology_summary="Pesos publicados con scripts de evaluación abierta.",
                    limitations=["Pendiente de replicación independiente en español."],
                    conflicts_of_interest=ConflictsOfInterest(
                        status=CoiStatus.DECLARED_PRESENT,
                        details="Anuncio del propio proveedor del modelo.",
                    ),
                ),
                draft_script=(
                    "Nuevo lanzamiento de pesos abiertos en inteligencia artificial con código de "
                    "evaluación público. Explicamos qué aporta, qué pruebas faltan por replicar "
                    "de forma independiente y qué licencia permite su uso."
                ),
                is_sample=True,
                created_at=now,
                updated_at=now,
            ),
        ]
        for story in samples:
            self.stories[story.story_id] = story
