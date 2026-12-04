# Stockly Signal Radar

An evidence-verified buying-signal radar that discovers US manufacturing accounts experiencing inventory, shortage, planning, and supplier-collaboration pain across public ATS job boards (Greenhouse & Lever), Adzuna job listings, and SEC EDGAR 10-K/10-Q filings—scoring each account transparently and generating grounded sales handoff briefs.

---

## 1. Architecture Overview (`source -> extract -> resolve -> score -> output`)

```
+-----------------------------------------------------------------------------+
| 1. SOURCE CONNECTORS (connectors/)                                          |
|  - ATSBoardsConnector (Greenhouse & Lever public JSON APIs, 45 US seed cos) |
|  - AdzunaConnector (Adzuna US Job Search API, capped at <=4 live calls/run) |
|  - SecEdgarConnector (SEC EDGAR EFTS 10-K/10-Q full-text search)            |
|  - BaseConnector: SHA-256 disk cache in data/cache/ (0 API calls on repeat) |
+-----------------------------------------------------------------------------+
                                      |
                                      v
+-----------------------------------------------------------------------------+
| 2. EXTRACT & VERIFY (pipeline/detector.py, pipeline/verifier.py)            |
|  - Pass A: Fast regex/keyword pass over config/signals.yaml (15 signals)    |
|  - Pass B: Cross-posting check for difficulty_hiring_experienced_planners   |
|  - Pass C: Gemini structured outputs (google-genai + Pydantic schema)       |
|  - Hard Guardrail: verify_signals() normalizes whitespace/case and drops    |
|    any match whose evidence_quote is not a verbatim substring of raw text.  |
+-----------------------------------------------------------------------------+
                                      |
                                      v
+-----------------------------------------------------------------------------+
| 3. RESOLVE & FILTER (pipeline/resolver.py, config/icp.yaml)                 |
|  - Strip legal/manufacturing suffixes (Inc, LLC, Corp, Mfg, Manufacturing)  |
|  - Infer/match root domains and merge multi-source evidence per company     |
|  - Filter staffing agencies & non-US / non-manufacturing ICP (NAICS 31-33)  |
+-----------------------------------------------------------------------------+
                                      |
                                      v
+-----------------------------------------------------------------------------+
| 4. SCORE & HANDOFF (pipeline/scorer.py, pipeline/sales_handoff.py)          |
|  - Explainable ScoreBreakdown (weight * confidence * recency + breadth +    |
|    source diversity) with Conditional/Low tier cap (never Hot)              |
|  - Persona mapping + 1-line outreach angle quoting verbatim evidence        |
+-----------------------------------------------------------------------------+
                                      |
                                      v
+-----------------------------------------------------------------------------+
| 5. OUTPUT (api/main.py, ui/app.py, outputs/)                                |
|  - FastAPI REST API (/scan, /companies, /export/csv, /export/json, /logs)   |
|  - Streamlit Dashboard (Scan Runner, Leaderboard, Drill-down, Cost Log)     |
+-----------------------------------------------------------------------------+
```

---

## 2. Setup & Run Instructions

### Prerequisites
- Python 3.10+ (tested on Python 3.14)
- `.env` in project root with:
  ```env
  GEMINI_API_KEY=...
  ADZUNA_APP_ID=...
  ADZUNA_APP_KEY=...
  SEC_USER_AGENT="StocklySignalRadar your-email@domain.com"
  ```

### Installation
```bash
pip install -r requirements.txt
```

### Start the FastAPI Backend
```bash
uvicorn api.main:app --reload --port 8000
```
Interactive API docs are available at `http://127.0.0.1:8000/docs`.

### Start the Streamlit Dashboard
In a second terminal:
```bash
streamlit run ui/app.py
```
The UI connects automatically to `http://127.0.0.1:8000` (configurable in the sidebar, with automatic local pipeline fallback if the API server is offline).

### Run Tests & Evaluation
```bash
# Unit & FastAPI integration tests
python3 -m unittest discover -s tests -v

# 45-document evaluation benchmark
python3 eval/run_eval.py
```

---

## 3. How to Add a New Source Connector

