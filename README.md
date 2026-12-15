<img width="250" height="250" alt="job-hunter-logo" src="https://github.com/user-attachments/assets/ea299195-f209-4440-89f7-1a7f6bc1638e" />

# Job Hunter

A **100% open-source (MIT) and completely free** automated job-search, scoring, and outreach tracking pipeline in Python. It scrapes public job boards and ATS APIs, filters and scores each posting against your skills and target roles, deduplicates across sources, tracks your pipeline in local Excel + optional free Google Sheets, extracts public hiring contacts, and launches applications directly in your system's everyday browser—with zero paid APIs or subscriptions required.

> **Note:** Ships with a Cloud/DevSecOps + Remote example in `config.yaml` / `config.example.yaml`. Edit `config.yaml` to adapt it to **any role, industry, country, or city**.

---

## What It Does

1. **Fetches** postings from public ATS JSON APIs (Greenhouse, Lever, Ashby, SmartRecruiters, Workday, Workable, Recruitee, JazzHR, iCIMS), LinkedIn's guest endpoint, Indeed, remote boards (RemoteOK, Remotive, Jobicy, Himalayas, HiringCafe), and optional India boards (Naukri, Instahyre).
2. **Normalises** every posting into a single schema (`title`, `company`, `location`, `work_mode`, `seniority`, `years_required`, `description`).
3. **Filters hard** before scoring using your rules in `config.yaml`: excluded title keywords, target role terms, seniority bounds, posting age, excluded companies, and configurable country/city/remote rules (`search.work_mode`).
4. **Scores** surviving jobs `0–100` on skills, role fit, priority/domain keywords, seniority, location, and recency.
5. **Deduplicates** across sources (e.g., the same role on LinkedIn, Indeed, and Greenhouse collapses into one row) and across runs.
6. **Tracks & prepares outreach** in local Excel (`data/jobs_latest.xlsx`) and optional Google Sheets (`All Jobs`, `New Today`, `Applied`, `Run Log`), preserving `Status`, `Notes`, `Hiring Contact` (public LinkedIn hiring team & JD emails), a 1-click `Find Manager` LinkedIn search link, and `Outreach Draft` (with full JDs cached locally in `data/job_descriptions.json` for AI-assisted drafting).
7. **Launches applications** directly in your PC's own browser (`browser: "auto"` opens your native default browser profile with your existing logins/cookies), lets you review and submit manually, then updates your status and notes across both Excel and Google Sheets immediately.

---

## Quick Start

### Option A: Set Up Using an AI Coding Agent (Claude Code / Codex / Cursor / Antigravity)

The fastest way to personalize **Job Hunter** for your own resume, target roles, and location:

1. Clone or unzip `job-hunter` and drop your resume PDF locally (do not commit it):
   ```bash
   git clone https://github.com/sandeep-logs/job-hunter.git
   cd job-hunter
   ```
2. Open the `job-hunter` folder in your AI coding agent and paste this prompt:
   > Read `SKILL.md`, `README.md`, `config.yaml`, and my resume. Run the setup script (`setup.ps1` on Windows or `bash setup.sh` on macOS/Linux) without creating a scheduled task, and update `config.yaml` (`profile.skills_*`, `profile.titles_*`, `profile.seniority_*`, `search.keywords`, `search.locations`, and `search.work_mode`) to match my target roles and preferred country/cities. Then run `python -m jobscraper validate` and `python -m jobscraper run --dry-run`.

---

### Option B: Manual Setup

#### Windows (PowerShell)
```powershell
git clone https://github.com/sandeep-logs/job-hunter.git
cd job-hunter
powershell -ExecutionPolicy Bypass -File .\setup.ps1
.\.venv\Scripts\Activate.ps1
python -m jobscraper validate
python -m jobscraper run --dry-run
```
Optional daily scheduling on Windows (`-Schedule`):
```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Schedule -Time "07:30"
```

#### macOS / Linux
```bash
git clone https://github.com/sandeep-logs/job-hunter.git
cd job-hunter
bash setup.sh
source .venv/bin/activate
python -m jobscraper validate
python -m jobscraper run --dry-run
```

*(Optional)* Follow [SETUP_GOOGLE.md](SETUP_GOOGLE.md) to connect a free Google Sheet (`google_sheets.enabled: true` + `spreadsheet_id`); otherwise `data/jobs_latest.xlsx` works out of the box with zero cloud setup.

---

## Windows Shortcuts (Batch Bots)

