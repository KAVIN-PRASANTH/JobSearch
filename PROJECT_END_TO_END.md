# Job Hunter — End-to-End Architecture, Workflow & Tech Stack

**Job Hunter** is a locally hosted, automated job-discovery, deterministic filtering, NVIDIA AI evaluation, notification, and application-assistance platform built for Windows (`Asia/Kolkata` timezone) with **atomic JSON / append-only JSONL storage** and **zero external database**.

It continuously polls **374 enabled company ATS boards**, **4 major job portals** (via `python-jobspy`), **12+ free remote/tech aggregators**, **Telegram hiring channels**, and **custom career pages**, filters roles around the candidate's experience cap (`<= 2.5 years`) and target locations (**Bengaluru/Karnataka**, **Chennai/Coimbatore/Tamil Nadu**, **Remote India**, plus a dedicated **Abroad & Global Remote** tab), scores fit via NVIDIA NIM LLMs, streams matches in real time to a **React + Tailwind** dashboard, and supports **WhatsApp alerts** and **Playwright application prep**.

---

## 1. End-to-End Pipeline Architecture

```mermaid
flowchart TD
    subgraph Sources["1. Data Collection Layer (collectors and discovery)"]
        ATS["ATS Boards (374 enabled) - Ashby, Greenhouse, Lever, SmartRecruiters, Darwinbox, Rippling, Workday, Workable, Zoho"]
        PORTALS["Portals (collectors/portals) - JobSpy (Indeed, Glassdoor, LinkedIn, Naukri), Telegram, Optional IMAP"]
        AGG["Free Aggregators & Feeds - Himalayas, Jobicy, RemoteOK, Remotive, WWR, WorkingNomads, HasJob, HN, Python.org, Unstop, Challenges, Adzuna, Jooble"]
        CUSTOM["Custom Career Pages - BeautifulSoup JSON-LD / Playwright Chromium"]
        DISC["Company Discovery (discovery) - yc-oss hiring.json + Curated Seeds to ATS Validation"]
    end

    subgraph Process["2. Normalization, Dedup & Filtering (processing)"]
        NORM["JobNormalizer - HTML Clean, Experience Bounds, Skills, TZ Dates"]
        DEDUP["Deduplicator - Source ID, Canonical URL, Req ID, Content Hash, Official ATS Upgrades"]
        FILTER["RuleFilter (Experience-First <= 2.5 yrs) - India Tab vs Abroad & Global Remote Tab Routing"]
    end

    subgraph AI["3. NVIDIA AI Intelligence (ai)"]
        PRECHECK["EligibilityChecker.precheck - Deterministic Experience & Empty-JD Guard"]
        NIM["NvidiaAIClient (NIM OpenAI SDK) - nemotron-3.5-super-vl-120b (no thinking) -> nemotron-3-ultra -> nemotron-3-nano -> laguna -> minimax"]
        MATCH["JobMatcher & Reconciler - Weighted Score -> APPLY / REVIEW / SKIP"]
        REQ["AIRequirementsTracker - Tracks Market Skills & Resume Skill Gaps"]
    end

    subgraph Delivery["4. Persistence, Alerts & Dashboard (storage, notifications, api, frontend)"]
        STORE["FileManager & JobRepository - Atomic JSON, Append-Only JSONL, Rotating ZIP Backups"]
        UI["FastAPI + Uvicorn + SSE Stream + React Dashboard - Tab 1: Job Listings | Tab 2: Discovery & Source Health"]
        WA["NotificationManager + WhatsAppClient - Meta Cloud API / Twilio Alerts + Bot Commands"]
        APP["Application Assistant - ResumeSelector, CoverLetter, Answers, Playwright Autofill"]
    end

    ATS --> NORM
    PORTALS --> NORM
    AGG --> NORM
    CUSTOM --> NORM
    DISC --> ATS
    NORM --> DEDUP --> FILTER
    FILTER --> PRECHECK --> NIM --> MATCH
    MATCH --> STORE
    MATCH --> REQ
    MATCH --> WA
    STORE --> UI
    UI --> APP
```

---

## 2. Tech Stack & Libraries Used

