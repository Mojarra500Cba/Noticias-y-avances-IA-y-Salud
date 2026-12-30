from app.grounding import run_grounding_check
from app.schemas import GroundingCheckRequest


def test_grounding_accepts_exact_and_comma_decimal_numbers() -> None:
    req = GroundingCheckRequest(
        draft_text="En un ensayo con n=1240 pacientes, la eficacia fue del 14,5% (p<0.01).",
        evidence_spans=[
            "Randomized cohort (n = 1240) achieved 14.5% absolute reduction, p < 0.01."
        ],
    )
    res = run_grounding_check(req)
    assert res.passed is True
    assert res.ungrounded_numbers == []


def test_grounding_flags_hallucinated_percentage_and_dosage() -> None:
    req = GroundingCheckRequest(
        draft_text="Una dosis de 500 mg logró una mejora del 87% en el grupo tratado.",
        evidence_spans=["Se evaluaron 200 participantes con una mejora del 12%."],
    )
    res = run_grounding_check(req)
    assert res.passed is False
    assert "500 mg" in res.ungrounded_numbers
    assert "87%" in res.ungrounded_numbers


def test_plagiarism_detects_long_verbatim_overlap() -> None:
    source = (
        "Los investigadores concluyeron que el nuevo modelo multimodal "
        "mejora la detección temprana de lesiones pulmonares en radiografías torácicas."
    )
    draft = (
        "Resumen: Los investigadores concluyeron que el nuevo modelo multimodal "
        "mejora la detección temprana de lesiones pulmonares en radiografías torácicas."
    )
    req = GroundingCheckRequest(
        draft_text=draft,
        evidence_spans=[source],
        reference_texts=[source],
        max_ngram_words=10,
    )
    res = run_grounding_check(req)
    assert res.passed is False
    assert len(res.plagiarized_spans) >= 1
