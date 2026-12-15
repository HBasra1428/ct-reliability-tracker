# Asks the collector to flush and exit (creates STOP_FILE), then waits for it. Used before upgrades,
# and as the Windows shutdown script (Windows sends no SIGTERM to a windowless process).
param(
    [string]$Root = 'C:\ctrt',
    [string]$DataDir = (Join-Path $Root 'data'),
    [string]$LogDir = (Join-Path $Root 'logs'),
    [int]$WaitSecs = 90
)
$stop = Join-Path $DataDir 'stop'
$hb = Join-Path $DataDir 'heartbeat'
if (-not (Test-Path $hb) -or ((Get-Date) - (Get-Item $hb).LastWriteTime).TotalSeconds -gt 180) {
    Write-Output 'collector is not running (heartbeat missing or older than 180 s); nothing to stop'
    exit 0
}
New-Item -ItemType Directory -Force $DataDir | Out-Null
New-Item -ItemType File -Force $stop | Out-Null
Write-Output "stop file created; waiting up to $WaitSecs s for the final flush"
$deadline = (Get-Date).AddSeconds($WaitSecs)
while ((Test-Path $stop) -and (Get-Date) -lt $deadline) { Start-Sleep 1 }   # the collector deletes it when done
if (Test-Path $stop) {
    Write-Output "TIMEOUT: collector did not finish within $WaitSecs s (stop file still present)"
    exit 1
}
Start-Sleep 2
$line = Get-ChildItem $LogDir -Filter 'collector-*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime |
    Select-Object -Last 1 | Get-Content -Tail 30 | Select-String 'final flush' | Select-Object -Last 1
Write-Output "collector stopped. Log says: $line"
if ("$line" -match 'FAILED') { exit 1 }
exit 0
