# Job Hunter

A **100% open-source (MIT) and completely free** automated job-search and ATS application pipeline in Python. It scrapes public job boards and ATS APIs, filters and scores each posting against your CV profile, deduplicates across sources, tracks your pipeline in local Excel + optional free Google Sheets, and launches applications directly in your everyday browser with instant status tracking—with zero paid APIs or subscriptions required.

> **Note:** The repository ships with an example configuration (`config.example.yaml` / `config.yaml`) tailored to Cloud/DevSecOps roles as a working reference. Edit `config.yaml` and `apply_profile.yaml` to adapt it to **any role, industry, or location**.

---

## What It Does

1. **Fetches** postings from public ATS JSON APIs (Greenhouse, Lever, Ashby, SmartRecruiters, Workday, Workable, Recruitee, JazzHR, iCIMS), LinkedIn's guest endpoint, Indeed, Instahyre, and remote boards (RemoteOK, Remotive, Jobicy, Himalayas, HiringCafe).
2. **Normalises** every posting into a single schema (`title`, `company`, `location`, `work_mode`, `seniority`, `years_required`, `description`).
3. **Filters hard** before scoring using your rules in `config.yaml`: excluded title keywords, target role terms, seniority bounds, posting age, excluded companies, and work-mode/location rules (remote, hybrid cities, on-site cities).
4. **Scores** surviving jobs `0–100` on skills, role fit, priority/domain keywords, seniority, location, and recency.
5. **Deduplicates** across sources (e.g., the same role on LinkedIn, Indeed, and Greenhouse collapses into one row) and across runs.
6. **Tracks & prepares outreach** in a cumulative Google Sheet (`All Jobs`, `New Today`, `Applied`, `Run Log`) and a local Excel backup (`data/jobs_latest.xlsx`), preserving your `Status`, `Notes`, `Hiring Contact` (public LinkedIn hiring team & JD emails), a 1-click `Find Manager` LinkedIn search link, and `Outreach Draft` (with full JDs cached locally in `data/job_descriptions.json` for AI-assisted drafting).
7. **Launches applications** by opening target jobs directly in your everyday browser profile (where your logins, cookies, and autofill already reside), letting you inspect and submit manually, then instantly updates your status and notes across both Google Sheets and Excel.

---

## Quick Start

### Option A: Set Up Using an AI Coding Agent (Claude Code / Codex / Antigravity)

The fastest way to personalize **Job Hunter** for your own resume, target roles, and city:

1. Clone the repo and drop your resume PDF into `apply/resume/`:
   ```powershell
   git clone https://github.com/sandeep-logs/job-hunter.git
   cd job-hunter
   ```
2. Open the `job-hunter` folder in **Claude Code**, **OpenAI Codex**, or **Google Antigravity** and paste this prompt:
   > Read `README.md`, `config.yaml`, `apply_profile.example.yaml`, and my resume in `apply/resume/`. Run `powershell -ExecutionPolicy Bypass -File .\setup.ps1` (without scheduling any background task), create `apply_profile.yaml` from `apply_profile.example.yaml` with my details, and update `config.yaml` (`profile.skills_*`, `profile.titles_*`, `search.keywords`, `search.locations`, and `search.work_mode`) to match my target roles and preferred locations. Then run `python -m jobscraper validate` and `python -m jobscraper run --dry-run`.

---

### Option B: Manual Setup (Windows)

1. **Clone and install dependencies** (does **not** create any scheduled task):
   ```powershell
   git clone https://github.com/sandeep-logs/job-hunter.git
   cd job-hunter
   powershell -ExecutionPolicy Bypass -File .\setup.ps1
   ```
   `setup.ps1` creates `.venv`, installs Python dependencies and browser support, creates `credentials/`, `data/`, and `logs/`, and copies `apply_profile.example.yaml` → `apply_profile.yaml` if it doesn't exist yet.

2. **Configure for your own job search**:
   - Edit `apply_profile.yaml` (git-ignored) with your name, contact info, experience, and resume path (place your resume PDF in `apply/resume/`, also git-ignored).
   - Edit `config.yaml` (or copy `config.example.yaml`) to set your own:
     - `profile.skills_core`, `profile.skills_high_value`, `profile.skills_ai` (optional priority keywords)
     - `profile.titles_primary`, `profile.titles_exclude`, `profile.seniority_min_years`, `profile.seniority_max_years`
     - `search.keywords`, `search.locations`, `search.work_mode` (`allow_remote`, `allow_hybrid`, `hybrid_cities`, `allow_onsite`, `onsite_cities`)
     - `scoring.weights` and `scoring.min_score`
   - *(Optional)* Follow [SETUP_GOOGLE.md](SETUP_GOOGLE.md) to connect a free Google Sheet; otherwise `--dry-run` writes `data/jobs_latest.xlsx` locally.

