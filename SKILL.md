---
name: job-hunter
description: Automated multi-source job scraper, CV scorer, deduplicator, and outreach tracker for Excel and Google Sheets. Personalizes search rules from the user's resume, scrapes free public ATS APIs and job boards with zero paid API keys, and helps draft tailored hiring-manager outreach from cached job descriptions.
---

# Job Hunter

Use this skill when the user wants to set up, personalize, run, or draft outreach for an automated job-search pipeline using local Excel (`data/jobs_latest.xlsx`) and optional Google Sheets.

## Prerequisites & Setup

1. Check the user's operating system and set up the virtual environment (do not register a scheduled task unless the user explicitly asks):
   - **Windows (PowerShell):** `powershell -ExecutionPolicy Bypass -File .\setup.ps1`
   - **macOS / Linux:** `bash setup.sh`
2. Activate or invoke the virtual environment Python directly:
   - Windows: `.venv\Scripts\python.exe`
   - macOS / Linux: `.venv/bin/python`

## Step 1: Personalize `config.yaml`

Ask the user for (or extract from their resume if provided):
- Target role titles (`profile.titles_primary`, `profile.titles_ai`, `profile.titles_exclude`)
- Core and high-value skills (`profile.skills_core`, `profile.skills_high_value`, `profile.skills_ai`)
- Experience range (`profile.years_experience`, `profile.seniority_min_years`, `profile.seniority_max_years`)
- Target keywords and locations (`search.keywords`, `search.locations`)
- Work-mode & region rules (`search.work_mode`):
  - Leave `home_countries: []` for worldwide remote, or set e.g. `home_countries: ["united states"]`, `hybrid_cities: ["austin"]`.
- Target companies (`sources.greenhouse.companies`, `sources.lever.companies`, `sources.ashby.companies`, `sources.workday.companies`, etc.).
- Optional India portals: set `sources.naukri.enabled: true` / `sources.instahyre.enabled: true` only if searching in India.
- Optional Google Sheets: follow `SETUP_GOOGLE.md`, then set `google_sheets.enabled: true` and `google_sheets.spreadsheet_id`.
- Browser preference (`apply.browser`): defaults to `"auto"` (uses the user's own OS default browser).

## Step 2: Validate and Run

1. Verify configured sources and company tokens:
   ```bash
   python -m jobscraper validate
   ```
2. Run a local dry run (writes `data/jobs_latest.xlsx` and `data/job_descriptions.json` without touching Google Sheets):
   ```bash
   python -m jobscraper run --dry-run
   ```
3. Run full sync (writes Excel + Google Sheets if enabled):
   ```bash
   python -m jobscraper run
   ```

## Step 3: Draft Tailored Hiring-Manager Outreach (Zero API Keys Required)

Because `pipeline.py` caches surviving full job descriptions in `data/job_descriptions.json` and generates 1-click LinkedIn People Search URLs (`Find Manager`) plus public contact extraction (`Hiring Contact`):
1. Read `data/job_descriptions.json` and the user's resume/background.
2. Draft concise, specific 3–4 sentence outreach messages tailored to each job description.
3. Persist drafts directly into both `data/jobs_latest.xlsx` and Google Sheets using `jobscraper.output.outreach.write_outreach_updates(cfg, updates)`.

## Step 4: Interactive Application Launcher

Run:
```bash
python -m jobscraper apply --limit 20
```
Each un-applied high-scoring job opens directly in the user's everyday OS browser (`Enter` = Applied, `s` = Skip, `q` = Save & Quit), immediately updating both Excel and Google Sheets.
