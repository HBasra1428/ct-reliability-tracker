# Supervisor: runs `ctrt collect` and restarts it if it dies. Started by the ctrt-collector task.
# Exit code 0 from the collector means "stopped on request, final flush done": we exit too.
param(
    [string]$Backend = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)),
    [string]$Root = 'C:\ctrt',
    [string]$DataDir = (Join-Path $Root 'data'),
    [string]$LogDir = (Join-Path $Root 'logs'),
    [string]$Uv = (Join-Path $Root 'bin\uv.exe'),
    [int]$RestartDelaySecs = 15,
    [int]$KeepLogDays = 14
)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force $DataDir, $LogDir | Out-Null
if (-not (Test-Path $Uv)) { $Uv = (Get-Command uv -ErrorAction Stop).Source }

# Same paths as stop-collector.ps1; env vars override .env.
$env:HEARTBEAT_FILE = Join-Path $DataDir 'heartbeat'
$env:STOP_FILE = Join-Path $DataDir 'stop'
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONUTF8 = '1'
if (Test-Path (Join-Path $Root 'python')) {   # install.ps1 layout: nothing outside C:\ctrt
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Root 'python'
    $env:UV_CACHE_DIR = Join-Path $Root 'uv-cache'
}

function New-LogName { Join-Path $LogDir "collector-$(Get-Date -Format yyyyMMdd-HHmmss).log" }
$script:Log = New-LogName
function Write-Sup($msg) {   # a log problem (e.g. a sharing violation) must never kill the supervisor
    try { Add-Content $script:Log "$(Get-Date -Format s) SUPERVISOR $msg" } catch { }
}
function Remove-OldLogs {
    Get-ChildItem $LogDir -Filter 'collector-*.log' | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepLogDays) } | Remove-Item -Force -ErrorAction SilentlyContinue
}

Set-Location $Backend
Remove-Item $env:STOP_FILE -ErrorAction SilentlyContinue   # stale from a previous shutdown
Write-Sup "supervisor started (backend=$Backend)"
$lastClean = Get-Date -Format yyyyMMdd
while ($true) {
    Remove-OldLogs
    $script:Log = New-LogName; $log = $script:Log
    # cmd does the >> redirection: Start-Process can't append and can't merge stderr into stdout.
    $p = Start-Process -FilePath $env:ComSpec -PassThru -NoNewWindow -ArgumentList `
        "/c", "`"`"$Uv`" run --frozen --no-sync ctrt collect >> `"$log`" 2>&1`""
    $null = $p.Handle   # without this, ExitCode is empty after a timed WaitForExit
    while (-not $p.WaitForExit(60000)) {
        if ((Get-Date -Format yyyyMMdd) -ne $lastClean) { Remove-OldLogs; $lastClean = Get-Date -Format yyyyMMdd }
    }
    $code = $p.ExitCode
    if ($code -eq 0) { Write-Sup 'collector stopped cleanly; supervisor exiting'; exit 0 }
    if (Test-Path $env:STOP_FILE) { Write-Sup "collector exited $code with a stop request pending; supervisor exiting"; exit 0 }
    Write-Sup "collector exited with code $code; restarting in $RestartDelaySecs s"
    Start-Sleep $RestartDelaySecs
}
