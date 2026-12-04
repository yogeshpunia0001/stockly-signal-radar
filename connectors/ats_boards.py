"""Public Greenhouse & Lever ATS board connectors with curated 35+ US manufacturing seed list."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from connectors.base import BaseConnector, clean_html_text
from pipeline.models import RawDocument


@dataclass(frozen=True)
class SeedCompany:
    name: str
    domain: str
    ats: str  # "greenhouse" or "lever"
    token: str
    naics_code: str = "33"
    employee_count: int = 500
    country: str = "US"


# Curated seed list of 38 real US manufacturing / hardware / industrial companies
SEED_COMPANIES: list[SeedCompany] = [
    SeedCompany("Formlabs", "formlabs.com", "greenhouse", "formlabs", "333249", 700),
    SeedCompany("Markforged", "markforged.com", "greenhouse", "markforged", "333249", 450),
    SeedCompany("Desktop Metal", "desktopmetal.com", "greenhouse", "desktopmetal", "333249", 800),
    SeedCompany("Carbon", "carbon3d.com", "greenhouse", "carbon", "333249", 500),
    SeedCompany("Divergent", "divergent3d.com", "greenhouse", "divergent", "336390", 400),
    SeedCompany("Hadrian", "hadrian.co", "greenhouse", "hadrian", "332710", 250),
    SeedCompany("Relativity Space", "relativityspace.com", "greenhouse", "relativity", "336414", 1100),
    SeedCompany("Anduril", "anduril.com", "greenhouse", "andurilindustries", "336411", 3200),
    SeedCompany("Shield AI", "shield.ai", "lever", "shieldai", "336411", 900),
    SeedCompany("Skydio", "skydio.com", "greenhouse", "skydio", "336411", 800),
    SeedCompany("Zipline", "flyzipline.com", "greenhouse", "flyzipline", "336411", 1200),
    SeedCompany("Joby Aviation", "jobyaviation.com", "greenhouse", "jobyaviation", "336411", 1800),
    SeedCompany("Archer Aviation", "archer.com", "greenhouse", "archer", "336411", 900),
    SeedCompany("Beta Technologies", "beta.team", "greenhouse", "betatechnologies", "336411", 700),
    SeedCompany("Rivian", "rivian.com", "greenhouse", "rivian", "336111", 4800),
    SeedCompany("Lucid Motors", "lucidmotors.com", "greenhouse", "lucidmotors", "336111", 4500),
    SeedCompany("QuantumScape", "quantumscape.com", "greenhouse", "quantumscape", "335910", 850),
    SeedCompany("Form Energy", "formenergy.com", "greenhouse", "formenergy", "335910", 750),
    SeedCompany("Redwood Materials", "redwoodmaterials.com", "greenhouse", "redwoodmaterials", "335910", 1200),
    SeedCompany("Sila Nanotechnologies", "silanano.com", "greenhouse", "silananotechnologies", "335910", 400),
    SeedCompany("Enphase Energy", "enphase.com", "greenhouse", "enphase", "335999", 2800),
    SeedCompany("First Solar", "firstsolar.com", "greenhouse", "firstsolar", "334413", 4500),
    SeedCompany("Array Technologies", "arraytechinc.com", "greenhouse", "arraytechnologies", "335999", 1000),
    SeedCompany("Verkada", "verkada.com", "greenhouse", "verkada", "334290", 2000),
    SeedCompany("Samsara", "samsara.com", "greenhouse", "samsara", "334513", 3000),
    SeedCompany("Gecko Robotics", "geckorobotics.com", "greenhouse", "geckorobotics", "333999", 350),
    SeedCompany("Sarcos", "sarcos.com", "greenhouse", "sarcos", "333999", 250),
    SeedCompany("Agility Robotics", "agilityrobotics.com", "greenhouse", "agilityrobotics", "333999", 250),
    SeedCompany("Locus Robotics", "locusrobotics.com", "greenhouse", "locusrobotics", "333924", 550),
    SeedCompany("Symbotic", "symbotic.com", "greenhouse", "symbotic", "333922", 1500),
    SeedCompany("Berkshire Grey", "berkshiregrey.com", "greenhouse", "berkshiregrey", "333922", 350),
    SeedCompany("Velo3D", "velo3d.com", "lever", "velo3d", "333249", 300),
    SeedCompany("Essentium", "essentium.com", "greenhouse", "essentium", "333249", 200),
    SeedCompany("Xometry", "xometry.com", "greenhouse", "xometry", "332710", 900),
    SeedCompany("Fast Radius", "fastradius.com", "greenhouse", "fastradius", "332710", 250),
    SeedCompany("Rocket Lab", "rocketlabusa.com", "greenhouse", "rocketlab", "336414", 2000),
    SeedCompany("Saildrone", "saildrone.com", "greenhouse", "saildrone", "336611", 300),
    SeedCompany("Hermeus", "hermeus.com", "lever", "hermeus", "336411", 200),
    SeedCompany("Astranis", "astranis.com", "greenhouse", "astranis", "336414", 500),
    SeedCompany("Zoox", "zoox.com", "lever", "zoox", "336111", 2500),
    SeedCompany("Nuro", "nuro.ai", "greenhouse", "nuro", "336111", 800),
    SeedCompany("Kodiak Robotics", "kodiak.ai", "greenhouse", "kodiak", "336111", 300),
    SeedCompany("Seurat Technologies", "seurat.com", "greenhouse", "seurat", "333249", 120),
    SeedCompany("Ambi Robotics", "ambirobotics.com", "lever", "ambirobotics", "333922", 150),
    SeedCompany("Epirus", "epirusinc.com", "greenhouse", "epirus", "336411", 400),
    SeedCompany("Figure AI", "figure.ai", "greenhouse", "figureai", "333999", 500),
    SeedCompany("Apptronik", "apptronik.com", "greenhouse", "apptronik", "333999", 350),
    SeedCompany("Vast", "vastspace.com", "greenhouse", "vast", "336414", 600),
    SeedCompany("Ursa Major", "ursamajor.com", "greenhouse", "ursamajor", "336414", 400),
    SeedCompany("Muon Space", "muonspace.com", "greenhouse", "muonspace", "336414", 250),
    SeedCompany("Planet Labs", "planet.com", "greenhouse", "planetlabs", "336414", 900),
    SeedCompany("Oklo", "oklo.com", "greenhouse", "oklo", "335999", 200),
    SeedCompany("Kairos Power", "kairospower.com", "greenhouse", "kairospower", "335999", 450),
    SeedCompany("ChargePoint", "chargepoint.com", "greenhouse", "chargepoint", "335999", 1400),
]


class ATSBoardsConnector(BaseConnector):
    """Fetches public job postings from Greenhouse and Lever APIs."""

    source_name = "ats_boards"

    GREENHOUSE_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
    LEVER_URL = "https://api.lever.co/v0/postings/{token}"

    def resolve_targets(
        self,
        *,
        companies: Optional[list[str]] = None,
        domain: Optional[str] = None,
        max_companies: int = 15,
    ) -> list[SeedCompany]:
        """Select seed companies or synthesize candidate ATS entries for a requested domain/company."""
        if domain:
            clean_dom = domain.lower().strip().removeprefix("https://").removeprefix("http://")
            clean_dom = clean_dom.removeprefix("www.").split("/")[0]
            matches = [c for c in SEED_COMPANIES if c.domain.lower() == clean_dom]
            if matches:
                return matches
            slug = clean_dom.split(".")[0]
            pretty_name = slug.replace("-", " ").title()
            # Probe both Greenhouse and Lever for an arbitrary domain
            return [
                SeedCompany(pretty_name, clean_dom, "greenhouse", slug),
                SeedCompany(pretty_name, clean_dom, "lever", slug),
            ]

        if companies:
            wanted = [c.strip().lower() for c in companies if c.strip()]
            matched: list[SeedCompany] = []
            for target in wanted:
                found = [
                    s
                    for s in SEED_COMPANIES
                    if target in s.name.lower() or target in s.domain.lower() or target == s.token.lower()
                ]
                if found:
                    for item in found:
                        if item not in matched:
                            matched.append(item)
                else:
                    slug = "".join(ch for ch in target if ch.isalnum())
                    matched.append(SeedCompany(target.title(), f"{slug}.com", "greenhouse", slug))
                    matched.append(SeedCompany(target.title(), f"{slug}.com", "lever", slug))
            return matched[: max_companies * 2]

        return SEED_COMPANIES[:max_companies]

    def fetch(
        self,
        *,
        companies: Optional[list[str]] = None,
        domain: Optional[str] = None,
        max_companies: int = 15,
    ) -> list[RawDocument]:
        """Fetch job postings across target Greenhouse/Lever boards."""
        targets = self.resolve_targets(
            companies=companies, domain=domain, max_companies=max_companies
        )
        documents: list[RawDocument] = []

        for company in targets:
            if company.ats == "greenhouse":
                docs = self._fetch_greenhouse(company)
            elif company.ats == "lever":
                docs = self._fetch_lever(company)
            else:
                docs = []
            documents.extend(docs)

        self.stats.docs_fetched += len(documents)
        return documents

    def _fetch_greenhouse(self, company: SeedCompany) -> list[RawDocument]:
        url = self.GREENHOUSE_URL.format(token=company.token)
        data = self.request_json(
            "GET",
            url,
            cache_source="greenhouse",
            cache_query={"token": company.token},
            params={"content": "true"},
        )
        if not isinstance(data, dict):
            return []

        docs: list[RawDocument] = []
        for job in data.get("jobs", []) or []:
            title = (job.get("title") or "").strip()
            raw_content = job.get("content") or ""
            text = clean_html_text(raw_content)
            if not text:
                continue
            loc = ""
            if isinstance(job.get("location"), dict):
                loc = (job["location"].get("name") or "").strip()
            updated_at = job.get("updated_at") or job.get("first_published")
            published_date = str(updated_at)[:10] if updated_at else None
            job_id = str(job.get("id") or "")
            depts = [
                d.get("name", "")
                for d in (job.get("departments") or [])
                if isinstance(d, dict)
            ]
            docs.append(
                RawDocument(
                    doc_id=f"gh:{company.token}:{job_id}",
                    source_type="greenhouse",
                    source_category="job_posting",
                    company_name=company.name,
                    company_domain=company.domain,
                    title=title,
                    text=f"{title}\n\n{text}",
                    url=job.get("absolute_url") or "",
                    published_date=published_date,
                    location=loc,
                    country=company.country,
                    naics_code=company.naics_code,
                    employee_count=company.employee_count,
                    metadata={
                        "ats": "greenhouse",
                        "token": company.token,
                        "departments": depts,
                        "first_published": job.get("first_published"),
                        "updated_at": job.get("updated_at"),
                    },
                )
            )
        return docs

    def _fetch_lever(self, company: SeedCompany) -> list[RawDocument]:
        url = self.LEVER_URL.format(token=company.token)
        data = self.request_json(
            "GET",
            url,
            cache_source="lever",
            cache_query={"token": company.token},
            params={"mode": "json"},
        )
        if not isinstance(data, list):
            return []

        docs: list[RawDocument] = []
        for job in data:
            if not isinstance(job, dict):
                continue
            title = (job.get("text") or "").strip()
            parts: list[str] = []
            if job.get("descriptionPlain"):
                parts.append(str(job["descriptionPlain"]))
            elif job.get("description"):
                parts.append(clean_html_text(str(job["description"])))

            for lst in job.get("lists", []) or []:
                if isinstance(lst, dict):
                    header = lst.get("text") or ""
                    body = clean_html_text(str(lst.get("content") or ""))
                    if header or body:
                        parts.append(f"{header}\n{body}".strip())

            if job.get("additionalPlain"):
                parts.append(str(job["additionalPlain"]))
            elif job.get("additional"):
                parts.append(clean_html_text(str(job["additional"])))

            text = "\n\n".join(p for p in parts if p).strip()
            if not text:
                continue

            cats = job.get("categories") or {}
            loc = (cats.get("location") or "") if isinstance(cats, dict) else ""
            created_ms = job.get("createdAt")
            published_date = None
            if isinstance(created_ms, (int, float)) and created_ms > 0:
                from datetime import datetime, timezone

                published_date = datetime.fromtimestamp(
                    created_ms / 1000.0, tz=timezone.utc
                ).strftime("%Y-%m-%d")

            job_id = str(job.get("id") or "")
            docs.append(
                RawDocument(
                    doc_id=f"lever:{company.token}:{job_id}",
                    source_type="lever",
                    source_category="job_posting",
                    company_name=company.name,
                    company_domain=company.domain,
                    title=title,
                    text=f"{title}\n\n{text}",
                    url=job.get("hostedUrl") or job.get("applyUrl") or "",
                    published_date=published_date,
                    location=loc,
                    country=company.country,
                    naics_code=company.naics_code,
                    employee_count=company.employee_count,
                    metadata={
                        "ats": "lever",
                        "token": company.token,
                        "team": cats.get("team") if isinstance(cats, dict) else None,
                        "department": cats.get("department") if isinstance(cats, dict) else None,
                    },
                )
            )
        return docs
