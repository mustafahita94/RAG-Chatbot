# Phase 7 operator shortcut: verify embeddings → golden ask suite → optional serve.
# Run from project root:
#   .\scripts\check.ps1
#   .\scripts\check.ps1 -Serve

param(
    [switch]$Serve,
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Error "Missing $Python — create the venv and pip install -r requirements.txt first."
}

Write-Host "== verify_embeddings ==" -ForegroundColor Cyan
& $Python "eval\verify_embeddings.py"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "`n== run_eval ==" -ForegroundColor Cyan
& $Python "eval\run_eval.py"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "`n== run_edgecases ==" -ForegroundColor Cyan
& $Python "eval\run_edgecases.py" --skip-embeddings --skip-golden
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "`nPhase 7 + edgecase checks passed." -ForegroundColor Green

if ($Serve) {
    Write-Host "Starting UI on http://127.0.0.1:$Port/" -ForegroundColor Cyan
    & $Python -m uvicorn app.main:app --host 127.0.0.1 --port $Port
}
