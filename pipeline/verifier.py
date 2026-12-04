"""Hard guardrail verifier ensuring every evidence quote appears verbatim in raw text."""

from __future__ import annotations

import re
from typing import Iterable

from pipeline.models import RawDocument, SignalMatch

_WS_RE = re.compile(r"\s+")


def normalize_for_verification(text: str) -> str:
    """Normalize whitespace and case for strict substring verification."""
    if not text:
        return ""
    return _WS_RE.sub(" ", text).strip().lower()


def verify_quote_in_text(evidence_quote: str, raw_text: str, min_length: int = 8) -> bool:
    """Return True iff normalized evidence_quote appears word-for-word in normalized raw_text."""
    norm_quote = normalize_for_verification(evidence_quote)
    if len(norm_quote) < min_length:
        return False
    norm_text = normalize_for_verification(raw_text)
    return norm_quote in norm_text


def verify_signals(
    signals: Iterable[SignalMatch],
    docs_by_id: dict[str, RawDocument],
) -> tuple[list[SignalMatch], list[SignalMatch]]:
    """Filter signals, dropping any match whose evidence_quote fails verbatim verification."""
    verified: list[SignalMatch] = []
    dropped: list[SignalMatch] = []

    for sig in signals:
        doc = docs_by_id.get(sig.doc_id)
        if doc is None:
            dropped.append(sig.model_copy(update={"verified": False}))
            continue

        if verify_quote_in_text(sig.evidence_quote, doc.text):
            verified.append(sig.model_copy(update={"verified": True}))
        else:
            dropped.append(sig.model_copy(update={"verified": False}))

    return verified, dropped