### Backend & Core Python (`requirements.txt` — Python `3.12`)

| Category | Library / Tool | Version Spec | How It Is Used in This Project |
|---|---|---|---|
| **Web API & Server** | `fastapi` | `>=0.115.0,<1.0.0` | REST endpoints (`api/routes/*.py`), CORS middleware, lifespan scheduler hooks, and static hosting for `frontend/dist`. |
| **ASGI Runtime** | `uvicorn[standard]` | `>=0.30.0,<1.0.0` | Serves FastAPI and Server-Sent Events (SSE) locally on `127.0.0.1:8000` (`main.py`). |
| **Async HTTP Client** | `httpx` | `>=0.27.0,<1.0.0` | Async concurrent requests (`AsyncClient`) across all ATS APIs, aggregators, company discovery, closed-URL checks, and WhatsApp REST calls, supporting `ETag` / `If-Modified-Since`. |
| **Retry & Backoff** | `tenacity` | `>=8.3.0,<10.0.0` | `AsyncRetrying` exponential backoff in `core/retry_handler.py` (HTTP `429`/`5xx`/timeouts) and `ai/nvidia_client.py` (transient NIM failures before model failover). |
| **Validation & Config** | `pydantic`, `pydantic-settings`, `python-dotenv` | `pydantic>=2.7`, `pydantic-settings>=2.3`, `python-dotenv>=1.0.1` | Strict schemas across `models/*.py` (`JobRecord`, `CandidateProfile`, `SearchPreferences`, `AIEvaluationResult`), `.env` binding (`config/settings.py`), and JSON validation of LLM outputs. |
| **Portal Scraping** | `python-jobspy` (with `curl_cffi`, `pandas`) | `>=1.1.75` | Scrapes Indeed (`apis.indeed.com/graphql`), Glassdoor (`www.glassdoor.co.in/graph` via `curl_cffi` TLS sessions), LinkedIn guest endpoints, and Naukri (`collectors/portals/jobspy.py`). |
| **HTML & Feed Parsing** | `beautifulsoup4` | `>=4.12.3,<5.0.0` | Parses HTML job descriptions, `application/ld+json` `JobPosting` blocks (`html_scraper.py`), Telegram public web channels, RSS/HTML feeds, and LinkedIn guest job descriptions. |
| **Browser Automation** | `playwright` | `>=1.48.0,<2.0.0` | Headless Chromium rendering for JS-heavy career pages (`collectors/custom/browser_scraper.py`) and human-reviewed ATS form prefill (`applications/form_filler.py`, pausing before CAPTCHAs & submit). |
| **AI / LLM Client** | `openai` | `>=1.40.0,<3.0.0` | `AsyncOpenAI` pointing to NVIDIA NIM (`https://integrate.api.nvidia.com/v1`) for job compatibility evaluation, resume parsing, ATS detection, cover letters, and application answers (`ai/nvidia_client.py`). |
| **PDF Extraction** | `pymupdf` (`fitz`) | `>=1.24.0,<2.0.0` | Extracts plain text from resume PDFs (`ai/resume_parser.py`) prior to PII redaction (`redact_pii`) and structured profile creation. |
| **Scheduling** | `apscheduler` | `>=3.10.4,<4.0.0` | `AsyncIOScheduler` running tiered collection intervals, adaptive backoff (`120s–2700s`), daily `20:00 IST` WhatsApp cron summaries, discovery, closed checks, and ZIP backups (`core/scheduler.py`). |
| **Date & Timezone** | `python-dateutil`, stdlib `zoneinfo` | Standard + `dateutil` | Parses heterogeneous ATS/RSS date formats (`JobNormalizer.parse_datetime`) normalized to `Asia/Kolkata` (`engine.tz`). |
| **CLI & Logging** | `rich`, stdlib `RotatingFileHandler` | `rich>=13.7.1,<15.0.0` | Terminal panels, cycle summary tables, live colored logs (`RichHandler`), and `5 MB × 3` rotating logs in `logs/job_hunter.log`. |
| **Testing** | `pytest`, `pytest-asyncio` | `pytest>=8.2`, `pytest-asyncio>=0.23.7` | `64` automated async/unit/integration tests across 11 suites (`tests/test_*.py`). |