3. **Test and run**:
   ```powershell
   .\.venv\Scripts\Activate.ps1
   python -m jobscraper validate
   python -m jobscraper run --dry-run
   ```

4. **Optional Daily Scheduling (Opt-In)**:
   If you want Windows Task Scheduler to run the scraper automatically every day, pass `-Schedule`:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Schedule -Time "07:30"
   ```

---

## The Three Bots

Each bot is a double-clickable batch file sharing the same tracker:

| Bot | File | What it does |
| --- | --- | --- |
| **Job Hunt Bot** | `job-hunt-bot.bat` | Scrapes enabled sources, filters and scores against your config, and updates Google Sheets + Excel. |
| **Job Apply Bot** | `job-apply-bot.bat` | Opens highest-scoring `New` rows in your everyday browser, prompts for status/notes, and updates Excel + Google Sheets. |
| **Job Tracker Bot** | `job-tracker-bot.bat` | Reconciles `Status` across the Google Sheet tabs and refreshes `data/jobs_latest.xlsx`. |

---

## CLI Commands

| Command | Purpose |
| --- | --- |
| `python -m jobscraper run` | Full run; writes Google Sheets + Excel |
| `python -m jobscraper run --dry-run` | Fetch and score; writes Excel only |
| `python -m jobscraper run --source linkedin` | Run a single source |
| `python -m jobscraper run --limit 20` | Cap jobs per source (useful for testing) |
| `python -m jobscraper validate` | Verify configured sources and company tokens |
| `python -m jobscraper apply` | Open up to `apply.daily_cap` jobs in browser, review, and record status |
| `python -m jobscraper apply --limit 5` | Open up to 5 jobs |
| `python -m jobscraper apply --job <query>` | Target one job by company, title, URL, or ID |
| `python -m jobscraper sync` | Reconcile Google Sheet tabs and refresh Excel |
| `python -m unittest discover -s tests` | Run unit tests |

---

## How Matching Works

### Hard Filters (Before Scoring)
- **Excluded titles**: drops postings matching `profile.titles_exclude` (e.g., `intern`, `junior`, `director` — fully customizable).
- **Target role signal**: keeps postings matching `profile.titles_primary`, `profile.titles_ai`, or `profile.titles_related_terms`.
- **Work mode & location**: enforces `search.work_mode` (`allow_remote`, `allow_hybrid`, `hybrid_cities`, `allow_onsite`, `onsite_cities`, and `remote_include_terms` / `remote_exclude_terms`).
- **Seniority & recency**: drops roles outside `[seniority_min_years, seniority_max_years]` or older than `search.max_age_days`.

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
  config.yaml                   Active configuration (ships with DevSecOps example)
  config.example.yaml           Reference configuration template
  apply_profile.example.yaml    Copy to apply_profile.yaml (git-ignored)
  apply_learnings.example.yaml  Copy to apply_learnings.yaml (git-ignored)
  setup.ps1                     Venv setup + optional Windows Scheduled Task
  job-hunt-bot.bat              Scrape, score, and update tracker
  job-apply-bot.bat             Browser application launcher & status updater
  job-tracker-bot.bat           Reconcile Google Sheet + Excel backup
  SETUP_GOOGLE.md               Google Cloud service account & Sheet setup
  jobscraper/
    cli.py                      CLI entry point
    pipeline.py                 Fetch -> filter -> score -> merge -> write
    scoring.py                  Filtering and weighted scoring
    normalize.py                HTML cleanup, work mode, seniority, salary
    sources/                    Source adapters (ATS APIs, job boards, remote feeds)
    output/                     Dedupe merge, Excel, Google Sheets sync
    apply/                      Browser application launcher & session runner
  tests/                        Unit tests
  credentials/                  Service account JSON (git-ignored)
  data/                         Local Excel output (git-ignored)
  logs/                         Run logs (git-ignored)
```

---

## Notes

- Respect site rate limits; default delays sleep between requests.
- Do not commit `credentials/*.json`, `apply_profile.yaml`, `apply_learnings.yaml`, or files in `apply/resume/` — all are excluded in `.gitignore`.
- Licensed under the [MIT License](LICENSE).