1. Create a module under `connectors/` (e.g., `connectors/my_source.py`) subclassing `BaseConnector` from `connectors/base.py`.
2. Set `source_name = "my_source"` and use `self.request_json(...)` (or `read_cache`/`write_cache`) so every HTTP call gets deterministic SHA-256 disk caching in `data/cache/` and automatic stats tracking (`requests_made`, `cache_hits`, `errors`, `retries`).
3. Map each fetched item into `pipeline.models.RawDocument` (`doc_id`, `source_type`, `source_category` `"job_posting"` or `"sec_filing"`, `company_name`, `title`, cleaned `text`, `url`, `published_date`, `country`, `naics_code`, `employee_count`).
4. Register the new source in `pipeline/orchestrator.py` (`run_scan`), `pipeline/models.py` (`ScanRequest.sources`), and `ui/app.py`.

---

## 4. How to Add or Edit a Signal in `config/signals.yaml`

All 15 Stockly buying signals live in `config/signals.yaml`—no code changes are required to tune patterns or add a signal:

```yaml
  - id: my_new_signal
    name: Human Readable Signal Name
    strength: High            # Very high (5.0) | High (4.0) | Medium-high (3.0) | Conditional (1.0) | Low (0.5)
    weight: 4.0
    stockly_modules:
      - Shortage Management
      - Replenishment
    description: Concise operational pain description.
    direct_patterns:
      - "\\bmy regex pattern\\b"
    indirect_cues:
      - Semantic cue passed to Gemini structured extraction.
```

`SignalDetector` automatically compiles `direct_patterns` and injects `indirect_cues` into the Gemini structured output prompt on startup.

---

## 5. Explainable Scoring Formula & Tier Rules

Each company's `ScoreBreakdown` in `pipeline/scorer.py` is computed deterministically:

1. **Per-Signal Points** (grouped by distinct `signal_id`):
   $$\text{best\_pts} = \text{weight} \times \text{confidence} \times \text{recency\_multiplier}$$
   - **Strength weights**: `Very high = 5.0`, `High = 4.0`, `Medium-high = 3.0`, `Conditional = 1.0`, `Low = 0.5`.
   - **Recency multiplier**: `<=30d -> 1.0`, `31–90d -> 0.85`, `91–180d -> 0.70`, `>180d -> 0.50` (missing date defaults to `0.85`).
   - **Corroboration bonus**: up to 2 additional occurrences of the same `signal_id` add $+0.15 \times \text{best\_pts}$ each (preventing duplicate-posting inflation).
2. **Breadth Bonus**:
   $$\text{breadth\_bonus} = \max(0, \text{distinct\_signal\_count} - 1) \times 1.5$$
3. **Source Diversity Bonus**:
   - $+4.0$ if verified signals come from **both** `"job_posting"` and `"sec_filing"` sources.
4. **Total Score & Tiers**:
   $$\text{total\_score} = \text{raw\_signal\_score} + \text{breadth\_bonus} + \text{source\_diversity\_bonus}$$
   - `Hot`: `>= 14.0`
   - `Warm`: `7.0 – 13.99`
   - `Watch`: `2.0 – 6.99`
   - `Cold`: `< 2.0`
5. **Hard Guardrail**: Signals of strength `Conditional` and/or `Low` alone can **never** assign tier `Hot` (capped at `Warm` when `Conditional` is present, or `Watch` when only `Low` signals are present; the cap reason is recorded in `ScoreBreakdown.tier_cap_reason`).

---

## 6. Cost per 100 Documents Processed (Observed Telemetry)

From our live sample run (`run_id: 52b4424354`) across ATS boards, Adzuna, and SEC EDGAR:

- **Total documents fetched & regex-scanned**: `7,697` (`7,595` ATS + `22` Adzuna + `80` SEC EDGAR)
- **Documents routed to Gemini** (`gemini-3.5-flash-lite` fallback; primary `gemini-2.5-flash` at `$0.30 / 1M` input, `$2.50 / 1M` output): `99` live LLM calls + `31` LLM cache hits (`248,202` input tokens, `5,960` output tokens)
- **Total run LLM cost**: **`$0.089361`**
- **Cost per 100 total fetched documents** (with local regex pre-filter & balanced 3-doc/company LLM routing): **`~$0.0012` per 100 docs**
- **Cost per 100 LLM-evaluated documents**: **`~$0.090` per 100 LLM docs** on the full multi-company sample run (`$0.089361 / 99 * 100`), and **`~$0.061` per 100 LLM docs** on the 45-doc eval benchmark (`$0.02255 / 37 * 100`).
- Repeat runs with `use_cache=True` hit SHA-256 disk caches for **$0.00** incremental API cost.

---