### Frontend Dashboard (`frontend/package.json`)

| Category | Package | Version | Purpose |
|---|---|---|---|
| **UI Framework** | `react`, `react-dom` | `^18.3.1` | Single-page dashboard (`frontend/src/App.jsx`) with instant SSE updates, Web Audio API chime notifications, slide-over job detail drawer, and two-tab navigation. |
| **Bundler** | `vite`, `@vitejs/plugin-react` | `^5.4.10`, `^4.3.4` | Fast development server and production build output (`frontend/dist/`) served by FastAPI `StaticFiles`. |
| **Styling** | `tailwindcss`, `postcss`, `autoprefixer` | `^3.4.14`, `^10.4.20`, `^8.4.47` | Dark slate/cyan theme, responsive tables, priority badges, and status pills. |

### OS & Notifications Integrations
- **Windows Task Scheduler:** `scripts/install_startup_task.ps1` (`Register-ScheduledTask` running `.venv\Scripts\python.exe main.py` at logon with battery/restart resilience).
- **WhatsApp Business / Sandbox:** Official **Meta WhatsApp Cloud API** (`v21.0`) and **Twilio WhatsApp API** via `httpx` + inbound FastAPI webhook (`api/routes/whatsapp_webhook.py`).
- **Email Job Alerts (Optional):** Python stdlib `imaplib` (`collectors/portals/email_alerts.py`) parsing official alert links from LinkedIn, Naukri, Wellfound, Foundit, and Cutshort.

---

## 3. Step-by-Step End-to-End Flow

### Phase 1: Configuration & Candidate Profile (`config/`, `resumes/`, `ai/resume_parser.py`)
1. **Settings (`config/settings.py` + `.env`):** Loads `NVIDIA_API_KEY`, `NVIDIA_MODEL`, `NVIDIA_FALLBACK_MODEL`, WhatsApp/IMAP/Adzuna/Jooble credentials, dashboard bind host/port (`127.0.0.1:8000`), and data paths.
2. **Resume Parsing (`--parse-resume` / `ensure_candidate_profile`):**
   - `PyMuPDF` extracts raw text from the resume PDF (`resumes/`).
   - `redact_pii()` strips emails and phone numbers (`[REDACTED_EMAIL]`, `[REDACTED_PHONE]`) **before** any external LLM call.
   - NVIDIA AI parses skills, domains, experience highlights, projects, education, and target roles into `resumes/candidate_profile.json`.
   - Later synchronized with [`config/preferences.json`](config/preferences.json) so `target_roles` (including AI/GenAI/LLM, Python/Backend, Data Scientist, SWE roles) and `preferred_locations` (`Bengaluru (KA, India)`, `Bangalore`, `Karnataka`, `Chennai`, `Coimbatore`, `Tamil Nadu (TN, India)`, `Remote India`) align cleanly.

### Phase 2: Company Discovery Engine (`discovery/`)
- `CompanyFinder` (`discovery/company_finder.py`) pulls public hiring company seeds (`yc-oss.github.io/api/companies/hiring.json` + `CURATED_COMPANY_SEEDS` in `directory_sources.py`).
- `CareerPageFinder` and `ATSDetector` inspect links/HTML (with optional NVIDIA AI HTML classification fallback) across ATS platforms (`greenhouse`, `lever`, `ashby`, `smartrecruiters`, `workable`, `recruitee`, `rippling`, plus career URLs).
- `EndpointValidator` probes live API responses **before** persisting validated entries into `config/companies.json`.
- **Current monitored footprint:** **374 enabled company entries** (`ashby: 170`, `greenhouse: 114`, `lever: 37`, `smartrecruiters: 23`, `darwinbox: 13`, `rippling: 12`, `workday: 3`, `workable: 1`, `zohorecruit: 1`), plus disabled/bad boards gated cleanly (e.g., `apolloio` disabled; `clevertap` migrated to Darwinbox).

