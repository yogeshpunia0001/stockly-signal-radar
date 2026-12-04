"""Adzuna US job search connector with strict 4-query live call cap per run."""

from __future__ import annotations

import os
from typing import Optional

from dotenv import load_dotenv

from connectors.base import BaseConnector, clean_html_text
from pipeline.models import RawDocument

load_dotenv()

DEFAULT_ADZUNA_QUERIES = [
    "supply chain planner manufacturing",
    "materials manager shortage MRP",
    "production planner safety stock",
    "inventory optimization kanban PFEP",
]


class AdzunaConnector(BaseConnector):
    """Fetches US job postings via Adzuna API with a strict 4 uncached live call cap."""

    source_name = "adzuna"
    BASE_URL = "https://api.adzuna.com/v1/api/jobs/us/search/1"
    MAX_LIVE_CALLS_PER_RUN = 4

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.app_id = os.getenv("ADZUNA_APP_ID", "").strip()
        self.app_key = os.getenv("ADZUNA_APP_KEY", "").strip()

    def build_queries(
        self,
        *,
        query: Optional[str] = None,
        companies: Optional[list[str]] = None,
        domain: Optional[str] = None,
    ) -> list[str]:
        """Build up to 4 search queries from user request or defaults."""
        if domain:
            slug = (
                domain.lower()
                .strip()
                .removeprefix("https://")
                .removeprefix("http://")
                .removeprefix("www.")
                .split(".")[0]
                .replace("-", " ")
            )
            return [
                f"{slug} supply chain",
                f"{slug} planner inventory",
            ][: self.MAX_LIVE_CALLS_PER_RUN]

        if companies:
            queries = [f"{c.strip()} supply chain planner" for c in companies if c.strip()]
            return queries[: self.MAX_LIVE_CALLS_PER_RUN]

        if query and query.strip():
            base = query.strip()
            queries = [base]
            for fallback in DEFAULT_ADZUNA_QUERIES:
                if fallback.lower() != base.lower() and len(queries) < self.MAX_LIVE_CALLS_PER_RUN:
                    queries.append(fallback)
            return queries[: self.MAX_LIVE_CALLS_PER_RUN]

        return list(DEFAULT_ADZUNA_QUERIES[: self.MAX_LIVE_CALLS_PER_RUN])

    def fetch(
        self,
        *,
        query: Optional[str] = None,
        companies: Optional[list[str]] = None,
        domain: Optional[str] = None,
        results_per_page: int = 20,
    ) -> list[RawDocument]:
        """Fetch Adzuna postings, capping uncached live API calls at 4 per run."""
        if not self.app_id or not self.app_key:
            self.stats.errors += 1
            self.stats.error_messages.append(
                "Missing ADZUNA_APP_ID or ADZUNA_APP_KEY in environment."
            )
            return []

        queries = self.build_queries(query=query, companies=companies, domain=domain)
        documents: list[RawDocument] = []
        live_calls_made = 0

        for q in queries:
            cache_query = {"what": q, "results_per_page": results_per_page, "country": "us"}
            cached = self.read_cache("adzuna", cache_query)
            if cached is not None:
                data = cached
            else:
                if live_calls_made >= self.MAX_LIVE_CALLS_PER_RUN:
                    break
                live_calls_made += 1
                params = {
                    "app_id": self.app_id,
                    "app_key": self.app_key,
                    "what": q,
                    "results_per_page": results_per_page,
                    "content-type": "application/json",
                }
                data = self.request_json(
                    "GET",
                    self.BASE_URL,
                    cache_source="adzuna",
                    cache_query=cache_query,
                    params=params,
                )

            if not isinstance(data, dict):
                continue

            for item in data.get("results", []) or []:
                if not isinstance(item, dict):
                    continue
                comp_obj = item.get("company") or {}
                comp_name = (
                    comp_obj.get("display_name") if isinstance(comp_obj, dict) else None
                ) or "Unknown Company"
                title = (item.get("title") or "").strip()
                desc = clean_html_text(str(item.get("description") or ""))
                if not desc:
                    continue
                loc_obj = item.get("location") or {}
                loc = (
                    loc_obj.get("display_name") if isinstance(loc_obj, dict) else ""
                ) or ""
                created = item.get("created")
                published_date = str(created)[:10] if created else None
                job_id = str(item.get("id") or "")
                cat_obj = item.get("category") or {}
                cat_label = cat_obj.get("label") if isinstance(cat_obj, dict) else None

                documents.append(
                    RawDocument(
                        doc_id=f"adzuna:{job_id}",
                        source_type="adzuna",
                        source_category="job_posting",
                        company_name=comp_name.strip(),
                        company_domain=None,
                        title=title,
                        text=f"{title}\n\n{desc}",
                        url=item.get("redirect_url") or "",
                        published_date=published_date,
                        location=loc,
                        country="US",
                        metadata={
                            "query": q,
                            "category": cat_label,
                            "salary_min": item.get("salary_min"),
                            "salary_max": item.get("salary_max"),
                        },
                    )
                )

        self.stats.docs_fetched += len(documents)
        return documents
