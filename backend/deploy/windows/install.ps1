# One-time setup of the collector on this Windows PC. Run in an elevated PowerShell:
#   powershell -ExecutionPolicy Bypass -File install.ps1 [-Account ctrt-svc|SYSTEM|<existing user>]
# Every step is printed and asks y/N first. Re-running is safe (each step checks before acting).
param(
    [string]$Account = 'ctrt-svc',
    [string]$Root = 'C:\ctrt',
    [string]$RepoUrl = '',
    [string]$Ref = 'main'
)
$ErrorActionPreference = 'Stop'
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')) {
    throw 'Run this in an elevated (Administrator) PowerShell.'
}
function Step($title, $detail) {
    Write-Host "`n== $title" -ForegroundColor Cyan
    Write-Host $detail
    return ((Read-Host 'Do this? [y/N]') -match '^[yY]')
}

# 1. Prerequisites (never installed for you)
$git = Get-Command git -ErrorAction SilentlyContinue
$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
if (-not $git) { throw 'git not found. Run: winget install Git.Git   (then open a new elevated PowerShell)' }
if (-not $uvCmd -and -not (Test-Path "$Root\bin\uv.exe")) { throw 'uv not found. Run: winget install astral-sh.uv   (then open a new elevated PowerShell)' }
if (-not $RepoUrl) { $RepoUrl = (git -C $PSScriptRoot remote get-url origin) }

# 2. Folders. Everything (uv, Python, venv, logs) lives under $Root so any account can run it.
$app = "$Root\app"; $data = "$Root\data"; $logs = "$Root\logs"
if (Step 'Folders and toolchain' "Create $Root\{app,data,logs,bin,python,uv-cache}; copy uv.exe to $Root\bin; clone/update $RepoUrl ($Ref) into $app; uv sync --frozen --no-dev") {
    'app', 'data', 'logs', 'bin', 'python', 'uv-cache' | ForEach-Object { New-Item -ItemType Directory -Force "$Root\$_" | Out-Null }
    if ($uvCmd) { Copy-Item $uvCmd.Source "$Root\bin\uv.exe" -Force }
    if (Test-Path "$app\.git") { git -C $app fetch --all --tags; git -C $app checkout $Ref; git -C $app pull --ff-only }
    else { git clone --branch $Ref $RepoUrl $app }
    if ($LASTEXITCODE) { throw 'git failed' }
    $env:UV_PYTHON_INSTALL_DIR = "$Root\python"; $env:UV_CACHE_DIR = "$Root\uv-cache"
    Push-Location "$app\backend"; & "$Root\bin\uv.exe" sync --frozen --no-dev; $rc = $LASTEXITCODE; Pop-Location
    if ($rc) { throw 'uv sync failed' }
}

# 3. Service account
$principalArgs = @{}
$cred = $null
$acct = $null
if ($Account -eq 'SYSTEM') {
    if (Step 'Account' 'The task will run as NT AUTHORITY\SYSTEM (no password needed).') {
        $acct = 'SYSTEM'
        $principalArgs = @{ Principal = (New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Limited) }
    }
} else {
    $exists = Get-LocalUser -Name $Account -ErrorAction SilentlyContinue
    if (Step 'Account' "The task will run as $Account$(if (-not $exists) { ' (created now as a standard local user, password never expires, not an administrator)' }). You will be asked for its password; it is used once and not stored in any file.") {
        if ($exists) { $cred = Get-Credential -UserName $Account -Message "Password of $Account" }
        else {
            $cred = Get-Credential -UserName $Account -Message "Choose a password for the new account $Account"
            New-LocalUser -Name $Account -Password $cred.Password -PasswordNeverExpires -UserMayNotChangePassword -Description 'ctrt collector service account' | Out-Null
        }
        $acct = $Account
        $principalArgs = @{ User = $cred.UserName; Password = $cred.GetNetworkCredential().Password; RunLevel = 'Limited' }
    }
}

# 4. Permissions and .env. No inherited rights from C:\ (Authenticated Users would have Modify there,
# and the stop script runs as SYSTEM at shutdown): the service account may only read the code and
# toolchain, and write only data, logs and the uv cache.
if (-not $acct) { throw 'No service account was chosen in step 3, so permissions and the task cannot be set up. Re-run and accept step 3.' }
if (Step 'Permissions and .env' "Remove inherited ACLs from $Root. Administrators and SYSTEM: Full. ${acct}: Read+Execute on everything, Modify only on data, logs, uv-cache. Create $app\backend\.env from a template if absent, readable only by $acct, SYSTEM and Administrators.") {
    icacls $Root /inheritance:r /grant:r 'Administrators:(OI)(CI)F' 'SYSTEM:(OI)(CI)F' | Out-Null
    if ($acct -ne 'SYSTEM') {
        icacls $Root /grant:r "${acct}:(OI)(CI)RX" | Out-Null
        'data', 'logs', 'uv-cache' | ForEach-Object { icacls "$Root\$_" /grant:r "${acct}:(OI)(CI)M" | Out-Null }
    }
    $env_ = "$app\backend\.env"
    if (-not (Test-Path $env_)) {
        @"
# Edit this file (notepad). Direct (non-pooled) Neon connection string for the PRODUCTION branch.
DATABASE_URL=
# healthchecks.io ping URL (period 15 min, grace 30 min); leave empty to disable
HEALTHCHECK_URL=
# Optional overrides (defaults in docs/plan.md section 3): POLL_SECONDS=60 FLUSH_SECONDS=900
"@ | Set-Content -Encoding ascii $env_
    }
    icacls $env_ /inheritance:r /grant:r "${acct}:R" 'Administrators:F' 'SYSTEM:R' | Out-Null
    Write-Host "Now edit $env_ (DATABASE_URL, HEALTHCHECK_URL). The installer never sees these values."
    Write-Host "`nResulting ACLs (check: no 'Users' / 'Authenticated Users' write access):"
    $env_, "$Root", "$Root\bin", "$Root\data" | ForEach-Object { icacls $_ | Select-Object -SkipLast 2 }
} else { Write-Warning "Skipped: $Root keeps ACLs inherited from C:\ (a standard user may be able to edit the scripts)." }

# 5. Power: AC sleep and hibernate off (AC values only)
if (Step 'Power' "Current: $((powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE | Select-String 'Current AC').Line.Trim()). Set standby-timeout-ac 0 and hibernate-timeout-ac 0 (never sleep on AC).") {
    powercfg /change standby-timeout-ac 0; powercfg /change hibernate-timeout-ac 0
}

# 6. Scheduled task: at startup, whether or not anyone is logged on
if ($principalArgs.Count -and (Step 'Scheduled task' "Register 'ctrt-collector': at startup (+60 s), as $Account, runs whether logged on or not, restarts on failure, no time limit.")) {
    $ps1 = "$app\backend\deploy\windows\run-collector.ps1"
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$ps1`""
    $trigger = New-ScheduledTaskTrigger -AtStartup; $trigger.Delay = 'PT1M'
    $settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName 'ctrt-collector' -Action $action -Trigger $trigger -Settings $settings @principalArgs -Force | Out-Null
    Write-Host "Registered. Start it now with: Start-ScheduledTask ctrt-collector"
}
$cred = $null; $principalArgs = $null

Write-Host @"

Manual steps left (see docs/runbook.md):
  1. Edit $app\backend\.env, then: Start-ScheduledTask ctrt-collector
  2. Shutdown script (gpedit.msc): $app\backend\deploy\windows\stop-collector.ps1
  3. Windows Update active hours / restart time around 03:00-04:00
"@
