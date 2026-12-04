"""Shared Pydantic models for Stockly Signal Radar."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class RawDocument(BaseModel):
    """Normalized document fetched from any source connector."""

    doc_id: str
    source_type: Literal["greenhouse", "lever", "adzuna", "sec_edgar"]
    source_category: Literal["job_posting", "sec_filing"]
    company_name: str
    company_domain: Optional[str] = None
    title: str
    text: str
    url: str = ""
    published_date: Optional[str] = None
    location: Optional[str] = None
    country: Optional[str] = None
    naics_code: Optional[str] = None
    employee_count: Optional[int] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ConnectorStats(BaseModel):
    """Execution and cache statistics for a connector."""

    source: str
    requests_made: int = 0
    cache_hits: int = 0
    docs_fetched: int = 0
    errors: int = 0
    retries: int = 0
    error_messages: list[str] = Field(default_factory=list)


class SignalMatch(BaseModel):
    """Detected (and verified) buying signal instance."""

    signal_id: str
    signal_name: str
    strength: Literal["Very high", "High", "Medium-high", "Conditional", "Low"]
    weight: float
    detection_mode: Literal["Direct", "Indirect", "Cross-Posting"]
    evidence_quote: str
    confidence: float = Field(ge=0.0, le=1.0)
    stockly_modules: list[str] = Field(default_factory=list)
    source_type: str
    source_category: str
    source_url: str = ""
    document_title: str = ""
    published_date: Optional[str] = None
    doc_id: str = ""
    verified: bool = True
    rationale: Optional[str] = None


class ScoreBreakdown(BaseModel):
    """Explainable scoring breakdown for a company."""

    raw_signal_score: float = 0.0
    weighted_signal_details: list[dict[str, Any]] = Field(default_factory=list)
    breadth_bonus: float = 0.0
    distinct_signal_count: int = 0
    source_diversity_bonus: float = 0.0
    source_categories: list[str] = Field(default_factory=list)
    recency_avg_multiplier: float = 1.0
    total_score: float = 0.0
    uncapped_tier: Literal["Hot", "Warm", "Watch", "Cold"] = "Cold"
    tier: Literal["Hot", "Warm", "Watch", "Cold"] = "Cold"
    tier_cap_reason: Optional[str] = None


class SalesHandoff(BaseModel):
    """Actionable sales handoff output grounded in exact evidence."""

    buyer_persona: str
    secondary_persona: Optional[str] = None
    outreach_angle: str
    top_signal_id: str
    top_evidence_quote: str
    recommended_modules: list[str] = Field(default_factory=list)


class CompanyRecord(BaseModel):
    """Merged, scored, and enriched company entry."""

    company_id: str
    canonical_name: str
    raw_names: list[str] = Field(default_factory=list)
    domain: Optional[str] = None
    country: Optional[str] = None
    naics_code: Optional[str] = None
    employee_count: Optional[int] = None
    icp_qualified: bool = True
    icp_notes: list[str] = Field(default_factory=list)
    source_types: list[str] = Field(default_factory=list)
    source_categories: list[str] = Field(default_factory=list)
    docs_analyzed: int = 0
    signals: list[SignalMatch] = Field(default_factory=list)
    score: float = 0.0
    tier: Literal["Hot", "Warm", "Watch", "Cold"] = "Cold"
    score_breakdown: ScoreBreakdown = Field(default_factory=ScoreBreakdown)
    sales_handoff: Optional[SalesHandoff] = None
    latest_signal_date: Optional[str] = None


class LLMUsageStats(BaseModel):
    """Gemini token and cost tracking for a scan run."""

    model: str = "gemini-2.5-flash"
    calls_made: int = 0
    cache_hits: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    errors: int = 0


class RunLog(BaseModel):
    """Full observability record for a scan run."""

    run_id: str
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    mode: Literal["scan", "domain_lookup"] = "scan"
    query: Optional[str] = None
    region: str = "US"
    target_domain: Optional[str] = None
    target_companies: list[str] = Field(default_factory=list)
    sources_enabled: list[str] = Field(default_factory=list)
    connector_stats: list[ConnectorStats] = Field(default_factory=list)
    total_docs_fetched: int = 0
    total_cache_hits: int = 0
    total_requests_made: int = 0
    total_errors: int = 0
    total_retries: int = 0
    signals_detected_raw: int = 0
    signals_verified: int = 0
    signals_dropped_unverified: int = 0
    companies_matched: int = 0
    companies_filtered_out: int = 0
    llm_usage: LLMUsageStats = Field(default_factory=LLMUsageStats)
    duration_seconds: float = 0.0


class ScanRequest(BaseModel):
    """Request payload for POST /scan."""

    query: Optional[str] = "supply chain planner materials manufacturing"
    region: str = "US"
    companies: Optional[list[str]] = None
    domain: Optional[str] = None
    sources: list[Literal["ats", "adzuna", "sec_edgar"]] = Field(
        default_factory=lambda: ["ats", "adzuna", "sec_edgar"]
    )
    use_llm: bool = True
    max_ats_companies: int = Field(default=15, ge=1, le=60)
    max_sec_results: int = Field(default=15, ge=1, le=100)
    max_llm_docs: int = Field(default=80, ge=1, le=200)
    use_cache: bool = True


class ScanResponse(BaseModel):
    """Response payload for POST /scan."""

    run_log: RunLog
    companies_count: int
    companies: list[CompanyRecord]