### Phase 3: Multi-Source Collection & Rate-Limit Protection (`collectors/`, `core/`)
Each scheduled or manual cycle runs independent async collection tasks through `DomainRateLimiter` (`core/rate_limiter.py`) and `post_json_with_retry` / `fetch_json_conditional` (`core/retry_handler.py`), streaming completed source batches immediately (`asyncio.as_completed`) into processing:

1. **ATS Collectors (`collectors/ats/`):**
   - Dedicated REST/GraphQL/HTML adapters across `14` ATS types (`greenhouse`, `lever`, `ashby`, `smartrecruiters`, `rippling`, `recruitee`, `workable`, `workday`, `zohorecruit`, `pyjamahr`, `darwinbox`, `dover`, `teamtailor`, `custom`).
   - **ETag / `If-Modified-Since` Caching:** Stored per company in `data/source_state.json` for Greenhouse, Lever, Ashby, and Dover to skip unchanged payloads (`304 Not Modified`).
   - **Selective Detail Fetching (`_helpers.py`):** Multi-request ATS boards skip detail HTTP calls on already-seen `external_id`s or senior/leadership titles (`Senior`, `Staff`, `Principal`, `Lead`, `Manager`, `SDE II/III`).
   - **Undated ATS Baseline Tracking (`date_confidence == "baseline_new_id"`):** Boards lacking publication timestamps (e.g. Darwinbox, Rippling) baseline existing IDs on first sweep so newly added requisitions surface in `data/undated_new_jobs.jsonl` ("Undated ATS new").
2. **JobSpy Portal Collector (`collectors/portals/jobspy.py` + `config/sources.json`):**
   - Rotates `(query, location, is_remote)` slices per cycle (`12` Indeed, `8` Naukri, `4` Glassdoor, `3` LinkedIn pairs) across `8` Boolean groups / `31` keyword queries, `4` India regions, `Remote India`, and `7` Global Remote countries (`24h` window, `36h` on recovery).
   - **Indeed:** Single `POST https://apis.indeed.com/graphql` (`GetJobData`) returns job cards + full `description.html` inline.
   - **Glassdoor:** Uses `curl_cffi` TLS sessions for location lookup -> `JobSearchResultsQuery` -> batched `JobDetails` GraphQL (`25` descriptions per call).
   - **LinkedIn:** Skips bulk inline card descriptions and selectively enriches up to `20` unseen non-senior roles per cycle via guest job-posting endpoints (dropping un-enriched shells so `seen_jobs.json` never caches empty descriptions).
   - **Circuit Breakers & Cooldowns:** Stops a site early on `2` block/rate-limit errors (`429`, `406`, `403`, `recaptcha`) and enforces automatic per-source cooldowns (`3600s` JobSpy portals, `2700s` ATS `403`/`404`/`429` targets) via `JobHunterEngine._in_rate_limit_cooldown`.
3. **Free Aggregators, Challenges & Telegram (`collectors/aggregators/`, `collectors/portals/`):**
   - Concurrently polls `RemoteOK`, `Jobicy`, `Remotive`, `Himalayas`, `WeWorkRemotely`, `WorkingNomads`, `HasJob`, `HN Hiring`, `Python.org`, `Unstop`, `HackerEarth`, `HackerRank`, public `Telegram` job channels (`jobs_and_internships_updates`, `fresheroffcampus`), plus optional `Adzuna` and `Jooble`.

### Phase 4: Normalization, Deduplication & Experience-First Filtering (`processing/`)
1. **`JobNormalizer` (`processing/normalizer.py`):**
   - Strips HTML via `BeautifulSoup`, normalizes `work_mode` (`Remote`/`Hybrid`/`Onsite`) and `employment_type`, extracts technical skills against regex catalogs, and parses `posted_at` / `first_seen_at`.
   - Extracts mandatory (`exp_min`, `exp_max`) vs preferred experience bounds from titles, URL slugs (e.g. Naukri URLs), and descriptions while guarding against false positives (company heritage like *"20+ years of innovation"*, academic schooling years, or senior compensation track tables).