| Bot | File | What it does |
| --- | --- | --- |
| **Job Hunt Bot** | `job-hunt-bot.bat` | Scrapes enabled sources, filters and scores against your config, and updates Excel + Google Sheets. |
| **Job Apply Bot** | `job-apply-bot.bat` | Opens highest-scoring `New` rows in your default browser, prompts for status/notes, and updates Excel + Google Sheets. |
| **Job Tracker Bot** | `job-tracker-bot.bat` | Reconciles `Status` across Google Sheet tabs and refreshes `data/jobs_latest.xlsx`. |

---

## CLI Commands (Cross-Platform)

| Command | Purpose |
| --- | --- |
| `python -m jobscraper run` | Full run; writes Excel + Google Sheets (if enabled) |
| `python -m jobscraper run --dry-run` | Fetch and score; writes local Excel + JD cache only |
| `python -m jobscraper run --source linkedin` | Run a single source |
| `python -m jobscraper run --limit 20` | Cap jobs per source (useful for testing) |
| `python -m jobscraper validate` | Verify configured sources and company tokens |
| `python -m jobscraper apply` | Open up to `apply.daily_cap` jobs in your browser and record status |
| `python -m jobscraper apply --limit 5` | Open up to 5 jobs |
| `python -m jobscraper apply --job <query>` | Target one job by company, title, URL, or ID |
| `python -m jobscraper sync` | Reconcile Google Sheet tabs and refresh Excel |
| `python -m unittest discover -s tests` | Run unit tests |

---

## How Matching & Region Filtering Work

### Location & Work Mode (`search.work_mode`)
- **Worldwide remote (default):** `home_countries: []` accepts matching remote roles anywhere not listed in `remote_exclude_terms` / `exclude_regions`.
- **Country / city locked:** Set `home_countries: ["united states"]` (or `["united kingdom"]`, `["india"]`, `["germany"]`, etc.) plus `hybrid_cities` / `onsite_cities` to reject postings outside your target country/cities.

### Hard Filters (Before Scoring)
- **Excluded titles:** drops postings matching `profile.titles_exclude` (e.g., `intern`, `junior`, `director`).
- **Target role signal:** keeps postings matching `profile.titles_primary`, `profile.titles_ai`, or `profile.titles_related_terms`.
- **Seniority & recency:** drops roles outside `[seniority_min_years, seniority_max_years]` or older than `search.max_age_days` (`search.ats_max_age_days` for direct ATS boards).

### Weighted Scoring
Default weights in `config.yaml` (must sum to `1.0`, all tunable):

| Component | Default Weight | What it measures |
| --- | --- | --- |
| `skills` | `0.36` | Core + high-value skills (high-value skills count 2×) |
| `role` | `0.20` | Match against `titles_primary` / `titles_ai` |
| `ai` | `0.22` | Optional priority/domain vocabulary (`skills_ai`) |
| `seniority` | `0.08` | Alignment with your experience range |
| `location` | `0.09` | Remote / target city match |
| `recency` | `0.05` | Posting freshness |

---

## Layout

```text
job-hunter/
  SKILL.md                      Agent Skill definition (for Claude Code / Codex / Cursor / Agensi)
  config.yaml                   Active configuration (ships with Remote Cloud/DevSecOps example)
  config.local.yaml             Optional personal overrides merged on top (git-ignored)
  config.example.yaml           Reference configuration template
  setup.ps1                     Windows venv setup + optional Scheduled Task
  setup.sh                      macOS / Linux venv setup
  job-hunt-bot.bat              Scrape, score, and update tracker (Windows)
  job-apply-bot.bat             Browser application launcher & status updater (Windows)
  job-tracker-bot.bat           Reconcile Google Sheet + Excel backup (Windows)
  SETUP_GOOGLE.md               Optional Google Cloud service account & Sheet setup
  jobscraper/
    cli.py                      CLI entry point
    browser.py                  Cross-platform OS browser detection & Playwright launcher
    pipeline.py                 Fetch -> filter -> score -> merge -> write
    scoring.py                  Filtering, location rules, and weighted scoring
    normalize.py                HTML cleanup, work mode, seniority, salary
    sources/                    Source adapters (ATS APIs, job boards, remote feeds)
    output/                     Dedupe merge, Excel, Google Sheets sync, outreach helpers
    apply/                      Browser application launcher & session runner
  tests/                        Unit tests
  credentials/                  Service account JSON (git-ignored)
  data/                         Local Excel & JD cache output (git-ignored)
  logs/                         Run logs (git-ignored)
```

---

## Notes

- Respect site rate limits; default delays sleep between requests.
- Do not commit `credentials/*.json`, `data/*.xlsx`, `data/*.json`, or `logs/*.log` — all are excluded in `.gitignore`.
- Licensed under the [MIT License](LICENSE).
