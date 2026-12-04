"""Explainable scoring engine with recency decay, breadth bonus, source diversity, and tier guardrails."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Literal, Optional

from pipeline.models import CompanyRecord, ScoreBreakdown, SignalMatch

TierType = Literal["Hot", "Warm", "Watch", "Cold"]


def recency_multiplier(published_date: Optional[str], now: Optional[datetime] = None) -> float:
    """Compute recency decay multiplier from ISO date string."""
    if not published_date:
        return 0.85
    ref = now or datetime.now(timezone.utc)
    try:
        dt = datetime.strptime(published_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except Exception:
        return 0.85

    age_days = max(0, (ref - dt).days)
    if age_days <= 30:
        return 1.0
    if age_days <= 90:
        return 0.85
    if age_days <= 180:
        return 0.70
    return 0.50


def score_to_tier(total_score: float) -> TierType:
    if total_score >= 14.0:
        return "Hot"
    if total_score >= 7.0:
        return "Warm"
    if total_score >= 2.0:
        return "Watch"
    return "Cold"


def score_company(company: CompanyRecord, now: Optional[datetime] = None) -> CompanyRecord:
    """Compute explainable score breakdown and enforce Conditional/Low tier cap."""
    signals = company.signals
    if not signals:
        breakdown = ScoreBreakdown(tier="Cold", uncapped_tier="Cold")
        return company.model_copy(
            update={"score": 0.0, "tier": "Cold", "score_breakdown": breakdown}
        )

    by_signal_id: dict[str, list[SignalMatch]] = defaultdict(list)
    for sig in signals:
        by_signal_id[sig.signal_id].append(sig)

    raw_signal_score = 0.0
    details: list[dict] = []
    recency_vals: list[float] = []

    for sig_id, group in by_signal_id.items():
        # Score each instance and take max + diminishing repeat corroboration (up to 2 repeats)
        scored_instances = []
        for s in group:
            rec = recency_multiplier(s.published_date, now=now)
            recency_vals.append(rec)
            pts = s.weight * s.confidence * rec
            scored_instances.append((pts, rec, s))
        scored_instances.sort(key=lambda x: x[0], reverse=True)

        best_pts, best_rec, best_sig = scored_instances[0]
        repeat_count = min(2, len(scored_instances) - 1)
        repeat_bonus = round(best_pts * 0.15 * repeat_count, 3)
        sig_total = round(best_pts + repeat_bonus, 3)
        raw_signal_score += sig_total

        details.append(
            {
                "signal_id": sig_id,
                "signal_name": best_sig.signal_name,
                "strength": best_sig.strength,
                "weight": best_sig.weight,
                "best_confidence": best_sig.confidence,
                "recency_multiplier": best_rec,
                "occurrences": len(group),
                "repeat_bonus": repeat_bonus,
                "points": sig_total,
            }
        )

    details.sort(key=lambda d: d["points"], reverse=True)

    distinct_count = len(by_signal_id)
    breadth_bonus = round(max(0, distinct_count - 1) * 1.5, 2)

    signal_categories = sorted({s.source_category for s in signals})
    has_job = "job_posting" in signal_categories
    has_sec = "sec_filing" in signal_categories
    source_diversity_bonus = 4.0 if (has_job and has_sec) else 0.0

    total_score = round(raw_signal_score + breadth_bonus + source_diversity_bonus, 2)
    uncapped_tier = score_to_tier(total_score)

    # Hard rule: Conditional and Low signals alone can NEVER assign tier "Hot"
    strengths_present = {s.strength for s in signals}
    only_weak = strengths_present.issubset({"Conditional", "Low"})
    tier: TierType = uncapped_tier
    cap_reason: Optional[str] = None

    if only_weak and uncapped_tier == "Hot":
        tier = "Warm" if "Conditional" in strengths_present else "Watch"
        cap_reason = (
            "Capped from Hot: Conditional and Low signals alone cannot assign tier Hot."
        )
    elif only_weak and strengths_present == {"Low"} and uncapped_tier == "Warm":
        tier = "Watch"
        cap_reason = "Capped at Watch: only Low signals detected."

    avg_recency = round(sum(recency_vals) / len(recency_vals), 2) if recency_vals else 1.0
    breakdown = ScoreBreakdown(
        raw_signal_score=round(raw_signal_score, 2),
        weighted_signal_details=details,
        breadth_bonus=breadth_bonus,
        distinct_signal_count=distinct_count,
        source_diversity_bonus=source_diversity_bonus,
        source_categories=signal_categories,
        recency_avg_multiplier=avg_recency,
        total_score=total_score,
        uncapped_tier=uncapped_tier,
        tier=tier,
        tier_cap_reason=cap_reason,
    )

    return company.model_copy(
        update={"score": total_score, "tier": tier, "score_breakdown": breakdown}
    )
