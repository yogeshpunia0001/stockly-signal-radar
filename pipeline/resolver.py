"""Entity resolution, normalization, staffing filter, US manufacturing ICP filter, and multi-source merging."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

import yaml

from connectors.ats_boards import SEED_COMPANIES
from pipeline.models import CompanyRecord, RawDocument, SignalMatch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ICP_CONFIG_PATH = PROJECT_ROOT / "config" / "icp.yaml"

_LEGAL_SUFFIX_RE = re.compile(
    r"(?:,?\s+\b(?:inc\.?|incorporated|llc|l\.l\.c\.|corp\.?|corporation|"
    r"co\.?|company|ltd\.?|limited|mfg\.?|manufacturing|industries|industrial|"
    r"technologies|technology|tech|systems|group|holdings|lp|llp|plc)\b\.?)+$",
    re.IGNORECASE,
)
_DISPLAY_LEGAL_RE = re.compile(
    r"(?:,?\s+\b(?:inc\.?|incorporated|llc|l\.l\.c\.|corp\.?|corporation|"
    r"ltd\.?|limited|lp|llp|plc)\b\.?)+$",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

_NON_MFG_VENDORS = {
    "oracle",
    "sap",
    "salesforce",
    "workday",
    "servicenow",
    "microsoft",
    "accenture",
    "deloitte",
    "infosys",
    "cognizant",
    "capgemini",
    "ibm",
}

_NON_US_COUNTRIES = {
    "uk",
    "united kingdom",
    "gb",
    "canada",
    "ca",
    "germany",
    "de",
    "france",
    "fr",
    "india",
    "in",
    "china",
    "cn",
    "mexico",
    "mx",
    "australia",
    "au",
    "singapore",
    "sg",
    "japan",
    "jp",
}


def load_icp_config(path: Path = ICP_CONFIG_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f).get("icp", {})


def normalize_company_name(name: str) -> str:
    """Normalize a company name by stripping legal/manufacturing suffixes and punctuation."""
    cleaned = name.strip()
    # Iteratively strip trailing suffixes like "Manufacturing, Inc."
    prev = None
    while prev != cleaned:
        prev = cleaned
        cleaned = _LEGAL_SUFFIX_RE.sub("", cleaned).strip(" ,.-")
    norm = _NON_ALNUM_RE.sub(" ", cleaned.lower()).strip()
    return norm or _NON_ALNUM_RE.sub(" ", name.lower()).strip()


def clean_display_name(name: str) -> str:
    """Clean display name (strip legal entity suffixes while preserving brand words)."""
    cleaned = _DISPLAY_LEGAL_RE.sub("", name.strip()).strip(" ,.-")
    if cleaned.isupper() and len(cleaned) > 4:
        cleaned = cleaned.title()
    return cleaned or name.strip()


# Pre-index seed companies by normalized name and domain
_SEED_BY_NORM: dict[str, Any] = {
    normalize_company_name(s.name): s for s in SEED_COMPANIES
}
_SEED_BY_DOMAIN: dict[str, Any] = {s.domain.lower(): s for s in SEED_COMPANIES}


def infer_domain(company_name: str, explicit_domain: Optional[str] = None) -> str:
    """Extract or infer a clean root domain for a company."""
    if explicit_domain:
        dom = explicit_domain.lower().strip()
        dom = dom.removeprefix("https://").removeprefix("http://").removeprefix("www.")
        dom = dom.split("/")[0]
        if dom:
            return dom

    norm = normalize_company_name(company_name)
    if norm in _SEED_BY_NORM:
        return _SEED_BY_NORM[norm].domain

    slug = _NON_ALNUM_RE.sub("", norm)
    return f"{slug}.com" if slug else "unknown.com"


class CompanyResolver:
    """Resolves, filters (staffing + US manufacturing ICP), and merges multi-source company data."""

    def __init__(self, icp_config_path: Path = ICP_CONFIG_PATH) -> None:
        self.icp = load_icp_config(icp_config_path)
        self.staffing_keywords: list[str] = [
            k.lower() for k in self.icp.get("staffing_agency_keywords", [])
        ]
        self.us_indicators: list[str] = [
            k.lower() for k in self.icp.get("us_location_indicators", [])
        ]
        self.mfg_keywords: list[str] = [
            k.lower() for k in self.icp.get("manufacturing_keywords", [])
        ]
        self.naics_prefixes: tuple[str, ...] = tuple(
            str(p) for p in self.icp.get("naics_prefixes", ["31", "32", "33"])
        )
        self.emp_min: int = int(self.icp.get("employee_min", 50))
        self.emp_max: int = int(self.icp.get("employee_max", 5000))

    def is_staffing_agency(self, company_name: str, docs: list[RawDocument]) -> bool:
        """Return True if the company matches staffing/recruiting agency keywords."""
        name_low = company_name.lower()
        if any(kw in name_low for kw in self.staffing_keywords):
            return True
        # Also check if job text explicitly declares recruiting on behalf of a client
        sample_text = " ".join(d.text[:500].lower() for d in docs[:3])
        if any(
            phrase in sample_text
            for phrase in ("our client is seeking", "staffing agency", "recruiting firm")
        ):
            return True
        return False

    def evaluate_icp(
        self,
        *,
        company_name: str,
        country: Optional[str],
        naics_code: Optional[str],
        employee_count: Optional[int],
        docs: list[RawDocument],
    ) -> tuple[bool, list[str]]:
        """Apply US manufacturing ICP filter (NAICS 31-33, US, 50-5000 employees)."""
        notes: list[str] = []

        # 1. Country check
        locs = " | ".join((d.location or "").lower() for d in docs if d.location)
        if normalize_company_name(company_name) in _NON_MFG_VENDORS and not naics_code:
            return False, [f"Excluded: non-manufacturing software/consulting vendor ({company_name})"]
        if country and country.strip().upper() != "US":
            return False, [f"Excluded: non-US country ({country})"]
        if not country and locs:
            if any(non_us in locs.split(",")[-1].strip() for non_us in _NON_US_COUNTRIES):
                if not any(us_ind in locs for us_ind in self.us_indicators):
                    return False, [f"Excluded: non-US location ({locs[:80]})"]
        notes.append("Country: US")

        # 2. Employee range check (when known)
        if employee_count is not None:
            if not (self.emp_min <= employee_count <= self.emp_max):
                return False, [
                    f"Excluded: employee count {employee_count} outside {self.emp_min}-{self.emp_max}"
                ]
            notes.append(f"Employees: {employee_count} (within {self.emp_min}-{self.emp_max})")
        else:
            notes.append(f"Employees: unverified (target {self.emp_min}-{self.emp_max})")

        # 3. Manufacturing / NAICS 31-33 check
        if naics_code:
            if str(naics_code).startswith(self.naics_prefixes):
                notes.append(f"NAICS {naics_code} (31-33 Manufacturing)")
                return True, notes
            return False, [f"Excluded: NAICS {naics_code} outside 31-33"]

        # Check SEC SIC codes if available
        sics = [
            str(s)
            for d in docs
            for s in ((d.metadata or {}).get("sics") or [])
        ]
        if sics:
            if any(s.startswith(("2", "3")) for s in sics):
                notes.append(f"SEC SIC {sics[0]} (Manufacturing)")
                return True, notes
            return False, [f"Excluded: SEC SIC {sics[0]} outside manufacturing"]

        # Fallback: manufacturing keyword evidence in company name or documents
        combined = f"{company_name} " + " ".join(
            f"{d.title} {d.text[:1000]}" for d in docs[:5]
        )
        combined_low = combined.lower()
        if any(kw in combined_low for kw in self.mfg_keywords):
            notes.append("Manufacturing ICP matched via operational keywords")
            return True, notes

        return False, ["Excluded: no NAICS 31-33 or manufacturing indicators found"]

    def resolve_and_merge(
        self,
        docs: list[RawDocument],
        verified_signals: list[SignalMatch],
    ) -> tuple[list[CompanyRecord], int]:
        """Resolve companies, filter staffing/non-ICP, and merge multi-source evidence.

        Returns (qualified_companies_with_or_without_signals, filtered_out_count).
        """
        docs_by_entity: dict[str, list[RawDocument]] = defaultdict(list)
        doc_to_entity: dict[str, str] = {}

        for doc in docs:
            norm = normalize_company_name(doc.company_name)
            seed = _SEED_BY_DOMAIN.get((doc.company_domain or "").lower()) or _SEED_BY_NORM.get(norm)
            if seed:
                entity_key = seed.domain.lower()
            elif doc.company_domain:
                entity_key = infer_domain(doc.company_name, doc.company_domain)
            else:
                entity_key = f"name:{norm}"
            docs_by_entity[entity_key].append(doc)
            doc_to_entity[doc.doc_id] = entity_key

        signals_by_entity: dict[str, list[SignalMatch]] = defaultdict(list)
        for sig in verified_signals:
            entity_key = doc_to_entity.get(sig.doc_id)
            if entity_key:
                signals_by_entity[entity_key].append(sig)

        companies: list[CompanyRecord] = []
        filtered_out = 0

        for entity_key, ent_docs in docs_by_entity.items():
            ent_signals = signals_by_entity.get(entity_key, [])
            # Only keep companies that either have verified signals or were explicitly queried with docs
            if not ent_signals:
                continue

            raw_names = sorted({d.company_name for d in ent_docs if d.company_name})
            seed = _SEED_BY_DOMAIN.get(entity_key) or _SEED_BY_NORM.get(
                normalize_company_name(raw_names[0])
            )
            canonical = seed.name if seed else clean_display_name(raw_names[0])
            domain = seed.domain if seed else infer_domain(canonical, ent_docs[0].company_domain)

            # Staffing agency filter
            if any(self.is_staffing_agency(rn, ent_docs) for rn in raw_names):
                filtered_out += 1
                continue

            country = seed.country if seed else next(
                (d.country for d in ent_docs if d.country), "US"
            )
            naics = seed.naics_code if seed else next(
                (d.naics_code for d in ent_docs if d.naics_code), None
            )
            emp_count = seed.employee_count if seed else next(
                (d.employee_count for d in ent_docs if d.employee_count is not None), None
            )

            icp_ok, icp_notes = self.evaluate_icp(
                company_name=canonical,
                country=country,
                naics_code=naics,
                employee_count=emp_count,
                docs=ent_docs,
            )
            if not icp_ok:
                filtered_out += 1
                continue

            # Deduplicate signal instances per (signal_id, doc_id, detection_mode)
            deduped: list[SignalMatch] = []
            seen_sig_keys: set[tuple[str, str]] = set()
            for sig in ent_signals:
                sk = (sig.signal_id, sig.doc_id)
                if sk not in seen_sig_keys:
                    seen_sig_keys.add(sk)
                    deduped.append(sig)

            dates = [s.published_date for s in deduped if s.published_date]
            latest_date = max(dates) if dates else None

            cid = hashlib.sha1(domain.encode("utf-8")).hexdigest()[:12]
            companies.append(
                CompanyRecord(
                    company_id=cid,
                    canonical_name=canonical,
                    raw_names=raw_names,
                    domain=domain,
                    country=country,
                    naics_code=naics,
                    employee_count=emp_count,
                    icp_qualified=True,
                    icp_notes=icp_notes,
                    source_types=sorted({d.source_type for d in ent_docs}),
                    source_categories=sorted({d.source_category for d in ent_docs}),
                    docs_analyzed=len(ent_docs),
                    signals=deduped,
                    latest_signal_date=latest_date,
                )
            )

        return companies, filtered_out