## 7. Sample Run Results (48 Qualified Companies, 42 High/Very High)

Exported to `outputs/sample_run_25_companies.csv` and `outputs/sample_run_25_companies.json`:
- **48 qualified US manufacturing companies** (`42` with at least one `Very high` or `High` signal; `1` non-manufacturing software vendor filtered out).
- **691 verified signals** (`693` raw detected, `2` unverified dropped by `verify_signals()`).
- Top ranked accounts include **Rocket Lab** (`Hot`, `60.15`), **Anduril** (`Hot`, `58.98`), **Zipline** (`Hot`, `48.80`), **Ursa Major** (`Hot`, `43.42`), **Vast** (`Hot`, `42.90`), **Lucid Motors** (`Hot`, `42.80`), **Relativity Space** (`Hot`, `39.85`), **Divergent** (`Hot`, `39.14`), **Formlabs** (`Hot`, `31.71`), **Xometry** (`Hot`, `25.43`), alongside SEC EDGAR filers such as **Fortinet**, **Pixelworks**, **Transact Technologies**, **Kimball Electronics**, and **Netgear**.

---

## 8. Limitations & Terms of Use / `robots.txt` Compliance

### Compliance & Rate Controls
- **Greenhouse & Lever**: Uses only documented public job-board JSON endpoints (`boards-api.greenhouse.io/v1/boards/...` and `api.lever.co/v0/postings/...`) rather than scraping HTML pages.
- **Adzuna**: Uses the official REST API with registered `ADZUNA_APP_ID`/`ADZUNA_APP_KEY` and enforces a strict cap of **4 uncached live queries per run** plus SHA-256 disk caching.
- **SEC EDGAR**: Uses the official `efts.sec.gov/LATEST/search-index` API and `sec.gov/Archives` with a compliant descriptive `User-Agent` header (`SEC_USER_AGENT` from `.env`) and disk caching.

### Known Limitations
- **Company size & NAICS coverage**: Public ATS boards and Adzuna do not always expose headcount or NAICS codes; `CompanyResolver` falls back to keyword/SIC heuristics and flags employee count as unverified when unavailable.
- **ATS board coverage**: 19 of the 45 seed slugs returned HTTP `404` (e.g., companies that migrated to Workday/Ashby or use private boards), while 26 live boards yielded 7,595 active postings.
- **LLM rate limits & indirect over-inference**: Bursting 100+ Gemini calls can trigger transient `429` errors (10 errors observed even with backoff during the 140-doc burst), and lightweight flash models occasionally over-infer adjacent operational signals from generic spreadsheet/ERP mentions.

---

## 9. Evaluation Report Summary (`eval/EVALUATION_REPORT.md`)

Evaluated via `eval/run_eval.py` on `eval/labeled_dataset.json` (**45 hand-labeled documents**: 33 positives spanning Direct and Indirect signals + 12 true negatives):

- **ICP & Staffing Filter Accuracy**: `45/45` (`100.0%`)
- **Negative Document False-Positive Rate**: `0/12` (`0.0%`)
- **Verifier Guardrail**: `55/55` raw matches verified (`0` dropped)

| Detection Track | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| **Direct (Regex/Keyword)** | 17 | 4 | 4 | 0.8095 | 0.8095 | 0.8095 |
| **Indirect (Gemini Structured)** | 10 | 17 | 7 | 0.3704 | 0.5882 | 0.4545 |
| **Overall Pipeline (Direct + Indirect + Verifier + ICP)** | 34 | 14 | 4 | 0.7083 | 0.8947 | 0.7907 |

### Top 3 Observed Failure Cases
1. **False Positive (`pos_01` — Apex Precision Manufacturing)**: Gemini inferred `emergency_purchases_expediting` from `"material shortages disrupted production across three CNC machining cells and caused assembly line delays"`, even though no expediting/air-freight/spot-buy was stated.
2. **False Positive (`pos_01` — Apex Precision Manufacturing)**: Gemini inferred `knowledge_concentrated_in_few_employees` from `"own daily clear-to-build reports in Excel and lead morning shortage calls"`, conflating manual spreadsheets with key-person tribal knowledge.
3. **False Positive (`pos_03` — Beacon Robotics)**: Gemini inferred `erp_modernization` from `"Maintain static safety stock spreadsheets and update MRP parameters in NetSuite"`, conflating routine ERP parameter maintenance with an active ERP migration/rollout.