2. **`Deduplicator` (`processing/deduplicator.py`):**
   - Indexes seen jobs by `(source, external_id)`, canonicalized URL (stripping `utm_*`, `gh_src`, `ref`, `trk`, etc.), ATS requisition ID, `(normalized_company, normalized_title, location_token)`, and description content hash.
   - Automatically **upgrades** aggregator/portal URLs when the same job appears on an official ATS board (`official_upgrades`).
3. **`RuleFilter` (`processing/rule_filter.py` & `freshness_checker.py`):**
   - Evaluates two dedicated passes:
     - **India Filter (`region="india"`):** Checks (1) employment type, (2) excluded senior keywords & level suffixes (`SDE II/III`, `L5–L8`, `P3–P6`), (3) missing portal JD guard, (4) **experience-first check (`min <= 2.5 yrs`, rejecting > `2.5` yrs before skill checks)**, (5) target role & resume primary-stack alignment (`_UNSUPPORTED_TITLE_STACKS` blocks explicit Java/Go/Ruby/C#/.NET/PHP/iOS/Android/Frontend-only titles unless candidate core stack appears), (6) Bengaluru/Karnataka/Chennai/Coimbatore/Tamil Nadu/Remote India location check, and (7) strict freshness (`24h` portals, `72h` career pages).
     - **Abroad Filter (`region="abroad"`):** Captures non-India `Remote` roles (`Global Remote` first, then country-specific Remote) passing `<= 2.5 yrs` experience & skill alignment into `data/abroad_jobs.jsonl`.

### Phase 5: Resilient NVIDIA AI Evaluation & Skill-Gap Tracking (`ai/`)
1. **`NvidiaAIClient` (`ai/nvidia_client.py`):**
   - Calls NVIDIA NIM Chat Completions with `temperature=0.1`, `timeout=25.0s`, `stop_after_attempt(2)`, and `AsyncSemaphore` concurrency limits.
   - Disables multi-second chain-of-thought reasoning blocks (`chat_template_kwargs={"enable_thinking": False}`) on Nemotron models when `reasoning_effort` is unset so structured JSON emits in `~3.5–9.4s`.
   - Validates every payload strictly against Pydantic models (`AIEvaluationResult`), treats empty/null completion payloads cleanly (`NvidiaResponseError`), immediately fails over without retries on `400`/`404`/`410` (`_ModelUnavailableError`), fails fast on `401`/`403` (`_AuthError`), cools down failing models (`60s` transient / `300s` degraded or malformed JSON), and walks the verified model chain:
     `nvidia/nemotron-3.5-super-vl-120b-a12b` -> `nvidia/nemotron-3-ultra-550b-a55b` -> `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` -> `poolside/laguna-xs-2.1` -> `minimaxai/minimax-m3.1-flash`.
   - Any evaluation failure when all models exhaust queues safely to `data/pending_ai.jsonl` for automatic retry next cycle (zero silent job loss).
2. **`JobMatcher`, `EligibilityChecker` & `job_evaluation.txt`:**
   - Pre-checks hard experience & empty portal JD rules (`EligibilityChecker.precheck`).
   - Sends unified `CandidateProfile` + `SearchPreferences` (explicit `accepted_work_modes: ["Onsite", "Hybrid", "Remote"]`, `location_policy` validating Bengaluru/`KA, India` + Tamil Nadu, `experience_rule` permitting `0-2` / `1-2` / `<= 2.5` min, and full un-truncated JD digest via `JobAnalyzer.build_job_digest`).
   - Recomputes normalized weighted scores (`50%` Technical Skills, `25%` Experience, `10%` Role Relevance, `10%` Location, `5%` Education from `config/preferences.json`), assigns priority (`excellent >=90`, `high >=80`, `medium >=65`, `low >=50`, `poor <50`), reconciles hard eligibility (`reconcile_with_ai`), and outputs `APPLY` / `REVIEW` / `SKIP`.
   - Streams `APPLY`/`REVIEW` matches live to the browser via Server-Sent Events (`/api/system/events`).
3. **`AIRequirementsTracker` (`processing/ai_requirements_tracker.py`):**
   - Aggregates technical skill frequencies and candidate missing-skill gaps specifically across Applied AI and Python Developer roles into `data/ai_engineer_requirements.json`.

### Phase 6: Storage, Lifecycle, Notifications & Application Assistant
- **Persistence (`storage/`):**
  - `FileManager` uses temp-file + `os.replace` atomic JSON writes and per-path `asyncio.Lock` for append-only JSONL (`jobs.jsonl`, `relevant_jobs.jsonl`, `undated_new_jobs.jsonl`, `abroad_jobs.jsonl`, `evaluations.jsonl`, `applications.jsonl`, `notifications.jsonl`, `failed_jobs.jsonl`, `pending_ai.jsonl`, `search_runs.jsonl`).
  - `JobRepository` maintains mtime/size-keyed in-memory caches and runs `compact_irrelevant_descriptions(keep_days=3)` to keep `jobs.jsonl` manageable without touching protected records.
  - `BackupManager` writes daily ZIP snapshots of `data/` + `config/` (`max_backups=7`) to `backups/`.
- **Closed Job Verification (`processing/closed_job_checker.py`):** Daily sweep marks active jobs removed from full ATS board sweeps or returning `404`/`410` as `"closed"`.
- **Notifications (`notifications/`):** Sends WhatsApp alerts for `eligible` jobs `>= 80%`, `20:00 IST` daily summaries for `>= 65%`, and processes two-way webhook bot commands (`/jobs`, `/today`, `/applied`, `/status`, `/pause`, `/resume`, `SAVE <id>`, `APPLIED <id>`, `IGNORE <id>`).
- **Application Assistant (`applications/`):**
  - `ResumeSelector` matches the most relevant resume file under `resumes/`.
  - `CoverLetterGenerator` & `AnswerGenerator` draft tailored materials grounded solely in `CandidateProfile`.
  - `ApplicationTracker` persists visited timestamps (`visited_at`), statuses (`new`, `saved`, `drafted`, `applied`, `ignored`, `interview`, `rejected`), and drafts.
  - `PermittedFormFiller` opens Greenhouse/Lever/Ashby/SmartRecruiters forms in Playwright, prefills contact info + uploads resume, and always halts for human review before legal checkboxes, CAPTCHAs, or submission.

---

## 4. Scheduler, API & Two-Tab Dashboard (`core/scheduler.py`, `api/`, `frontend/`)

### Automated Scheduler Tiers (`core/scheduler.py`)
- `ats_high_priority`: `180s` base interval (`ats` priority `high`)
- `fast_remote_feeds`: `180s` base interval (`RemoteOK`, `Jobicy`, `Remotive`, `Himalayas`, `WeWorkRemotely`, `WorkingNomads`, `HasJob`, `HN Hiring`, `Python.org`, `Unstop`, `HackerEarth`, `HackerRank`, `Telegram`)
- `ats_standard_priority`: `600s` base interval (`ats` priority `medium` / `standard`)
- `portals_aggregators`: `600s` base interval (`JobSpy`, `Adzuna`, `Jooble`)
- `ats_low_priority`: `3600s` base interval (`ats` priority `low`)
- **Adaptive Scaling:** Automatically widens zero-yield intervals (`×1.25` up to `2700s`) and resets back to base interval when new jobs appear, with `max_instances=1` + `_inflight_searches` overlap guards.
- **Maintenance Cron/Intervals:** `company_discovery` (`86400s`), `closed_job_check` (`86400s`), `local_backup` (`86400s`), `whatsapp_daily_summary` (cron at `20:00 IST`).

### FastAPI Endpoints (`api/routes/`)
| Route | Method(s) | Function |
|---|---|---|
| `/api/jobs` | `GET` | Region-filtered (`india` / `abroad` / `all`), search, portal, status, visited, date (`today_only`, `discovered_date`, `discovered_dates`), and priority/newest sorting |
| `/api/jobs/{job_id}` | `GET` | Full job record, AI evaluation breakdown, and application draft/visit status |
| `/api/jobs/{job_id}/visit` | `POST` | Records `visited_at` immediately when clicking `Apply` |
| `/api/jobs/{job_id}/status` | `POST` | Updates application status (`new`, `saved`, `drafted`, `applied`, `ignored`, etc.) |
| `/api/jobs/{job_id}/prepare` | `POST` | Selects resume and generates cover letter + screening answers via NVIDIA AI |
| `/api/system/overview` | `GET` | KPIs, weekly counts, `daily_summary`, integration flags, and search telemetry |
| `/api/system/events` | `GET` | Server-Sent Events (`text/event-stream`) pushing real-time `new_job` events |
| `/api/system/run-now`, `/pause`, `/resume`, `/discover`, `/parse-resume`, `/backup` | `POST` | Manual cycle triggers, scheduler control, discovery, resume parsing, and ZIP backups |
| `/api/system/metrics`, `/ai-requirements` | `GET` | Search performance metrics and AI Engineer skill-gap report |
| `/api/sources`, `/api/sources/companies` | `GET`, `POST` | Platform health aggregation & dynamic company board addition |
| `/api/applications`, `/api/applications/preferences` | `GET`, `PUT` | Application tracker list and live `SearchPreferences` updates |
| `/api/whatsapp/webhook` | `GET`, `POST` | Meta verification handshake and Meta/Twilio inbound command handler |

### React + Tailwind Dashboard (`frontend/src/App.jsx`)
- **Tab 1 — `Job Listings` (Default Active):** Clean job-listing workspace with `India Jobs` / `Abroad & Global Remote` switcher, instant priority/date/portal/visited/status filters, visited highlight tracking, Web Audio notification chimes + volume control on SSE updates, slide-over job/AI/cover-letter drawer, `Load Day Before` incremental pagination, and decoupled `/api/jobs` loading so listings do not wait on `/api/system/overview`.
- **Tab 2 — `Discovery & Source Health`:** Integrations readiness strip, 4 KPI cards, `Jobs Discovered This Week` chart, **`Source Health` table**, and **`Day-by-Day Discovery`** with a **`Table | Grid`** toggle (clicking any day filters and jumps back to `Job Listings`).

---

## 5. Project Evolution & Key Engineering Fixes (`git log` Summary)

1. **`3859222` — Initial Build:** Local JSON/JSONL pipeline, ATS/JobSpy/aggregator collectors, PyMuPDF resume parser with PII scrubbing, strict `<= 2.5y` filtering, India & Abroad tabs, WhatsApp integration, and React dashboard.
2. **`a2badc2` — Speed, ETag Caching & Live SSE:** Added TN + Bengaluru location targeting, global remote search, ETag caching on Greenhouse/Lever/Ashby/Dover, Dover/Teamtailor/WorkingNomads collectors, and sub-second SSE live streaming.
3. **`9534c68` — Skill-First Matching & FDE Queries:** Shifted matching from narrow titles to skill-first alignment (`extract_candidate_skill_tokens`), added Forward Deployed Engineer & stack Boolean queries, and focused `AIRequirementsTracker` on Applied AI & Python Developer roles.
4. **`8218e03` — Experience Parsing & Full-JD AI Evaluation:** Fixed Naukri/URL/markdown experience regex shadows (`company heritage` / `education` exclusions), enforced full job description evaluation without character truncation, and added deterministic `EligibilityChecker.reconcile_with_ai`.
5. **`8be5637` — Portal Rate-Limit Hardening & Telemetry:** Added per-site pacing (`inter_query_delay_seconds_per_site`), selective LinkedIn description enrichment (`_enrich_linkedin_descriptions`), non-consecutive block circuit-breakers, and query-yield prioritization.
6. **`50965e0` — Experience-First Filter Gate:** Enforced mandatory minimum experience checks (`<= 2.5 yrs`) **before** skill checks and tightened `SDE II/III` / empty-portal-description rejections.
7. **`01f8c1b` — Resilient AI Failover, Strict Evaluation Rules & Tabbed UI:**
   - Added port `8000` conflict pre-check (`_is_port_in_use`) in `main.py`, ATS `403`/`404` cooldowns, blank `ReadTimeout` error fallback in `workday.py`, and fixed broken `CleverTap` (Darwinbox URL) & `Apollo.io` (`404` disabled) targets.
   - Diagnosed NVIDIA NIM endpoint timeouts/degraded models (`400 DEGRADED` on `nemotron-3.5-bolt-e4b`, frequent timeouts on `minimax-m3.1-flash`, `None` choices bugs), implemented `_extra_body_for_model` (`enable_thinking=False`) for Nemotron models, and promoted `nvidia/nemotron-3.5-super-vl-120b-a12b` (`~3.5–4.5s`) with 4-model fallback.
   - Eliminated false AI rejections on on-site Bengaluru/`KA, India` roles, `"Data Scientist"` AI postings, and `0–2 yrs` ranges (`candidate_profile.json`, `job_matcher.py`, `job_evaluation.txt`).
   - Split analytics/charts/discovery grids into a dedicated **`Discovery & Source Health`** tab with structured tables while keeping **`Job Listings`** uncluttered in Tab 1.

---

## 6. CLI Commands, Directory Map & Test Suite

### CLI Modes (`main.py`)
```powershell
# Start full continuous APScheduler + FastAPI/React Dashboard at http://127.0.0.1:8000
.\.venv\Scripts\python.exe main.py

# Single collection + AI cycle (with optional filters)
.\.venv\Scripts\python.exe main.py --once
.\.venv\Scripts\python.exe main.py --once --dry-run
.\.venv\Scripts\python.exe main.py --ats-only --company greenhouse --limit 20
.\.venv\Scripts\python.exe main.py --jobspy-only

# Utilities
.\.venv\Scripts\python.exe main.py --no-dashboard     # Continuous background scheduler only
.\.venv\Scripts\python.exe main.py --parse-resume     # Extract resume PDF -> candidate_profile.json
.\.venv\Scripts\python.exe main.py --discover         # Discover & validate new company ATS boards
.\.venv\Scripts\python.exe -m pytest -v               # Run full test suite (64 tests across 11 files)
```

### Repository Structure
```text
e:\jobsearching\builder\
├── main.py                     # CLI entrypoint, port check, Rich summary, Uvicorn launch
├── requirements.txt            # Python 3.12 dependencies
├── ai/                         # NvidiaAIClient, JobMatcher, JobAnalyzer, EligibilityChecker, ResumeParser, prompts/
├── api/                        # FastAPI factory (app.py) & REST/SSE/WhatsApp routes (routes/)
├── applications/               # ResumeSelector, CoverLetterGenerator, AnswerGenerator, ApplicationTracker, PermittedFormFiller
├── collectors/
│   ├── ats/                    # 11 ATS collectors covering 13 platforms + shared detail helper (_helpers.py)
│   ├── portals/                # JobSpyCollector (Indeed/Glassdoor/LinkedIn/Naukri), TelegramChannels, EmailAlerts
│   ├── aggregators/            # RemoteOK, Jobicy, Remotive, Himalayas, WWR, WorkingNomads, HasJob, HN, Python.org, Unstop, Challenges, Adzuna, Jooble
│   └── custom/                 # BeautifulSoup HTML/JSON-LD & Playwright Chromium scrapers
├── config/                     # Settings, companies.json (374 enabled), preferences.json, sources.json
├── core/                       # JobHunterEngine, JobHunterScheduler, DomainRateLimiter, retry_handler, AsyncTaskQueue, AsyncWorkerPool, logging
├── discovery/                  # CompanyFinder, ATSDetector, CareerPageFinder, EndpointValidator, yc-oss/curated seeds
├── frontend/                   # Vite + React 18 + Tailwind CSS dashboard (src/App.jsx -> dist/)
├── models/                     # Pydantic schemas (JobRecord, CandidateProfile, SearchPreferences, AIEvaluationResult, CompanyConfig)
├── notifications/              # NotificationManager, WhatsAppClient (Meta/Twilio), message_builder
├── processing/                 # JobNormalizer, Deduplicator, RuleFilter, freshness_checker, ClosedJobChecker, AIRequirementsTracker
├── storage/                    # FileManager, JobRepository, StateManager, SearchMetricsManager, BackupManager
├── scripts/                    # Windows Task Scheduler registration (install_startup_task.ps1)
└── tests/                      # 64 tests across 11 test suites (pytest + pytest-asyncio)
```
