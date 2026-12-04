"""Hybrid signal detector: regex/keyword pass, cross-posting planner check, and Gemini structured extraction."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import yaml
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from pipeline.models import LLMUsageStats, RawDocument, SignalMatch

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SIGNALS_CONFIG_PATH = PROJECT_ROOT / "config" / "signals.yaml"
DEFAULT_LLM_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "llm"

# Gemini 2.5 Flash primary, with automatic fallback if a key restricts 2.5-flash
GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_FALLBACK_MODEL = "gemini-3.5-flash-lite"
GEMINI_INPUT_COST_PER_1M = 0.30
GEMINI_OUTPUT_COST_PER_1M = 2.50

_PLANNER_ROLE_RE = re.compile(
    r"\b(production|supply|material|materials|demand|inventory|mrp|master)\s+(planner|scheduler)\b"
    r"|\bmaterials?\s+manager\b",
    re.IGNORECASE,
)

_RELEVANT_DOC_RE = re.compile(
    r"\b(supply chain|planner|planning|scheduler|scheduling|materials?|inventory|"
    r"procurement|buyer|purchasing|expedit|shortage|mrp|erp|kanban|pfep|safety stock|"
    r"s&op|operations|manufacturing|production|warehouse|logistics|supplier|vendor)\b",
    re.IGNORECASE,
)


class GeminiSignalItem(BaseModel):
    signal_id: str = Field(description="Exact signal id from the allowed list")
    evidence_quote: str = Field(
        description="Exact, word-for-word substring copied verbatim from the document text"
    )
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(description="Brief 1-sentence reason why this quote matches the signal")


class GeminiSignalResponse(BaseModel):
    signals: list[GeminiSignalItem] = Field(default_factory=list)


def load_signals_config(path: Path = SIGNALS_CONFIG_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _extract_verbatim_snippet(text: str, start: int, end: int, max_len: int = 260) -> str:
    """Extract a clean verbatim sentence/line containing [start:end] from text."""
    # Find sentence or line boundaries around the match
    left_candidates = [
        text.rfind("\n", 0, start),
        text.rfind(". ", 0, start),
        text.rfind("; ", 0, start),
    ]
    left = max(left_candidates)
    left = 0 if left == -1 else (left + 1 if text[left] == "\n" else left + 2)

    right_candidates = [
        idx
        for idx in (
            text.find("\n", end),
            text.find(". ", end),
            text.find("; ", end),
        )
        if idx != -1
    ]
    right = min(right_candidates) + 1 if right_candidates else len(text)
    snippet = text[left:right].strip()

    if len(snippet) > max_len:
        # Center window around match at word boundaries
        pad = (max_len - (end - start)) // 2
        w_start = max(0, start - max(40, pad))
        w_end = min(len(text), end + max(40, pad))
        if w_start > 0:
            next_sp = text.find(" ", w_start, start)
            if next_sp != -1:
                w_start = next_sp + 1
        if w_end < len(text):
            prev_sp = text.rfind(" ", end, w_end)
            if prev_sp != -1:
                w_end = prev_sp
        snippet = text[w_start:w_end].strip()

    return snippet


def _parse_iso_date(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        clean = value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        try:
            dt = datetime.strptime(value[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            return None


class SignalDetector:
    """Hybrid signal detector combining regex, cross-posting rules, and Gemini 2.5 Flash."""

    def __init__(
        self,
        config_path: Path = SIGNALS_CONFIG_PATH,
        cache_dir: Optional[Path] = None,
        use_cache: bool = True,
        max_llm_docs: int = 80,
        max_llm_docs_per_company: int = 3,
    ) -> None:
        cfg = load_signals_config(config_path)
        self.strength_weights: dict[str, float] = cfg.get("strength_weights", {})
        self.signals_cfg: list[dict[str, Any]] = cfg.get("signals", [])
        self.signals_by_id: dict[str, dict[str, Any]] = {
            s["id"]: s for s in self.signals_cfg
        }
        self.compiled_patterns: dict[str, list[re.Pattern[str]]] = {}
        for sig in self.signals_cfg:
            self.compiled_patterns[sig["id"]] = [
                re.compile(pat, re.IGNORECASE | re.DOTALL)
                for pat in sig.get("direct_patterns", [])
            ]

        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_LLM_CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.use_cache = use_cache
        self.max_llm_docs = max_llm_docs
        self.max_llm_docs_per_company = max_llm_docs_per_company
        self.api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self._client: Optional[genai.Client] = None
        self.active_model = os.getenv("GEMINI_MODEL", GEMINI_MODEL).strip() or GEMINI_MODEL
        self.llm_usage = LLMUsageStats(model=self.active_model)

    def _get_client(self) -> Optional[genai.Client]:
        if not self.api_key:
            return None
        if self._client is None:
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    def reset_usage(self) -> None:
        self.llm_usage = LLMUsageStats(model=self.active_model)

    def _build_signal_match(
        self,
        *,
        signal_id: str,
        doc: RawDocument,
        detection_mode: str,
        evidence_quote: str,
        confidence: float,
        rationale: Optional[str] = None,
    ) -> SignalMatch:
        sig_cfg = self.signals_by_id[signal_id]
        strength = sig_cfg["strength"]
        weight = float(sig_cfg.get("weight", self.strength_weights.get(strength, 1.0)))
        return SignalMatch(
            signal_id=signal_id,
            signal_name=sig_cfg["name"],
            strength=strength,
            weight=weight,
            detection_mode=detection_mode,  # type: ignore[arg-type]
            evidence_quote=evidence_quote,
            confidence=round(float(confidence), 3),
            stockly_modules=list(sig_cfg.get("stockly_modules", [])),
            source_type=doc.source_type,
            source_category=doc.source_category,
            source_url=doc.url,
            document_title=doc.title,
            published_date=doc.published_date,
            doc_id=doc.doc_id,
            verified=True,
            rationale=rationale,
        )

    def detect_direct(self, doc: RawDocument) -> list[SignalMatch]:
        """Fast regex/keyword pass for direct signal matches."""
        matches: list[SignalMatch] = []
        for sig_id, patterns in self.compiled_patterns.items():
            for pat in patterns:
                m = pat.search(doc.text)
                if m:
                    quote = _extract_verbatim_snippet(doc.text, m.start(), m.end())
                    matches.append(
                        self._build_signal_match(
                            signal_id=sig_id,
                            doc=doc,
                            detection_mode="Direct",
                            evidence_quote=quote,
                            confidence=0.92,
                            rationale=f"Direct pattern match for {self.signals_by_id[sig_id]['name']}",
                        )
                    )
                    break  # One direct match per signal per document
        return matches

    def detect_cross_posting_planner_difficulty(
        self, docs: list[RawDocument]
    ) -> list[SignalMatch]:
        """Detect difficulty_hiring_experienced_planners across postings per company."""
        signal_id = "difficulty_hiring_experienced_planners"
        if signal_id not in self.signals_by_id:
            return []

        company_planner_docs: dict[str, list[RawDocument]] = defaultdict(list)
        for doc in docs:
            if doc.source_category != "job_posting":
                continue
            if _PLANNER_ROLE_RE.search(doc.title):
                key = (doc.company_domain or doc.company_name).strip().lower()
                company_planner_docs[key].append(doc)

        results: list[SignalMatch] = []
        now = datetime.now(timezone.utc)

        for _, p_docs in company_planner_docs.items():
            aged_docs: list[tuple[RawDocument, int]] = []
            for d in p_docs:
                first_pub = _parse_iso_date(
                    (d.metadata or {}).get("first_published") or d.published_date
                )
                updated = _parse_iso_date((d.metadata or {}).get("updated_at")) or now
                if first_pub:
                    age_days = (now - first_pub).days
                    repost_span = (updated - first_pub).days
                    if age_days > 90 or repost_span > 90:
                        aged_docs.append((d, max(age_days, repost_span)))

            if len(p_docs) >= 2:
                anchor = p_docs[0]
                titles = "; ".join(d.title for d in p_docs[:4])
                results.append(
                    self._build_signal_match(
                        signal_id=signal_id,
                        doc=anchor,
                        detection_mode="Cross-Posting",
                        evidence_quote=anchor.title,
                        confidence=0.88,
                        rationale=(
                            f"{len(p_docs)} planner roles open simultaneously ({titles})"
                        ),
                    )
                )
            elif aged_docs:
                anchor, days = aged_docs[0]
                results.append(
                    self._build_signal_match(
                        signal_id=signal_id,
                        doc=anchor,
                        detection_mode="Cross-Posting",
                        evidence_quote=anchor.title,
                        confidence=0.85,
                        rationale=f"Planner role open/reposted for {days} days (>90 days)",
                    )
                )

        return results

    def _build_llm_prompt(self, doc: RawDocument, already_detected: set[str]) -> str:
        signal_lines: list[str] = []
        for s in self.signals_cfg:
            if s["id"] in already_detected:
                continue
            cues = " | ".join(s.get("indirect_cues", []))
            signal_lines.append(
                f"- {s['id']} ({s['strength']}): {s['description']} Cues: {cues}"
            )

        truncated_text = doc.text[:6000]
        return (
            "You are analyzing a manufacturing company's public document (job posting or SEC filing) "
            "for indirect buying signals for Stockly (an inventory & supply chain planning platform).\n\n"
            "Available signal IDs (only choose from this exact list):\n"
            + "\n".join(signal_lines)
            + "\n\nSTRICT RULES:\n"
            "1. Only report signals genuinely evidenced by the text (do not guess or stretch generic boilerplate).\n"
            "2. For every signal, `evidence_quote` MUST be copied VERBATIM word-for-word from the Document Text below.\n"
            "3. Keep `evidence_quote` concise (1-2 sentences, <= 240 chars) and exact.\n"
            "4. If no clear signals exist, return an empty list.\n\n"
            f"Company: {doc.company_name}\n"
            f"Document Title: {doc.title}\n"
            f"Source Type: {doc.source_type}\n\n"
            f"Document Text:\n{truncated_text}"
        )

    def _llm_cache_path(self, doc: RawDocument, already_detected: set[str]) -> Path:
        key_data = {
            "model": GEMINI_MODEL,
            "doc_id": doc.doc_id,
            "text_hash": hashlib.sha256(doc.text[:6000].encode("utf-8")).hexdigest(),
            "skip": sorted(already_detected),
        }
        digest = hashlib.sha256(
            json.dumps(key_data, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def detect_indirect_gemini(
        self, doc: RawDocument, already_detected: set[str]
    ) -> list[SignalMatch]:
        """Run Gemini 2.5 Flash structured extraction for indirect signals."""
        cache_path = self._llm_cache_path(doc, already_detected)
        if self.use_cache and cache_path.exists():
            try:
                with cache_path.open("r", encoding="utf-8") as f:
                    cached = json.load(f)
                self.llm_usage.cache_hits += 1
                items = cached.get("signals", [])
                return [
                    self._build_signal_match(
                        signal_id=it["signal_id"],
                        doc=doc,
                        detection_mode="Indirect",
                        evidence_quote=it["evidence_quote"],
                        confidence=it.get("confidence", 0.75),
                        rationale=it.get("rationale"),
                    )
                    for it in items
                    if it.get("signal_id") in self.signals_by_id
                ]
            except Exception:
                pass

        client = self._get_client()
        if client is None:
            return []

        prompt = self._build_llm_prompt(doc, already_detected)
        try:
            response = None
            for attempt in range(3):
                try:
                    response = client.models.generate_content(
                        model=self.active_model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=GeminiSignalResponse,
                            temperature=0.1,
                        ),
                    )
                    break
                except Exception as inner_exc:
                    err_str = str(inner_exc)
                    if (
                        ("404" in err_str or "NOT_FOUND" in err_str)
                        and self.active_model != GEMINI_FALLBACK_MODEL
                    ):
                        self.active_model = GEMINI_FALLBACK_MODEL
                        self.llm_usage.model = self.active_model
                        continue
                    if ("429" in err_str or "RESOURCE_EXHAUSTED" in err_str) and attempt < 2:
                        time.sleep(2.0 * (attempt + 1))
                        continue
                    raise
            if response is None:
                raise RuntimeError("Empty Gemini response")
            self.llm_usage.calls_made += 1

            usage = getattr(response, "usage_metadata", None)
            in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
            out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
            self.llm_usage.input_tokens += in_tok
            self.llm_usage.output_tokens += out_tok
            self.llm_usage.estimated_cost_usd = round(
                (self.llm_usage.input_tokens / 1_000_000) * GEMINI_INPUT_COST_PER_1M
                + (self.llm_usage.output_tokens / 1_000_000) * GEMINI_OUTPUT_COST_PER_1M,
                6,
            )

            parsed: Optional[GeminiSignalResponse] = getattr(response, "parsed", None)
            if parsed is None and getattr(response, "text", None):
                parsed = GeminiSignalResponse.model_validate_json(response.text)

            raw_items = [item.model_dump() for item in (parsed.signals if parsed else [])]
            if self.use_cache:
                try:
                    with cache_path.open("w", encoding="utf-8") as f:
                        json.dump({"signals": raw_items}, f, indent=2)
                except Exception:
                    pass

            matches: list[SignalMatch] = []
            for item in raw_items:
                sig_id = item.get("signal_id", "")
                if sig_id not in self.signals_by_id or sig_id in already_detected:
                    continue
                matches.append(
                    self._build_signal_match(
                        signal_id=sig_id,
                        doc=doc,
                        detection_mode="Indirect",
                        evidence_quote=item.get("evidence_quote", ""),
                        confidence=float(item.get("confidence", 0.75)),
                        rationale=item.get("rationale"),
                    )
                )
            return matches
        except Exception:
            self.llm_usage.errors += 1
            return []

    def detect_batch(
        self, docs: list[RawDocument], *, use_llm: bool = True
    ) -> list[SignalMatch]:
        """Run full hybrid detection over a batch of documents."""
        all_matches: list[SignalMatch] = []
        direct_by_doc: dict[str, set[str]] = defaultdict(set)

        # Pass 1: Fast regex/keyword pass across all documents
        for doc in docs:
            d_matches = self.detect_direct(doc)
            for m in d_matches:
                direct_by_doc[doc.doc_id].add(m.signal_id)
            all_matches.extend(d_matches)

        # Pass 2: Cross-posting planner difficulty check
        cross_matches = self.detect_cross_posting_planner_difficulty(docs)
        for m in cross_matches:
            direct_by_doc[m.doc_id].add(m.signal_id)
        all_matches.extend(cross_matches)

        # Pass 3: Gemini structured outputs balanced round-robin across companies
        if use_llm and self.api_key:
            relevant_docs = [
                d
                for d in docs
                if d.source_category == "sec_filing"
                or _RELEVANT_DOC_RE.search(f"{d.title}\n{d.text[:1200]}")
            ]
            # Prioritize SEC filings and planner/materials/supply chain titles per company
            by_company: dict[str, list[RawDocument]] = defaultdict(list)
            for d in relevant_docs:
                comp_key = (d.company_domain or d.company_name).strip().lower()
                by_company[comp_key].append(d)

            for comp_docs in by_company.values():
                comp_docs.sort(
                    key=lambda d: (
                        0 if d.source_category == "sec_filing" else 1,
                        0 if _PLANNER_ROLE_RE.search(d.title) else 1,
                    )
                )

            selected_docs: list[RawDocument] = []
            for round_idx in range(self.max_llm_docs_per_company):
                for comp_key in sorted(by_company.keys()):
                    comp_docs = by_company[comp_key]
                    if round_idx < len(comp_docs):
                        selected_docs.append(comp_docs[round_idx])
                        if len(selected_docs) >= self.max_llm_docs:
                            break
                if len(selected_docs) >= self.max_llm_docs:
                    break

            for doc in selected_docs:
                indirect = self.detect_indirect_gemini(doc, direct_by_doc[doc.doc_id])
                all_matches.extend(indirect)

        return all_matches
