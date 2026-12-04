"""Streamlit dashboard for Stockly Signal Radar."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Optional

import pandas as pd
import requests
import streamlit as st
import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.models import CompanyRecord, RunLog, ScanRequest  # noqa: E402
from pipeline.orchestrator import StateStore, run_scan  # noqa: E402

SIGNALS_CONFIG_PATH = PROJECT_ROOT / "config" / "signals.yaml"
DEFAULT_API_URL = os.getenv("SIGNAL_RADAR_API_URL", "http://127.0.0.1:8000")


@st.cache_data
def load_signal_definitions() -> list[dict[str, Any]]:
    with SIGNALS_CONFIG_PATH.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f).get("signals", [])


def api_is_alive(api_url: str) -> bool:
    try:
        r = requests.get(f"{api_url.rstrip('/')}/health", timeout=1.5)
        return r.status_code == 200
    except Exception:
        return False


def execute_scan(api_url: str, use_api: bool, req: ScanRequest) -> dict[str, Any]:
    if use_api:
        resp = requests.post(
            f"{api_url.rstrip('/')}/scan",
            json=req.model_dump(),
            timeout=180,
        )
        resp.raise_for_status()
        return resp.json()
    res = run_scan(req, state_store=StateStore())
    return res.model_dump()


def fetch_companies(
    api_url: str,
    use_api: bool,
    tier: Optional[str] = None,
    signal_id: Optional[str] = None,
    source_type: Optional[str] = None,
) -> list[CompanyRecord]:
    if use_api:
        params: dict[str, str] = {}
        if tier and tier != "All":
            params["tier"] = tier
        if signal_id and signal_id != "All":
            params["signal_id"] = signal_id
        if source_type and source_type != "All":
            params["source_type"] = source_type
        resp = requests.get(f"{api_url.rstrip('/')}/companies", params=params, timeout=15)
        resp.raise_for_status()
        return [CompanyRecord.model_validate(item) for item in resp.json()]

    companies_map, _ = StateStore().load()
    rows = list(companies_map.values())
    if tier and tier != "All":
        rows = [c for c in rows if c.tier == tier]
    if signal_id and signal_id != "All":
        rows = [c for c in rows if any(s.signal_id == signal_id for s in c.signals)]
    if source_type and source_type != "All":
        rows = [c for c in rows if source_type in c.source_types]
    return sorted(rows, key=lambda c: c.score, reverse=True)


def fetch_logs(api_url: str, use_api: bool) -> list[RunLog]:
    if use_api:
        resp = requests.get(f"{api_url.rstrip('/')}/logs", timeout=15)
        resp.raise_for_status()
        return [RunLog.model_validate(item) for item in resp.json()]
    _, logs = StateStore().load()
    return list(reversed(logs))


def fetch_export_bytes(
    api_url: str,
    use_api: bool,
    fmt: str,
    companies: list[CompanyRecord],
    tier: str,
    signal_id: str,
    source_type: str,
) -> bytes:
    if use_api:
        params: dict[str, str] = {}
        if tier != "All":
            params["tier"] = tier
        if signal_id != "All":
            params["signal_id"] = signal_id
        if source_type != "All":
            params["source_type"] = source_type
        resp = requests.get(
            f"{api_url.rstrip('/')}/export/{fmt}", params=params, timeout=15
        )
        resp.raise_for_status()
        return resp.content

    if fmt == "json":
        import json

        return json.dumps([c.model_dump() for c in companies], indent=2).encode("utf-8")

    rows = []
    for c in companies:
        h = c.sales_handoff
        rows.append(
            {
                "company_id": c.company_id,
                "canonical_name": c.canonical_name,
                "domain": c.domain or "",
                "tier": c.tier,
                "score": c.score,
                "distinct_signals": c.score_breakdown.distinct_signal_count,
                "total_signal_hits": len(c.signals),
                "source_types": "|".join(c.source_types),
                "latest_signal_date": c.latest_signal_date or "",
                "buyer_persona": h.buyer_persona if h else "",
                "outreach_angle": h.outreach_angle if h else "",
            }
        )
    return pd.DataFrame(rows).to_csv(index=False).encode("utf-8")


def main() -> None:
    st.set_page_config(
        page_title="Stockly Signal Radar",
        page_icon="📡",
        layout="wide",
    )

    st.title("Stockly Signal Radar")
    st.caption(
        "Evidence-verified buying signal radar for US manufacturing accounts (ATS Boards, Adzuna, SEC EDGAR + Gemini 2.5 Flash)."
    )

    # Sidebar configuration
    with st.sidebar:
        st.header("Backend Connection")
        api_url = st.text_input("FastAPI Base URL", value=DEFAULT_API_URL)
        live_api = api_is_alive(api_url)
        if live_api:
            st.success("Connected to FastAPI backend")
        else:
            st.warning(
                "FastAPI backend offline — using direct local pipeline fallback. "
                "Start API with: `uvicorn api.main:app --reload`"
            )

        st.divider()
        st.markdown("**ICP Defaults**")
        st.markdown("- NAICS: `31-33` (Manufacturing)\n- Country: `US`\n- Employees: `50 – 5,000`")

    # 1) Scan Runner Panel
    st.subheader("1. Scan Runner")
    scan_tab, lookup_tab = st.tabs(["On-Demand Market Scan", "Single-Company Domain Lookup"])

    with scan_tab:
        c1, c2, c3 = st.columns([2, 1, 2])
        with c1:
            query = st.text_input(
                "Search Query (Adzuna / Context)",
                value="supply chain planner manufacturing",
            )
            companies_raw = st.text_input(
                "Optional Specific Companies (comma-separated)",
                placeholder="e.g. Formlabs, Anduril, Rivian",
            )
        with c2:
            region = st.text_input("Region", value="US")
            max_ats = st.slider("Max ATS Seed Companies", min_value=3, max_value=55, value=15)
        with c3:
            sources = st.multiselect(
                "Sources",
                options=["ats", "adzuna", "sec_edgar"],
                default=["ats", "sec_edgar"],
            )
            col_a, col_b = st.columns(2)
            with col_a:
                use_llm = st.checkbox("Use Gemini 2.5 Flash (Indirect)", value=True)
            with col_b:
                use_cache = st.checkbox("Use Disk Cache", value=True)

        if st.button("Run Market Scan", type="primary", use_container_width=False):
            comp_list = (
                [x.strip() for x in companies_raw.split(",") if x.strip()]
                if companies_raw.strip()
                else None
            )
            req = ScanRequest(
                query=query,
                region=region,
                companies=comp_list,
                sources=sources or ["ats"],
                use_llm=use_llm,
                max_ats_companies=max_ats,
                use_cache=use_cache,
            )
            with st.spinner("Fetching sources, detecting signals, verifying verbatim quotes, and scoring..."):
                try:
                    result = execute_scan(api_url, live_api, req)
                    rl = result["run_log"]
                    st.success(
                        f"Scan `{rl['run_id']}` complete in {rl['duration_seconds']}s — "
                        f"{rl['companies_matched']} qualified companies, "
                        f"{rl['signals_verified']} verified signals "
                        f"({rl['signals_dropped_unverified']} unverified dropped)."
                    )
                except Exception as exc:
                    st.error(f"Scan failed: {exc}")

    with lookup_tab:
        lc1, lc2, lc3 = st.columns([2, 2, 1])
        with lc1:
            domain_input = st.text_input(
                "Company Domain",
                placeholder="e.g. formlabs.com, anduril.com, firstsolar.com",
            )
        with lc2:
            lookup_sources = st.multiselect(
                "Lookup Sources",
                options=["ats", "adzuna", "sec_edgar"],
                default=["ats", "sec_edgar"],
                key="lookup_sources",
            )
        with lc3:
            lookup_llm = st.checkbox("Gemini Indirect", value=True, key="lookup_llm")
            lookup_cache = st.checkbox("Disk Cache", value=True, key="lookup_cache")

        if st.button("Lookup Domain", type="primary"):
            if not domain_input.strip():
                st.warning("Enter a domain such as formlabs.com")
            else:
                req = ScanRequest(
                    domain=domain_input.strip(),
                    sources=lookup_sources or ["ats"],
                    use_llm=lookup_llm,
                    use_cache=lookup_cache,
                )
                with st.spinner(f"Looking up {domain_input.strip()}..."):
                    try:
                        result = execute_scan(api_url, live_api, req)
                        rl = result["run_log"]
                        st.success(
                            f"Lookup `{rl['run_id']}` finished in {rl['duration_seconds']}s — "
                            f"{rl['companies_matched']} company profile(s) updated."
                        )
                    except Exception as exc:
                        st.error(f"Lookup failed: {exc}")

    st.divider()

    # 2) Ranked Company Leaderboard
    st.subheader("2. Ranked Company Leaderboard")
    signal_defs = load_signal_definitions()
    signal_options = ["All"] + [s["id"] for s in signal_defs]

    f1, f2, f3, f4, f5 = st.columns([1, 2, 1, 1, 1])
    with f1:
        tier_filter = st.selectbox("Tier", ["All", "Hot", "Warm", "Watch", "Cold"])
    with f2:
        signal_filter = st.selectbox("Signal", signal_options)
    with f3:
        source_filter = st.selectbox(
            "Source Type", ["All", "greenhouse", "lever", "adzuna", "sec_edgar"]
        )

    companies = fetch_companies(
        api_url,
        live_api,
        tier=tier_filter,
        signal_id=signal_filter,
        source_type=source_filter,
    )

    with f4:
        csv_bytes = fetch_export_bytes(
            api_url, live_api, "csv", companies, tier_filter, signal_filter, source_filter
        )
        st.download_button(
            "Download CSV",
            data=csv_bytes,
            file_name="stockly_signal_radar.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with f5:
        json_bytes = fetch_export_bytes(
            api_url, live_api, "json", companies, tier_filter, signal_filter, source_filter
        )
        st.download_button(
            "Download JSON",
            data=json_bytes,
            file_name="stockly_signal_radar.json",
            mime="application/json",
            use_container_width=True,
        )

    if not companies:
        st.info("No qualified companies matched yet. Run a scan or domain lookup above to populate the leaderboard.")
    else:
        leaderboard_rows = []
        for idx, c in enumerate(companies, start=1):
            top_mods = (
                ", ".join(c.sales_handoff.recommended_modules[:2])
                if c.sales_handoff
                else ""
            )
            leaderboard_rows.append(
                {
                    "Rank": idx,
                    "Company": c.canonical_name,
                    "Domain": c.domain or "",
                    "Tier": c.tier,
                    "Score": c.score,
                    "Distinct Signals": c.score_breakdown.distinct_signal_count,
                    "Evidence Hits": len(c.signals),
                    "Sources": ", ".join(c.source_types),
                    "Latest Signal": c.latest_signal_date or "N/A",
                    "Buyer Persona": c.sales_handoff.buyer_persona if c.sales_handoff else "",
                    "Top Modules": top_mods,
                }
            )
        st.dataframe(
            pd.DataFrame(leaderboard_rows),
            use_container_width=True,
            hide_index=True,
        )

        # 3) Company Drill-Down View
        st.divider()
        st.subheader("3. Company Drill-Down & Sales Handoff")
        options_map = {
            f"{c.canonical_name} ({c.tier} • {c.score} pts • {c.domain})": c
            for c in companies
        }
        selected_label = st.selectbox("Select Company", list(options_map.keys()))
        comp = options_map[selected_label]

        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Tier", comp.tier)
        m2.metric("Total Score", comp.score)
        m3.metric("Distinct Signals", comp.score_breakdown.distinct_signal_count)
        m4.metric("Verified Hits", len(comp.signals))
        m5.metric("Docs Analyzed", comp.docs_analyzed)

        if comp.sales_handoff:
            sh = comp.sales_handoff
            st.markdown("#### Sales Handoff")
            sc1, sc2 = st.columns([1, 2])
            with sc1:
                st.markdown(f"**Primary Buyer Persona:** {sh.buyer_persona}")
                if sh.secondary_persona:
                    st.markdown(f"**Secondary Persona:** {sh.secondary_persona}")
                st.markdown(f"**Recommended Modules:** {', '.join(sh.recommended_modules)}")
            with sc2:
                st.info(f"**1-Line Outreach Angle:** {sh.outreach_angle}")

        st.markdown("#### Verified Evidence Signals")
        sig_rows = []
        for s in sorted(comp.signals, key=lambda x: x.weight * x.confidence, reverse=True):
            sig_rows.append(
                {
                    "Signal": s.signal_name,
                    "Strength": s.strength,
                    "Mode": s.detection_mode,
                    "Evidence Quote": s.evidence_quote,
                    "Source URL": s.source_url,
                    "Date": s.published_date or "N/A",
                    "Confidence": s.confidence,
                    "Stockly Module": ", ".join(s.stockly_modules),
                }
            )
        st.dataframe(
            pd.DataFrame(sig_rows),
            use_container_width=True,
            hide_index=True,
            column_config={
                "Source URL": st.column_config.LinkColumn("Source URL"),
            },
        )

        st.markdown("#### Explainable Score Breakdown")
        sb = comp.score_breakdown
        bc1, bc2, bc3, bc4 = st.columns(4)
        bc1.metric("Raw Signal Score", sb.raw_signal_score)
        bc2.metric("Breadth Bonus", sb.breadth_bonus)
        bc3.metric("Source Diversity Bonus", sb.source_diversity_bonus)
        bc4.metric("Avg Recency Multiplier", sb.recency_avg_multiplier)
        if sb.tier_cap_reason:
            st.warning(f"Tier Cap Applied: {sb.tier_cap_reason}")

        if sb.weighted_signal_details:
            st.dataframe(
                pd.DataFrame(sb.weighted_signal_details),
                use_container_width=True,
                hide_index=True,
            )

    # 4) Run Observability & Cost Log
    st.divider()
    st.subheader("4. Run Observability & Cost Log")
    logs = fetch_logs(api_url, live_api)
    if not logs:
        st.info("No runs logged yet.")
    else:
        log_rows = []
        for lg in logs:
            sources_hit = ", ".join(
                f"{cs.source}({cs.docs_fetched})" for cs in lg.connector_stats
            )
            log_rows.append(
                {
                    "Run ID": lg.run_id,
                    "Timestamp": lg.timestamp[:19].replace("T", " "),
                    "Mode": lg.mode,
                    "Sources Hit": sources_hit,
                    "Docs Fetched": lg.total_docs_fetched,
                    "HTTP Requests": lg.total_requests_made,
                    "Cache Hits (HTTP+LLM)": lg.total_cache_hits + lg.llm_usage.cache_hits,
                    "Errors / Retries": f"{lg.total_errors + lg.llm_usage.errors} / {lg.total_retries}",
                    "Signals (Raw/Ver/Drop)": (
                        f"{lg.signals_detected_raw} / {lg.signals_verified} / {lg.signals_dropped_unverified}"
                    ),
                    "Gemini Calls": lg.llm_usage.calls_made,
                    "Gemini In/Out Tokens": f"{lg.llm_usage.input_tokens} / {lg.llm_usage.output_tokens}",
                    "Gemini Cost (USD)": f"${lg.llm_usage.estimated_cost_usd:.5f}",
                    "Duration (s)": lg.duration_seconds,
                }
            )
        st.dataframe(pd.DataFrame(log_rows), use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
