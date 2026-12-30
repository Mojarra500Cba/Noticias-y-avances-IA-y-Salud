from __future__ import annotations

import re

from app.schemas import GroundingCheckRequest, GroundingCheckResponse

# Matches quantitative figures commonly hallucinated in AI/medical news:
# percentages, n= sample sizes, p-values, decimals with units, mg/ml/µg dosages.
QUANTITATIVE_PATTERN = re.compile(
    r"(?:"
    r"\bn\s*=\s*\d+(?:[.,]\d+)?"
    r"|\bp\s*[<>=]\s*0?[.,]\d+"
    r"|\b\d+(?:[.,]\d+)?\s*%"
    r"|\b\d+(?:[.,]\d+)?\s*(?:mg|mcg|µg|ml|g/dl|mmhg)\b"
    r")",
    re.IGNORECASE,
)

WORD_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)


def _normalize_numeric_token(token: str) -> str:
    """Normalize whitespace and decimal commas/dots for ES/EN numeric comparison."""
    compact = re.sub(r"\s+", "", token.lower())
    return compact.replace(",", ".")


def _tokenize_words(text: str) -> list[str]:
    return [match.group(0).lower() for match in WORD_PATTERN.finditer(text)]


def find_ungrounded_numbers(draft_text: str, evidence_spans: list[str]) -> list[str]:
    """Return quantitative figures in draft_text absent from provided evidence_spans."""
    corpus = {
        _normalize_numeric_token(m.group(0))
        for span in evidence_spans
        for m in QUANTITATIVE_PATTERN.finditer(span)
    }
    ungrounded: list[str] = []
    seen: set[str] = set()
    for match in QUANTITATIVE_PATTERN.finditer(draft_text):
        raw = match.group(0).strip()
        norm = _normalize_numeric_token(raw)
        if norm not in corpus and norm not in seen:
            ungrounded.append(raw)
            seen.add(norm)
    return ungrounded


def find_plagiarized_spans(
    draft_text: str, reference_texts: list[str], max_ngram_words: int = 12
) -> list[str]:
    """Detect verbatim consecutive word overlaps exceeding max_ngram_words."""
    if not reference_texts:
        return []

    ref_ngrams: set[tuple[str, ...]] = set()
    for ref in reference_texts:
        tokens = _tokenize_words(ref)
        if len(tokens) >= max_ngram_words:
            for i in range(len(tokens) - max_ngram_words + 1):
                ref_ngrams.add(tuple(tokens[i : i + max_ngram_words]))

    draft_tokens = _tokenize_words(draft_text)
    if len(draft_tokens) < max_ngram_words:
        return []

    hits: list[str] = []
    seen: set[tuple[str, ...]] = set()
    for i in range(len(draft_tokens) - max_ngram_words + 1):
        ngram = tuple(draft_tokens[i : i + max_ngram_words])
        if ngram in ref_ngrams and ngram not in seen:
            hits.append(" ".join(ngram))
            seen.add(ngram)
    return hits


def run_grounding_check(req: GroundingCheckRequest) -> GroundingCheckResponse:
    ungrounded = find_ungrounded_numbers(req.draft_text, req.evidence_spans)
    plagiarized = find_plagiarized_spans(
        req.draft_text, req.reference_texts, req.max_ngram_words
    )
    return GroundingCheckResponse(
        passed=not ungrounded and not plagiarized,
        ungrounded_numbers=ungrounded,
        plagiarized_spans=plagiarized,
    )
