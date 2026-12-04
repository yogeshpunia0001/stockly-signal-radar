"""FastAPI backend for Stockly Signal Radar."""

from __future__ import annotations

import csv
import io
import json
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from pipeline.models import CompanyRecord, RunLog, ScanRequest, ScanResponse
from pipeline.orchestrator import StateStore, run_scan

app = FastAPI(
    title="Stockly Signal Radar API",
    description="Manufacturing buying-signal detection, verification, scoring, and sales handoff API.",
    version="1.0.0",
)

state_store = StateStore()


def _filter_companies(
    companies: list[CompanyRecord],
    *,
    tier: Optional[str] = None,
    signal_id: Optional[str] = None,
    source_type: Optional[str] = None,
) -> list[CompanyRecord]:
    filtered = companies
    if tier and tier != "All":
        filtered = [c for c in filtered if c.tier.lower() == tier.lower()]
    if signal_id and signal_id != "All":
        filtered = [
            c for c in filtered if any(s.signal_id == signal_id for s in c.signals)
        ]
    if source_type and source_type != "All":
        filtered = [
            c
            for c in filtered
            if source_type.lower() in [st.lower() for st in c.source_types]
        ]
    return sorted(filtered, key=lambda c: c.score, reverse=True)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/scan", response_model=ScanResponse)
def post_scan(payload: ScanRequest) -> ScanResponse:
    """Run an on-demand market scan or single-domain lookup."""
    return run_scan(payload, state_store=state_store)


@app.get("/companies", response_model=list[CompanyRecord])
def get_companies(
    tier: Optional[str] = Query(default=None),
    signal_id: Optional[str] = Query(default=None),
    source_type: Optional[str] = Query(default=None),
) -> list[CompanyRecord]:
    """Return ranked companies from the latest persisted state."""
    companies_map, _ = state_store.load()
    return _filter_companies(
        list(companies_map.values()),
        tier=tier,
        signal_id=signal_id,
        source_type=source_type,
    )


@app.get("/companies/{company_id}", response_model=CompanyRecord)
def get_company(company_id: str) -> CompanyRecord:
    """Return full signal, breakdown, and sales handoff details for a single company."""
    companies_map, _ = state_store.load()
    comp = companies_map.get(company_id)
    if not comp:
        raise HTTPException(status_code=404, detail=f"Company '{company_id}' not found")
    return comp


@app.get("/export/csv")
def export_csv(
    tier: Optional[str] = Query(default=None),
    signal_id: Optional[str] = Query(default=None),
    source_type: Optional[str] = Query(default=None),
) -> StreamingResponse:
    """Export ranked companies to CSV."""
    companies_map, _ = state_store.load()
    rows = _filter_companies(
        list(companies_map.values()),
        tier=tier,
        signal_id=signal_id,
        source_type=source_type,
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "company_id",
            "canonical_name",
            "domain",
            "tier",
            "score",
            "distinct_signals",
            "total_signal_hits",
            "source_types",
            "latest_signal_date",
            "buyer_persona",
            "recommended_modules",
            "top_signal_id",
            "top_evidence_quote",
            "outreach_angle",
        ]
    )
    for c in rows:
        handoff = c.sales_handoff
        writer.writerow(
            [
                c.company_id,
                c.canonical_name,
                c.domain or "",
                c.tier,
                c.score,
                c.score_breakdown.distinct_signal_count,
                len(c.signals),
                "|".join(c.source_types),
                c.latest_signal_date or "",
                handoff.buyer_persona if handoff else "",
                "|".join(handoff.recommended_modules) if handoff else "",
                handoff.top_signal_id if handoff else "",
                handoff.top_evidence_quote if handoff else "",
                handoff.outreach_angle if handoff else "",
            ]
        )

    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=stockly_signal_radar.csv"},
    )


@app.get("/export/json")
def export_json(
    tier: Optional[str] = Query(default=None),
    signal_id: Optional[str] = Query(default=None),
    source_type: Optional[str] = Query(default=None),
) -> Response:
    """Export ranked companies to JSON."""
    companies_map, _ = state_store.load()
    rows = _filter_companies(
        list(companies_map.values()),
        tier=tier,
        signal_id=signal_id,
        source_type=source_type,
    )
    content = json.dumps([c.model_dump() for c in rows], indent=2, ensure_ascii=False)
    return Response(
        content=content,
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=stockly_signal_radar.json"},
    )


@app.get("/logs", response_model=list[RunLog])
def get_logs() -> list[RunLog]:
    """Return scan run observability and cost logs (newest first)."""
    _, logs = state_store.load()
    return list(reversed(logs))
