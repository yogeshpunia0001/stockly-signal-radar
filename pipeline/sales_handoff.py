"""Generate buyer persona and evidence-grounded 1-line outreach angle per company."""

from __future__ import annotations

from pipeline.models import CompanyRecord, SalesHandoff, SignalMatch

_SIGNAL_PERSONA_MAP: dict[str, tuple[str, str]] = {
    "material_shortages_disrupt_production": (
        "VP Supply Chain / Plant Manager",
        "Materials Manager",
    ),
    "excess_inventory_and_shortages_coexist": (
        "VP Supply Chain",
        "Director of Inventory & Planning",
    ),
    "safety_stock_and_lead_times_reviewed_periodically": (
        "Materials Manager / Supply Planning Lead",
        "ERP / MRP Operations Manager",
    ),
    "supplier_delays_require_manual_order_impact_investigation": (
        "Materials Manager / Director of Procurement",
        "Production Control Manager",
    ),
    "pfep_or_kanban_implementation": (
        "Materials Manager / Plant Manager",
        "Continuous Improvement / Lean Lead",
    ),
    "inventory_reduction_mandate_without_service_compromise": (
        "VP Supply Chain / COO",
        "Director of S&OP",
    ),
    "manual_daily_shortage_reports": (
        "Production Control / Materials Manager",
        "Master Production Scheduler",
    ),
    "emergency_purchases_expediting": (
        "Director of Procurement / Materials Manager",
        "VP Supply Chain",
    ),
    "confirmed_dates_differ_from_requested_dates": (
        "Supplier Quality & Procurement Manager",
        "Materials Manager",
    ),
    "frequent_production_schedule_revisions": (
        "Plant Manager / Master Scheduler",
        "VP Operations",
    ),
    "increasing_product_variety": (
        "Director of Supply Chain Planning",
        "VP Manufacturing Operations",
    ),
    "difficulty_hiring_experienced_planners": (
        "VP Supply Chain / Head of Planning",
        "Materials Manager",
    ),
    "knowledge_concentrated_in_few_employees": (
        "Director of Operations / Materials Manager",
        "VP Supply Chain",
    ),
    "erp_modernization": (
        "VP Supply Chain / IT & ERP Program Lead",
        "Materials Manager",
    ),
    "corporate_ai_initiative": (
        "VP Supply Chain / Digital Transformation Lead",
        "Director of Planning",
    ),
}


def _truncate_quote(quote: str, limit: int = 120) -> str:
    clean = " ".join(quote.split())
    if len(clean) <= limit:
        return clean
    cut = clean[:limit].rsplit(" ", 1)[0]
    return f"{cut}..."


def _pick_top_signal(signals: list[SignalMatch]) -> SignalMatch:
    return max(
        signals,
        key=lambda s: (
            s.weight * s.confidence,
            1 if s.detection_mode == "Direct" else 0,
        ),
    )


def generate_sales_handoff(company: CompanyRecord) -> CompanyRecord:
    """Attach buyer persona and concrete 1-line outreach angle grounded in exact evidence."""
    if not company.signals:
        return company

    top_sig = _pick_top_signal(company.signals)
    primary, secondary = _SIGNAL_PERSONA_MAP.get(
        top_sig.signal_id, ("VP Supply Chain", "Materials Manager")
    )

    # Collect top 2 recommended Stockly modules across company signals
    module_scores: dict[str, float] = {}
    for sig in company.signals:
        for mod in sig.stockly_modules:
            module_scores[mod] = module_scores.get(mod, 0.0) + sig.weight * sig.confidence
    top_modules = [
        m for m, _ in sorted(module_scores.items(), key=lambda kv: kv[1], reverse=True)[:3]
    ]
    mod_phrase = " & ".join(top_modules[:2]) if top_modules else "Inventory Optimization"

    snippet = _truncate_quote(top_sig.evidence_quote, 115)
    source_label = (
        f"your {top_sig.document_title}"
        if top_sig.source_category == "sec_filing"
        else f"your {top_sig.document_title} posting"
    )

    outreach = (
        f"Noticed in {source_label} (\"{snippet}\") — Stockly's {mod_phrase} helps teams like "
        f"{company.canonical_name} automate exception impact tracing and cut shortages without manual spreadsheets."
    )

    handoff = SalesHandoff(
        buyer_persona=primary,
        secondary_persona=secondary,
        outreach_angle=outreach,
        top_signal_id=top_sig.signal_id,
        top_evidence_quote=top_sig.evidence_quote,
        recommended_modules=top_modules,
    )
    return company.model_copy(update={"sales_handoff": handoff})
