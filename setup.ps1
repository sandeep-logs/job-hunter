param(
    [string]$Time = "07:30",
    [switch]$Schedule
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

Write-Host ""
Write-Host "=== Job Scraper setup ===" -ForegroundColor Cyan
Write-Host "Project: $root"

# ---------------------------------------------------------------- Python
$usePyLauncher = $false
if (Get-Command py -ErrorAction SilentlyContinue) {
    try {
        & py -3 --version *> $null
        if ($LASTEXITCODE -eq 0) { $usePyLauncher = $true }
    } catch { }
}
$hasPython = Get-Command python -ErrorAction SilentlyContinue
if (-not $usePyLauncher -and -not $hasPython) {
    throw "Python 3.10+ was not found. Install it from https://www.python.org/downloads/ and tick 'Add python.exe to PATH' during install, then run this script again."
}

function Invoke-Py {
    if ($usePyLauncher) { & py -3 @args } else { & python @args }
}

$version = Invoke-Py -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
if ([version]$version -lt [version]"3.10") {
    throw "Python $version found, but 3.10 or newer is required."
}
Write-Host "Python $version detected." -ForegroundColor Green

# ---------------------------------------------------------------- venv
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating virtual environment..."
    Invoke-Py -m venv .venv
} else {
    Write-Host "Reusing existing virtual environment."
}

$venvPy = Join-Path $root ".venv\Scripts\python.exe"
Write-Host "Installing Python dependencies (this can take a few minutes)..."
& $venvPy -m pip install --upgrade pip | Out-Null
& $venvPy -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }

# ---------------------------------------------------------------- browsers
Write-Host ""
Write-Host "Installing Scrapling's browser engines (large download, one time)..."
$scraplingExe = Join-Path $root ".venv\Scripts\scrapling.exe"
if (Test-Path $scraplingExe) {
    & $scraplingExe install
} else {
    & $venvPy -c "from scrapling.cli import install; install([], standalone_mode=False)"
}
if ($LASTEXITCODE -ne 0) {
    Write-Host "Browser install returned a non-zero code. The HTTP sources will still work; browser sources may not." -ForegroundColor Yellow
}

# ---------------------------------------------------------------- playwright
Write-Host ""
Write-Host "Installing Playwright's Chromium for the apply assistant..."
& $venvPy -m playwright install chromium
if ($LASTEXITCODE -ne 0) {
    Write-Host "Playwright browser install failed. The scraper still runs; only 'apply' needs it." -ForegroundColor Yellow
}

# ---------------------------------------------------------------- folders
foreach ($dir in @("credentials", "data", "logs", "apply\resume", "apply\screenshots", "apply\session")) {
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
}

Write-Host ""
Write-Host "Dependencies installed." -ForegroundColor Green

# ---------------------------------------------------------------- google
$creds = Join-Path $root "credentials\service_account.json"
if (-not (Test-Path $creds)) {
    Write-Host ""
    Write-Host "Google Sheets is not wired up yet." -ForegroundColor Yellow
    Write-Host "  1. Follow SETUP_GOOGLE.md (takes about 10 minutes)."
    Write-Host "  2. Save the service-account key to: $creds"
    Write-Host "  3. Paste the Sheet ID into config.yaml under google_sheets.spreadsheet_id"
    Write-Host "Until then, runs still produce data\jobs_latest.xlsx."
}

# ---------------------------------------------------------------- profile
$profilePath = Join-Path $root "apply_profile.yaml"
$profileExample = Join-Path $root "apply_profile.example.yaml"
if (-not (Test-Path $profilePath) -and (Test-Path $profileExample)) {
    Copy-Item $profileExample $profilePath
    Write-Host "Created apply_profile.yaml from apply_profile.example.yaml — fill in your details before running apply." -ForegroundColor Yellow
}

# ---------------------------------------------------------------- task (opt-in)
if ($Schedule) {
    $taskName = "JobScraper Daily"
    $bat = Join-Path $root "run.bat"
    Write-Host ""
    Write-Host "Registering Windows Scheduled Task '$taskName' at $Time..."
    $result = schtasks /Create /TN $taskName /TR "`"$bat`"" /SC DAILY /ST $Time /F 2>&1
    if ($LASTEXITCODE -eq 0) {
        Write-Host "Daily task registered." -ForegroundColor Green
    } else {
        Write-Host "Could not register the task automatically." -ForegroundColor Yellow
        Write-Host $result
        Write-Host "Create it manually in Task Scheduler, pointing at: $bat"
    }
} else {
    Write-Host ""
    Write-Host "No scheduled task was created (opt-in)." -ForegroundColor Cyan
    Write-Host "  To run daily on a schedule later: .\setup.ps1 -Schedule -Time `"07:30`""
}

Write-Host ""
Write-Host "=== Next steps ===" -ForegroundColor Cyan
Write-Host "  1. Check sources:                    python -m jobscraper validate"
Write-Host "  2. Test without writing to Google:  run.bat --dry-run"
Write-Host "  3. Do a real run:                    run.bat"
Write-Host "  4. Prepare application forms:        .\apply.bat --limit 1"
Write-Host "  5. Check logs:                       logs\run.log and logs\scheduler.log"
Write-Host ""
