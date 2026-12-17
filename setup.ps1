$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Sync-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
    $links = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links"
    if (Test-Path $links) { $env:Path = "$links;$env:Path" }
}

function Test-Python312 {
    try { & py -3.12 --version *> $null; return ($LASTEXITCODE -eq 0) } catch { return $false }
}

Sync-Path

if (-not (Test-Python312)) {
    Write-Host "Installing Python 3.12 (the libraries have no builds for 3.14 yet)..."
    winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
    Sync-Path
    if (-not (Test-Python312)) { throw "Python 3.12 still not found. Close this window, open a new PowerShell and run setup.ps1 again." }
}

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "Installing ffmpeg..."
    winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements
    Sync-Path
    if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { throw "ffmpeg still not on PATH. Close this window, open a new PowerShell and run setup.ps1 again." }
}

Write-Host "python: $(& py -3.12 --version)  ffmpeg: $((Get-Command ffmpeg).Source)"

if (-not (Test-Path .venv)) { & py -3.12 -m venv .venv }
& .\.venv\Scripts\python -m pip install -U pip
& .\.venv\Scripts\pip install -r requirements.txt
& .\.venv\Scripts\python transcribe.py --check
