$ErrorActionPreference = "Stop"

$RootDir = $PSScriptRoot
$BackendDir = Join-Path $RootDir "backend"
$FrontendDir = Join-Path $RootDir "frontend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$UvicornExe = Join-Path $BackendDir ".venv\Scripts\uvicorn.exe"
$NodeModules = Join-Path $FrontendDir "node_modules"

Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "  CodeTrace AI — Windows PowerShell Launcher" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan

# 1. Ensure Backend virtualenv & dependencies
if (-not (Test-Path $UvicornExe)) {
    Write-Host "[Backend] Creating .venv and installing dependencies..." -ForegroundColor Yellow
    Push-Location $BackendDir
    try {
        if (-not (Test-Path $VenvPython)) {
            python -m venv .venv
        }
        & $VenvPython -m pip install --upgrade pip
        & $VenvPython -m pip install -r requirements.txt
    } finally {
        Pop-Location
    }
}

# 2. Ensure Frontend node_modules
if (-not (Test-Path $NodeModules)) {
    Write-Host "[Frontend] Installing npm dependencies..." -ForegroundColor Yellow
    Push-Location $FrontendDir
    try {
        npm install
    } finally {
        Pop-Location
    }
}

Write-Host ""
Write-Host "Starting servers..." -ForegroundColor Green
Write-Host "  -> Backend API:  http://localhost:8000 (Swagger: http://localhost:8000/docs)"
Write-Host "  -> Frontend UI:  http://localhost:3000"
Write-Host "  Press Ctrl+C to stop both servers." -ForegroundColor DarkGray
Write-Host ""

$backendProc = $null
$frontendProc = $null

try {
    $backendProc = Start-Process -FilePath $UvicornExe `
        -ArgumentList "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload" `
        -WorkingDirectory $BackendDir `
        -NoNewWindow `
        -PassThru

    $frontendProc = Start-Process -FilePath "npm.cmd" `
        -ArgumentList "run", "dev" `
        -WorkingDirectory $FrontendDir `
        -NoNewWindow `
        -PassThru

    while (-not $backendProc.HasExited -and -not $frontendProc.HasExited) {
        Start-Sleep -Milliseconds 500
    }
} finally {
    Write-Host "`nStopping servers..." -ForegroundColor Yellow
    if ($backendProc -and -not $backendProc.HasExited) {
        Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($frontendProc -and -not $frontendProc.HasExited) {
        taskkill /PID $frontendProc.Id /T /F 2>$null | Out-Null
    }
}
