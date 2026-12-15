# Stop, update, migrate, start. Run as Administrator from C:\ctrt\app\backend\deploy\windows.
param([string]$Root = 'C:\ctrt', [string]$Task = 'ctrt-collector')
$ErrorActionPreference = 'Stop'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $Root 'python'
$env:UV_CACHE_DIR = Join-Path $Root 'uv-cache'
$uv = Join-Path $Root 'bin\uv.exe'
& (Join-Path $PSScriptRoot 'stop-collector.ps1') -Root $Root
if ($LASTEXITCODE -ne 0) { throw 'collector did not stop cleanly; not upgrading' }
Stop-ScheduledTask $Task -ErrorAction SilentlyContinue   # ends the supervisor if it is still around
Set-Location (Join-Path $Root 'app')
git pull --ff-only; if ($LASTEXITCODE) { throw 'git pull failed' }
Set-Location backend
& $uv sync --frozen --no-dev; if ($LASTEXITCODE) { throw 'uv sync failed' }
& $uv run --frozen ctrt migrate; if ($LASTEXITCODE) { throw 'migrate failed' }
Start-ScheduledTask $Task
Write-Output "started $Task"
