"""SEC EDGAR Full-Text Search API connector for 10-K/10-Q manufacturing supply chain signals."""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Optional

from dotenv import load_dotenv

from connectors.ats_boards import SEED_COMPANIES
from connectors.base import BaseConnector, clean_html_text
from pipeline.models import RawDocument

load_dotenv()

DEFAULT_SEC_QUERIES = [
    '"material shortages" "production"',
    '"excess inventory" "shortages"',
    '"supplier delays" "inventory"',
    '"reduce inventory" "service" manufacturing',
]


class SecEdgarConnector(BaseConnector):
    """Searches SEC EDGAR 10-K and 10-Q filings via efts.sec.gov/LATEST/search-index."""

    source_name = "sec_edgar"
    SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.user_agent = os.getenv(
            "SEC_USER_AGENT", "StocklySignalRadar contact@example.com"
        ).strip()

    @staticmethod
    def _strip_entity_cik(display_name: str) -> str:
        """Convert 'ACME CORP (ACME, ACME-WT) (CIK 0001234567)' -> 'ACME CORP'."""
        cleaned = re.sub(r"\s*\(CIK\s*\d+\)", "", display_name, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*\([A-Z0-9.,\s/-]{1,30}\)\s*$", "", cleaned)
        return cleaned.strip()

    @staticmethod
    def _build_filing_url(adsh: str, cik: str, doc_file: Optional[str] = None) -> str:
        cik_num = str(cik).lstrip("0") or str(cik)
        adsh_nodash = adsh.replace("-", "")
        if doc_file:
            return f"https://www.sec.gov/Archives/edgar/data/{cik_num}/{adsh_nodash}/{doc_file}"
        return f"https://www.sec.gov/Archives/edgar/data/{cik_num}/{adsh_nodash}/{adsh}-index.htm"

    def _fetch_filing_excerpt(
        self, adsh: str, cik: str, doc_file: str, keywords: list[str]
    ) -> str:
        """Fetch and cache a filing's matching paragraph excerpts when available."""
        if not doc_file or not cik or not adsh:
            return ""
        url = self._build_filing_url(adsh, cik, doc_file)
        cache_query = {"filing_url": url}
        cached = self.read_cache("sec_edgar_doc", cache_query)
        raw_text: Optional[str] = cached.get("text") if isinstance(cached, dict) else None

        if raw_text is None:
            self.stats.requests_made += 1
            try:
                resp = self.session.get(
                    url,
                    headers={"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"},
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                # Limit parsing to first 1.5MB so huge 10-Ks stay fast
                raw_text = clean_html_text(resp.text[:1_500_000])
                self.write_cache("sec_edgar_doc", cache_query, {"text": raw_text})
            except Exception as exc:
                self.stats.errors += 1
                self.stats.error_messages.append(f"SEC doc fetch {url}: {exc}")
                return ""

        if not raw_text:
            return ""

        # Extract paragraphs around matching keywords (up to ~6000 chars)
        paragraphs = [p.strip() for p in raw_text.split("\n") if len(p.strip()) > 40]
        matched_paras: list[str] = []
        lower_kws = [k.lower() for k in keywords if len(k) >= 4]
        for idx, para in enumerate(paragraphs):
            p_low = para.lower()
            if any(kw in p_low for kw in lower_kws):
                start = max(0, idx - 1)
                end = min(len(paragraphs), idx + 2)
                snippet = "\n".join(paragraphs[start:end])
                if snippet not in matched_paras:
                    matched_paras.append(snippet)
            if sum(len(m) for m in matched_paras) >= 5500:
                break

        return "\n\n".join(matched_paras)[:6000]

    def fetch(
        self,
        *,
        companies: Optional[list[str]] = None,
        domain: Optional[str] = None,
        max_results: int = 15,
        fetch_excerpts: bool = True,
    ) -> list[RawDocument]:
        """Search SEC EDGAR 10-K/10-Q filings for supply chain pain signals."""
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }

        queries = list(DEFAULT_SEC_QUERIES)
        entity_filter: Optional[str] = None
        if domain:
            clean_dom = (
                domain.lower()
                .strip()
                .removeprefix("https://")
                .removeprefix("http://")
                .removeprefix("www.")
                .split("/")[0]
            )
            seed_match = next(
                (s for s in SEED_COMPANIES if s.domain.lower() == clean_dom), None
            )
            if seed_match:
                entity_filter = seed_match.name
            else:
                entity_filter = clean_dom.split(".")[0].replace("-", " ")
        elif companies and len(companies) == 1:
            entity_filter = companies[0].strip()

        documents: list[RawDocument] = []
        seen_ids: set[str] = set()
        per_cik_count: dict[str, int] = {}
        end_dt = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        for q in queries:
            if len(documents) >= max_results:
                break
            params: dict[str, Any] = {
                "q": q,
                "forms": "10-K,10-Q",
                "dateRange": "custom",
                "startdt": "2024-01-01",
                "enddt": end_dt,
            }
            if entity_filter:
                params["entityName"] = entity_filter

            data = self.request_json(
                "GET",
                self.SEARCH_URL,
                cache_source="sec_edgar",
                cache_query={"params": params},
                params=params,
                headers=headers,
            )
            if not isinstance(data, dict):
                continue

            hits = ((data.get("hits") or {}).get("hits")) or []
            keywords = re.findall(r"[a-zA-Z]{4,}", q)

            for hit in hits:
                if len(documents) >= max_results:
                    break
                if not isinstance(hit, dict):
                    continue
                hit_id = str(hit.get("_id") or "")
                src = hit.get("_source") or {}
                if not isinstance(src, dict):
                    continue

                adsh = str(src.get("adsh") or hit_id.split(":")[0] or "")
                ciks = src.get("ciks") or []
                cik = str(ciks[0]) if ciks else ""
                display_names = src.get("display_names") or []
                raw_name = str(display_names[0]) if display_names else "Unknown SEC Filer"
                company_name = self._strip_entity_cik(raw_name)

                # Filter to manufacturing SIC codes (2000-3999, esp 3000-3999) when present
                sics = [str(s) for s in (src.get("sics") or [])]
                if not entity_filter and sics:
                    if not any(s.startswith(("2", "3")) for s in sics):
                        continue

                doc_key = f"{adsh}:{cik}"
                if doc_key in seen_ids:
                    continue
                if not entity_filter and per_cik_count.get(cik, 0) >= 2:
                    continue
                seen_ids.add(doc_key)
                per_cik_count[cik] = per_cik_count.get(cik, 0) + 1

                doc_file = hit_id.split(":", 1)[1] if ":" in hit_id else ""
                filing_url = self._build_filing_url(adsh, cik, doc_file or None)
                form_type = str(src.get("form") or "10-K")
                file_date = str(src.get("file_date") or "")[:10] or None

                # Build text from filing excerpt (and fallback to search summary/snippets)
                excerpt = ""
                if fetch_excerpts and doc_file:
                    excerpt = self._fetch_filing_excerpt(adsh, cik, doc_file, keywords)

                if not excerpt:
                    # Fallback summary from metadata if full doc excerpt unavailable
                    biz_locs = ", ".join(src.get("biz_locations") or [])
                    excerpt = (
                        f"{company_name} SEC Form {form_type} filed {file_date or 'N/A'} "
                        f"({biz_locs}). Matched search query: {q}."
                    )

                documents.append(
                    RawDocument(
                        doc_id=f"sec:{adsh}:{cik}",
                        source_type="sec_edgar",
                        source_category="sec_filing",
                        company_name=company_name,
                        company_domain=None,
                        title=f"SEC Form {form_type} ({file_date or 'Recent'})",
                        text=excerpt,
                        url=filing_url,
                        published_date=file_date,
                        location=", ".join(src.get("biz_locations") or []),
                        country="US",
                        naics_code="33" if any(s.startswith("3") for s in sics) else None,
                        metadata={
                            "form": form_type,
                            "adsh": adsh,
                            "cik": cik,
                            "sics": sics,
                            "query": q,
                        },
                    )
                )

        self.stats.docs_fetched += len(documents)
        return documents
