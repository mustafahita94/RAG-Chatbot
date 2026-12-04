# Daily offline ingest (Windows local / Task Scheduler).
# Pipeline: fetch → parse → chunk → index
# Mirrors scripts/scheduled_ingest.sh used by GitHub Actions.
#
# Usage (from project root):
#   .\scripts\scheduled_ingest.ps1
#   .\scripts\scheduled_ingest.ps1 -SkipFetch -ForceIndex
#   .\scripts\scheduled_ingest.ps1 -Verify

param(
    [switch]$SkipFetch,
    [switch]$ForceIndex,
    [switch]$Verify
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

$env:PYTHONPATH = $Root

Write-Host "== scheduled ingest: $([DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')) ==" -ForegroundColor Cyan
Write-Host "Python: $(& $Python --version 2>&1)"
Write-Host "ROOT=$Root SkipFetch=$SkipFetch ForceIndex=$ForceIndex Verify=$Verify"

$ingestArgs = @("-m", "app.ingest", "all")
if ($SkipFetch) { $ingestArgs += "--skip-fetch" }
if ($ForceIndex) { $ingestArgs += "--force-index" }

Write-Host "== app.ingest all ==" -ForegroundColor Cyan
& $Python @ingestArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($Verify) {
    Write-Host "`n== verify_embeddings ==" -ForegroundColor Cyan
    & $Python "eval\verify_embeddings.py"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "Scheduled ingest finished OK." -ForegroundColor Green
