# AI-Powered Job Hunter

Automated, locally running job discovery, NVIDIA AI matching, WhatsApp notifications, application preparation, and local dashboard — running on Windows with **JSON / JSONL local storage** and **zero database**.

## Features Implemented

- **Collectors (`collectors/`)**
  - **Company ATS APIs**: Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, Workable, Workday
  - **Portals**: `python-jobspy` (Indeed/Google) & IMAP Official Email Alerts (LinkedIn, Naukri, Wellfound, Foundit, Cutshort)
  - **Aggregated APIs**: RemoteOK, Jobicy, Remotive, Adzuna, Jooble
  - **Custom Career Sites**: BeautifulSoup HTML / JSON-LD scraper & Playwright headless browser scraper
- **Company Discovery Engine (`discovery/`)**
  - Finds career pages, detects ATS platforms & tokens (with optional NVIDIA AI assistance), and validates endpoints directly in Python before saving to `config/companies.json`.
- **Processing & Lifecycle (`processing/`, `storage/`)**
  - Unified Pydantic schema normalization (`JobNormalizer`), multi-signal deduplication (`Deduplicator`), Python rule-based filtering (`RuleFilter`), closed-job verification (`ClosedJobChecker`), rotating backups (`BackupManager`), and atomic JSON / append-only JSONL persistence.
- **NVIDIA AI Intelligence (`ai/`)**
  - PyMuPDF PDF extraction with PII scrubbing (`redact_pii`) cached to `resumes/candidate_profile.json`
  - Weighted scoring (`40` Skills / `25` Experience / `20` Role / `10` Location / `5` Education) & Pydantic-validated eligibility checks (`AIEvaluationResult`)
- **WhatsApp Notifications (`notifications/`)**
  - Instant WhatsApp alerts (`>= 80%`) and daily summaries (`65–79%`) via **Meta WhatsApp Cloud API** or **Twilio WhatsApp API**, plus webhook command replies (`/jobs`, `/today`, `/applied`, `/status`, `/pause`, `/resume`, `SAVE <id>`, `APPLIED <id>`, `IGNORE <id>`).
- **Application Assistant (`applications/`)**
  - Resume selection, grounded cover letter & application answer generation, application history tracking, and Playwright permitted form autofill (always pauses before legal declarations, CAPTCHAs, and submit).
- **Continuous Scheduler & Local Dashboard (`core/`, `api/`, `frontend/`)**
  - APScheduler tiered intervals + FastAPI backend + React & Tailwind CSS dashboard served at `http://127.0.0.1:8000`.

## Quick Commands

```powershell
# 1. Create .env from template and add your API keys / phone number
Copy-Item .env.example .env

# 2. Place your resume at resumes\resume.pdf and extract structured profile
.\.venv\Scripts\python.exe main.py --parse-resume

# 3. Start full system (Continuous Scheduler + Local Dashboard at http://127.0.0.1:8000)
.\.venv\Scripts\python.exe main.py

# Other modes
.\.venv\Scripts\python.exe main.py --once
.\.venv\Scripts\python.exe main.py --no-dashboard
.\.venv\Scripts\python.exe main.py --discover
.\.venv\Scripts\python.exe -m pytest -v
```
