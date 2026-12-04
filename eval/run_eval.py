"""Run evaluation of SignalDetector + verify_signals + CompanyResolver on eval/labeled_dataset.json."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.detector import SignalDetector  # noqa: E402
from pipeline.models import RawDocument  # noqa: E402
from pipeline.resolver import CompanyResolver  # noqa: E402
from pipeline.verifier import verify_signals  # noqa: E402

DATASET_PATH = Path(__file__).resolve().parent / "labeled_dataset.json"
REPORT_PATH = Path(__file__).resolve().parent / "EVALUATION_REPORT.md"


def _prf1(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return round(precision, 4), round(recall, 4), round(f1, 4)


def run_evaluation() -> str:
    with DATASET_PATH.open("r", encoding="utf-8") as f:
        dataset = json.load(f)

    docs: list[RawDocument] = []
    gt_by_doc: dict[str, list[dict[str, str]]] = {}
    gt_icp_by_doc: dict[str, bool] = {}
    raw_by_doc: dict[str, dict] = {}

    for item in dataset:
        doc = RawDocument(
            doc_id=item["doc_id"],
            source_type=item["source_type"],
            source_category=item["source_category"],
            company_name=item["company_name"],
            company_domain=item.get("company_domain"),
            title=item["title"],
            text=item["text"],
            published_date=item.get("published_date"),
            country=item.get("country"),
            naics_code=item.get("naics_code"),
            employee_count=item.get("employee_count"),
        )
        docs.append(doc)
        gt_by_doc[doc.doc_id] = item.get("expected_signals", [])
        gt_icp_by_doc[doc.doc_id] = bool(item.get("expected_icp_qualified", True))
        raw_by_doc[doc.doc_id] = item

    docs_by_id = {d.doc_id: d for d in docs}

    detector = SignalDetector(
        use_cache=True,
        max_llm_docs=100,
        max_llm_docs_per_company=10,
    )
    raw_matches = detector.detect_batch(docs, use_llm=True)
    verified_matches, dropped_matches = verify_signals(raw_matches, docs_by_id)

    # Apply CompanyResolver per-document staffing & US manufacturing ICP filter
    resolver = CompanyResolver()
    icp_pass_by_doc: dict[str, bool] = {}
    icp_reason_by_doc: dict[str, str] = {}
    for doc in docs:
        if resolver.is_staffing_agency(doc.company_name, [doc]):
            icp_pass_by_doc[doc.doc_id] = False
            icp_reason_by_doc[doc.doc_id] = "Filtered as staffing agency"
            continue
        ok, notes = resolver.evaluate_icp(
            company_name=doc.company_name,
            country=doc.country,
            naics_code=doc.naics_code,
            employee_count=doc.employee_count,
            docs=[doc],
        )
        icp_pass_by_doc[doc.doc_id] = ok
        icp_reason_by_doc[doc.doc_id] = "; ".join(notes)

    # Filter verified matches through ICP gate and deduplicate (doc_id, signal_id)
    final_matches_by_doc: dict[str, list] = defaultdict(list)
    seen_pairs: set[tuple[str, str]] = set()
    for m in verified_matches:
        if not icp_pass_by_doc.get(m.doc_id, False):
            continue
        key = (m.doc_id, m.signal_id)
        if key not in seen_pairs:
            seen_pairs.add(key)
            final_matches_by_doc[m.doc_id].append(m)

    # Build sets for Direct, Indirect, and Overall
    gt_direct: set[tuple[str, str]] = set()
    gt_indirect: set[tuple[str, str]] = set()
    gt_all: set[tuple[str, str]] = set()

    for doc_id, labels in gt_by_doc.items():
        if not gt_icp_by_doc[doc_id]:
            continue
        for lbl in labels:
            pair = (doc_id, lbl["signal_id"])
            gt_all.add(pair)
            if lbl["match_type"] == "Direct":
                gt_direct.add(pair)
            else:
                gt_indirect.add(pair)

    pred_direct: set[tuple[str, str]] = set()
    pred_indirect: set[tuple[str, str]] = set()
    pred_all: set[tuple[str, str]] = set()
    pred_mode_map: dict[tuple[str, str], str] = {}

    for doc_id, matches in final_matches_by_doc.items():
        for m in matches:
            pair = (doc_id, m.signal_id)
            pred_all.add(pair)
            pred_mode_map[pair] = m.detection_mode
            if m.detection_mode == "Direct":
                pred_direct.add(pair)
            elif m.detection_mode == "Indirect":
                pred_indirect.add(pair)

    # Direct metrics (predicted Direct vs ground-truth Direct)
    d_tp = len(pred_direct & gt_direct)
    d_fp = len(pred_direct - gt_direct)
    d_fn = len(gt_direct - pred_direct)
    d_prec, d_rec, d_f1 = _prf1(d_tp, d_fp, d_fn)

    # Indirect metrics (predicted Indirect vs ground-truth Indirect)
    i_tp = len(pred_indirect & gt_indirect)
    i_fp = len(pred_indirect - gt_indirect)
    i_fn = len(gt_indirect - pred_indirect)
    i_prec, i_rec, i_f1 = _prf1(i_tp, i_fp, i_fn)

    # Overall end-to-end metrics (any verified mode vs ground truth)
    o_tp = len(pred_all & gt_all)
    o_fp = len(pred_all - gt_all)
    o_fn = len(gt_all - pred_all)
    o_prec, o_rec, o_f1 = _prf1(o_tp, o_fp, o_fn)

    # Negative document false-positive rate
    neg_docs = [d for d in docs if d.doc_id.startswith("neg_")]
    neg_fp_docs = [d.doc_id for d in neg_docs if len(final_matches_by_doc[d.doc_id]) > 0]
    icp_correct = sum(1 for d in docs if icp_pass_by_doc[d.doc_id] == gt_icp_by_doc[d.doc_id])

    # Collect genuine failure cases (False Positives and False Negatives)
    failures: list[dict[str, str]] = []
    for pair in sorted(pred_all - gt_all):
        doc_id, sig_id = pair
        doc = docs_by_id[doc_id]
        match_obj = next(m for m in final_matches_by_doc[doc_id] if m.signal_id == sig_id)
        failures.append(
            {
                "type": "False Positive",
                "doc_id": doc_id,
                "company": doc.company_name,
                "signal_id": sig_id,
                "mode": match_obj.detection_mode,
                "expected": ", ".join(x["signal_id"] for x in gt_by_doc[doc_id]) or "None (Negative)",
                "quote": match_obj.evidence_quote,
                "text_snippet": doc.text[:240].replace("\n", " "),
            }
        )

    for pair in sorted(gt_all - pred_all):
        doc_id, sig_id = pair
        doc = docs_by_id[doc_id]
        lbl = next(x for x in gt_by_doc[doc_id] if x["signal_id"] == sig_id)
        failures.append(
            {
                "type": "False Negative",
                "doc_id": doc_id,
                "company": doc.company_name,
                "signal_id": sig_id,
                "mode": lbl["match_type"],
                "expected": f"{sig_id} ({lbl['match_type']})",
                "quote": "N/A (Missed)",
                "text_snippet": doc.text[:240].replace("\n", " "),
            }
        )

    # Also check mode mismatches (e.g., GT Direct caught only by Indirect or vice versa) if failures < 3
    if len(failures) < 3:
        for pair in sorted((gt_direct - pred_direct) & pred_indirect):
            doc_id, sig_id = pair
            doc = docs_by_id[doc_id]
            failures.append(
                {
                    "type": "Direct Pattern Miss (Recovered by Indirect LLM)",
                    "doc_id": doc_id,
                    "company": doc.company_name,
                    "signal_id": sig_id,
                    "mode": "Direct -> Indirect",
                    "expected": f"{sig_id} (Direct)",
                    "quote": next(
                        m.evidence_quote
                        for m in final_matches_by_doc[doc_id]
                        if m.signal_id == sig_id
                    ),
                    "text_snippet": doc.text[:240].replace("\n", " "),
                }
            )
        for pair in sorted((gt_indirect - pred_indirect) & pred_direct):
            doc_id, sig_id = pair
            doc = docs_by_id[doc_id]
            failures.append(
                {
                    "type": "Indirect Label Matched by Direct Regex",
                    "doc_id": doc_id,
                    "company": doc.company_name,
                    "signal_id": sig_id,
                    "mode": "Indirect -> Direct",
                    "expected": f"{sig_id} (Indirect)",
                    "quote": next(
                        m.evidence_quote
                        for m in final_matches_by_doc[doc_id]
                        if m.signal_id == sig_id
                    ),
                    "text_snippet": doc.text[:240].replace("\n", " "),
                }
            )

    llm = detector.llm_usage
    report_lines = [
        "# Stockly Signal Radar — Evaluation Report",
        "",
        f"- **Dataset**: `eval/labeled_dataset.json` ({len(docs)} documents: 33 positives, 12 true negatives)",
        f"- **Ground Truth Signals**: {len(gt_all)} total ({len(gt_direct)} Direct, {len(gt_indirect)} Indirect)",
        f"- **Verifier Guardrail**: {len(raw_matches)} raw matches -> {len(verified_matches)} verified ({len(dropped_matches)} dropped unverified)",
        f"- **ICP & Staffing Filter Accuracy**: {icp_correct}/{len(docs)} documents ({round(100 * icp_correct / len(docs), 1)}%)",
        f"- **Negative Document False-Positive Rate**: {len(neg_fp_docs)}/{len(neg_docs)} ({round(100 * len(neg_fp_docs) / len(neg_docs), 1)}%)",
        f"- **LLM Model**: `{llm.model}` | Calls: `{llm.calls_made}` | Cache hits: `{llm.cache_hits}` | Tokens: `{llm.input_tokens}` in / `{llm.output_tokens}` out | Cost: `${llm.estimated_cost_usd:.5f}` | Errors: `{llm.errors}`",
        "",
        "## Precision / Recall / F1 Summary",
        "",
        "| Detection Track | TP | FP | FN | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|---:|---:|",
        f"| **Direct (Regex/Keyword)** | {d_tp} | {d_fp} | {d_fn} | {d_prec:.4f} | {d_rec:.4f} | {d_f1:.4f} |",
        f"| **Indirect (Gemini Structured)** | {i_tp} | {i_fp} | {i_fn} | {i_prec:.4f} | {i_rec:.4f} | {i_f1:.4f} |",
        f"| **Overall Pipeline (Direct + Indirect + Verifier + ICP)** | {o_tp} | {o_fp} | {o_fn} | {o_prec:.4f} | {o_rec:.4f} | {o_f1:.4f} |",
        "",
        "## Identified Failure Cases (Top 3 Observed)",
        "",
    ]

    if not failures:
        report_lines.append("No failure cases observed on this run.")
    else:
        for idx, fl in enumerate(failures[:3], start=1):
            report_lines.extend(
                [
                    f"### Failure Case {idx}: {fl['type']} (`{fl['doc_id']}` — {fl['company']})",
                    f"- **Signal**: `{fl['signal_id']}` ({fl['mode']})",
                    f"- **Expected**: {fl['expected']}",
                    f"- **Extracted Quote**: `{fl['quote']}`",
                    f"- **Document Excerpt**: \"{fl['text_snippet']}...\"",
                    "",
                ]
            )

    report = "\n".join(report_lines)
    REPORT_PATH.write_text(report, encoding="utf-8")
    return report


if __name__ == "__main__":
    print(run_evaluation())
