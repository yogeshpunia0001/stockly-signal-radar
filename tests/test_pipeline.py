"""Unit and integration tests for Stockly Signal Radar."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from fastapi.testclient import TestClient

from api.main import app
from connectors.adzuna import AdzunaConnector
from connectors.ats_boards import SEED_COMPANIES
from connectors.base import BaseConnector
from pipeline.detector import SignalDetector
from pipeline.models import CompanyRecord, RawDocument, SignalMatch
from pipeline.resolver import CompanyResolver, normalize_company_name
from pipeline.sales_handoff import generate_sales_handoff
from pipeline.scorer import score_company
from pipeline.verifier import verify_quote_in_text, verify_signals


class TestConfigsAndSeed(unittest.TestCase):
    def test_15_signals_and_weights(self) -> None:
        cfg_path = Path(__file__).resolve().parent.parent / "config" / "signals.yaml"
        with cfg_path.open("r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        self.assertEqual(
            cfg["strength_weights"],
            {
                "Very high": 5.0,
                "High": 4.0,
                "Medium-high": 3.0,
                "Conditional": 1.0,
                "Low": 0.5,
            },
        )
        self.assertEqual(len(cfg["signals"]), 15)
        expected_ids = {
            "material_shortages_disrupt_production",
            "excess_inventory_and_shortages_coexist",
            "safety_stock_and_lead_times_reviewed_periodically",
            "supplier_delays_require_manual_order_impact_investigation",
            "pfep_or_kanban_implementation",
            "inventory_reduction_mandate_without_service_compromise",
            "manual_daily_shortage_reports",
            "emergency_purchases_expediting",
            "confirmed_dates_differ_from_requested_dates",
            "frequent_production_schedule_revisions",
            "increasing_product_variety",
            "difficulty_hiring_experienced_planners",
            "knowledge_concentrated_in_few_employees",
            "erp_modernization",
            "corporate_ai_initiative",
        }
        self.assertEqual({s["id"] for s in cfg["signals"]}, expected_ids)

    def test_seed_companies_count(self) -> None:
        self.assertGreaterEqual(len(SEED_COMPANIES), 35)


class TestCachingAndAdzunaCap(unittest.TestCase):
    def test_disk_cache_zero_repeat_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = BaseConnector(cache_dir=Path(tmp), use_cache=True)
            conn.write_cache("test_src", {"q": "manufacturing"}, {"ok": True})
            hit = conn.read_cache("test_src", {"q": "manufacturing"})
            self.assertEqual(hit, {"ok": True})
            self.assertEqual(conn.stats.cache_hits, 1)
            self.assertEqual(conn.stats.requests_made, 0)

    def test_adzuna_strict_4_call_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adz = AdzunaConnector(cache_dir=Path(tmp), use_cache=True)
            adz.app_id = "dummy"
            adz.app_key = "dummy"
            with patch.object(adz, "request_json", return_value={"results": []}) as mock_req:
                # Force 6 queries in build_queries to verify loop enforces MAX_LIVE_CALLS_PER_RUN=4
                with patch.object(
                    adz,
                    "build_queries",
                    return_value=["q1", "q2", "q3", "q4", "q5", "q6"],
                ):
                    adz.fetch()
                self.assertEqual(mock_req.call_count, 4)


class TestDetectorAndVerifier(unittest.TestCase):
    def test_direct_detection_and_verbatim_verifier(self) -> None:
        doc = RawDocument(
            doc_id="doc1",
            source_type="greenhouse",
            source_category="job_posting",
            company_name="Acme Manufacturing, Inc.",
            company_domain="acme.com",
            title="Materials Manager",
            text=(
                "Materials Manager\n"
                "We are implementing PFEP and two-bin kanban across assembly cells. "
                "Daily shortage reports are currently maintained in Excel, and material shortages disrupt production lines."
            ),
            url="https://boards.greenhouse.io/acme/jobs/1",
            published_date="2026-11-20",
            country="US",
            naics_code="33",
            employee_count=400,
        )
        detector = SignalDetector()
        matches = detector.detect_direct(doc)
        ids = {m.signal_id for m in matches}
        self.assertIn("pfep_or_kanban_implementation", ids)
        self.assertIn("material_shortages_disrupt_production", ids)

        verified, dropped = verify_signals(matches, {doc.doc_id: doc})
        self.assertEqual(len(dropped), 0)
        self.assertEqual(len(verified), len(matches))

        # Fabricated quote must be dropped
        fake = matches[0].model_copy(
            update={"evidence_quote": "This completely fabricated quote is not in the document"}
        )
        v2, d2 = verify_signals([fake], {doc.doc_id: doc})
        self.assertEqual(len(v2), 0)
        self.assertEqual(len(d2), 1)
        self.assertTrue(
            verify_quote_in_text("implementing   pfep  and two-bin kanban", doc.text)
        )

    def test_cross_posting_planner_difficulty(self) -> None:
        docs = [
            RawDocument(
                doc_id="p1",
                source_type="greenhouse",
                source_category="job_posting",
                company_name="Formlabs",
                company_domain="formlabs.com",
                title="Senior Production Planner",
                text="Senior Production Planner\nManage MRP and factory schedules.",
                published_date="2026-11-15",
            ),
            RawDocument(
                doc_id="p2",
                source_type="greenhouse",
                source_category="job_posting",
                company_name="Formlabs",
                company_domain="formlabs.com",
                title="Supply Planner",
                text="Supply Planner\nOwn safety stock and vendor replenishment.",
                published_date="2026-11-18",
            ),
        ]
        detector = SignalDetector()
        cross = detector.detect_cross_posting_planner_difficulty(docs)
        self.assertEqual(len(cross), 1)
        self.assertEqual(cross[0].signal_id, "difficulty_hiring_experienced_planners")
        verified, dropped = verify_signals(cross, {d.doc_id: d for d in docs})
        self.assertEqual(len(verified), 1)
        self.assertEqual(len(dropped), 0)


class TestResolverScorerHandoff(unittest.TestCase):
    def test_name_normalization_and_staffing_filter(self) -> None:
        self.assertEqual(normalize_company_name("Acme Manufacturing, Inc."), "acme")
        self.assertEqual(normalize_company_name("Formlabs LLC"), "formlabs")

        resolver = CompanyResolver()
        staffing_doc = RawDocument(
            doc_id="s1",
            source_type="adzuna",
            source_category="job_posting",
            company_name="Aerotek Staffing Solutions",
            title="Production Planner",
            text="Production planner role for our client manufacturing plant.",
            country="US",
        )
        sig = SignalMatch(
            signal_id="erp_modernization",
            signal_name="ERP Modernization",
            strength="Conditional",
            weight=1.0,
            detection_mode="Direct",
            evidence_quote="Production planner role",
            confidence=0.9,
            stockly_modules=["Inventory Optimization"],
            source_type="adzuna",
            source_category="job_posting",
            doc_id="s1",
        )
        companies, filtered_out = resolver.resolve_and_merge([staffing_doc], [sig])
        self.assertEqual(len(companies), 0)
        self.assertEqual(filtered_out, 1)

    def test_conditional_and_low_never_hot(self) -> None:
        # Even with many Conditional/Low signals + source diversity bonus pushing score >= 14,
        # tier must NEVER be "Hot".
        signals = [
            SignalMatch(
                signal_id="erp_modernization",
                signal_name="ERP Modernization",
                strength="Conditional",
                weight=1.0,
                detection_mode="Direct",
                evidence_quote="SAP S/4HANA migration across manufacturing plants",
                confidence=1.0,
                stockly_modules=["Inventory Optimization"],
                source_type="greenhouse",
                source_category="job_posting",
                published_date="2026-12-01",
                doc_id="d1",
            ),
            SignalMatch(
                signal_id="corporate_ai_initiative",
                signal_name="Corporate AI Initiative",
                strength="Low",
                weight=0.5,
                detection_mode="Direct",
                evidence_quote="digital twin initiative for supply chain",
                confidence=1.0,
                stockly_modules=["Dashboard"],
                source_type="sec_edgar",
                source_category="sec_filing",
                published_date="2026-12-01",
                doc_id="d2",
            ),
        ]
        # Inflate raw points artificially via duplicate-free high count? Wait: even with 2 signals + diversity,
        # let's test direct score_company + synthetic many Conditional/Low signals
        extra_signals = signals + [
            SignalMatch(
                signal_id=f"erp_mod_{i}",
                signal_name="ERP Modernization",
                strength="Conditional",
                weight=1.0,
                detection_mode="Direct",
                evidence_quote="ERP upgrade",
                confidence=1.0,
                stockly_modules=["Dashboard"],
                source_type="greenhouse",
                source_category="job_posting",
                published_date="2026-12-01",
                doc_id=f"dx_{i}",
            )
            for i in range(6)
        ]
        comp = CompanyRecord(
            company_id="c1",
            canonical_name="Test Mfg",
            domain="testmfg.com",
            signals=extra_signals,
        )
        scored = score_company(comp)
        self.assertGreaterEqual(scored.score, 14.0)
        self.assertEqual(scored.score_breakdown.uncapped_tier, "Hot")
        self.assertNotEqual(scored.tier, "Hot")
        self.assertEqual(scored.tier, "Warm")
        self.assertIsNotNone(scored.score_breakdown.tier_cap_reason)

    def test_sales_handoff_grounded(self) -> None:
        sig = SignalMatch(
            signal_id="material_shortages_disrupt_production",
            signal_name="Material Shortages Disrupt Production",
            strength="Very high",
            weight=5.0,
            detection_mode="Direct",
            evidence_quote="material shortages disrupted our Q3 assembly line output",
            confidence=0.92,
            stockly_modules=["Shortage Management", "Replenishment"],
            source_type="sec_edgar",
            source_category="sec_filing",
            document_title="SEC Form 10-Q (2026-11-01)",
            doc_id="d1",
        )
        comp = CompanyRecord(
            company_id="c2",
            canonical_name="Hadrian",
            domain="hadrian.co",
            signals=[sig],
        )
        enriched = generate_sales_handoff(score_company(comp))
        self.assertIsNotNone(enriched.sales_handoff)
        self.assertIn("material shortages disrupted", enriched.sales_handoff.outreach_angle)
        self.assertIn("VP Supply Chain", enriched.sales_handoff.buyer_persona)


class TestFastAPIEndpoints(unittest.TestCase):
    def test_api_routes(self) -> None:
        client = TestClient(app)
        r = client.get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"status": "ok"})

        r_comp = client.get("/companies")
        self.assertEqual(r_comp.status_code, 200)
        self.assertIsInstance(r_comp.json(), list)

        r_logs = client.get("/logs")
        self.assertEqual(r_logs.status_code, 200)
        self.assertIsInstance(r_logs.json(), list)

        r_csv = client.get("/export/csv")
        self.assertEqual(r_csv.status_code, 200)
        self.assertIn("canonical_name", r_csv.text)

        r_json = client.get("/export/json")
        self.assertEqual(r_json.status_code, 200)


if __name__ == "__main__":
    unittest.main()
