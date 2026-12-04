"""End-to-end scan orchestrator and persistent state store for Stockly Signal Radar."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Optional

from connectors.adzuna import AdzunaConnector
from connectors.ats_boards import ATSBoardsConnector
from connectors.sec_edgar import SecEdgarConnector
from pipeline.detector import SignalDetector
from pipeline.models import (
    CompanyRecord,
    ConnectorStats,
    RawDocument,
    RunLog,
    ScanRequest,
    ScanResponse,
)
from pipeline.resolver import CompanyResolver
from pipeline.sales_handoff import generate_sales_handoff
from pipeline.scorer import score_company
from pipeline.verifier import verify_signals

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
STATE_FILE = DATA_DIR / "state.json"


class StateStore:
    """Thread-safe / simple JSON persistence for companies and run logs."""

    def __init__(self, state_path: Path = STATE_FILE) -> None:
        self.state_path = Path(state_path)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> tuple[dict[str, CompanyRecord], list[RunLog]]:
        if not self.state_path.exists():
            return {}, []
        try:
            with self.state_path.open("r", encoding="utf-8") as f:
                raw = json.load(f)
            companies = {
                cid: CompanyRecord.model_validate(cdata)
                for cid, cdata in (raw.get("companies") or {}).items()
            }
            logs = [RunLog.model_validate(l) for l in (raw.get("logs") or [])]
            return companies, logs
        except Exception:
            return {}, []

    def save(self, companies: dict[str, CompanyRecord], logs: list[RunLog]) -> None:
        payload = {
            "companies": {cid: c.model_dump() for cid, c in companies.items()},
            "logs": [l.model_dump() for l in logs[-50:]],
        }
        with self.state_path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)


def run_scan(
    request: ScanRequest,
    *,
    state_store: Optional[StateStore] = None,
) -> ScanResponse:
    """Execute a full scan or single-domain lookup across connectors and pipeline stages."""
    t0 = time.perf_counter()
    store = state_store or StateStore()
    run_id = uuid.uuid4().hex[:10]
    mode = "domain_lookup" if request.domain else "scan"

    docs: list[RawDocument] = []
    connector_stats: list[ConnectorStats] = []

    if "ats" in request.sources:
        ats = ATSBoardsConnector(use_cache=request.use_cache)
        ats_docs = ats.fetch(
            companies=request.companies,
            domain=request.domain,
            max_companies=request.max_ats_companies,
        )
        docs.extend(ats_docs)
        connector_stats.append(ats.stats)

    if "adzuna" in request.sources:
        adzuna = AdzunaConnector(use_cache=request.use_cache)
        adzuna_docs = adzuna.fetch(
            query=request.query,
            companies=request.companies,
            domain=request.domain,
        )
        docs.extend(adzuna_docs)
        connector_stats.append(adzuna.stats)

    if "sec_edgar" in request.sources:
        edgar = SecEdgarConnector(use_cache=request.use_cache)
        edgar_docs = edgar.fetch(
            companies=request.companies,
            domain=request.domain,
            max_results=request.max_sec_results,
        )
        docs.extend(edgar_docs)
        connector_stats.append(edgar.stats)

    docs_by_id = {d.doc_id: d for d in docs}

    detector = SignalDetector(
        use_cache=request.use_cache,
        max_llm_docs=request.max_llm_docs,
    )
    raw_matches = detector.detect_batch(docs, use_llm=request.use_llm)

    verified_matches, dropped_matches = verify_signals(raw_matches, docs_by_id)

    resolver = CompanyResolver()
    resolved_companies, filtered_out = resolver.resolve_and_merge(docs, verified_matches)

    scored_companies = [
        generate_sales_handoff(score_company(c)) for c in resolved_companies
    ]
    scored_companies.sort(key=lambda c: c.score, reverse=True)

    # Merge into persisted state store
    existing_companies, existing_logs = store.load()
    for comp in scored_companies:
        existing_companies[comp.company_id] = comp

    duration = round(time.perf_counter() - t0, 2)
    run_log = RunLog(
        run_id=run_id,
        mode=mode,
        query=request.query,
        region=request.region,
        target_domain=request.domain,
        target_companies=request.companies or [],
        sources_enabled=list(request.sources),
        connector_stats=connector_stats,
        total_docs_fetched=sum(s.docs_fetched for s in connector_stats),
        total_cache_hits=sum(s.cache_hits for s in connector_stats),
        total_requests_made=sum(s.requests_made for s in connector_stats),
        total_errors=sum(s.errors for s in connector_stats),
        total_retries=sum(s.retries for s in connector_stats),
        signals_detected_raw=len(raw_matches),
        signals_verified=len(verified_matches),
        signals_dropped_unverified=len(dropped_matches),
        companies_matched=len(scored_companies),
        companies_filtered_out=filtered_out,
        llm_usage=detector.llm_usage,
        duration_seconds=duration,
    )
    existing_logs.append(run_log)
    store.save(existing_companies, existing_logs)

    return ScanResponse(
        run_log=run_log,
        companies_count=len(scored_companies),
        companies=scored_companies,
    )
