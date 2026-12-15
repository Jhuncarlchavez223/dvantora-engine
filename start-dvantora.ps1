# Starts Dvantora on this computer: database, worker and app.
# Right-click > Run with PowerShell, then open http://localhost:8000/app
# Press Ctrl+C in this window to stop the app and the worker.

Set-Location $PSScriptRoot
$python = ".\.venv\Scripts\python.exe"

docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Starting Docker, this can take a minute..."
    Start-Process "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe"
    do { Start-Sleep 3; docker info *> $null } until ($LASTEXITCODE -eq 0)
}

docker compose up -d --wait postgres
& $python -m engine.tools.backup
if ($LASTEXITCODE -ne 0) { Write-Host "Today's backup could not be made. Dvantora will start anyway." }
& $python -m engine.tools.migrate
if ($LASTEXITCODE -ne 0) { Write-Host "The database could not be updated."; exit 1 }

$worker = Start-Process $python -ArgumentList "-m", "engine.pipeline.worker" -PassThru -NoNewWindow
try {
    Write-Host "Open http://localhost:8000/app"
    & $python -m uvicorn engine.api.main:app --port 8000
}
finally {
    Stop-Process -Id $worker.Id -ErrorAction SilentlyContinue
}
