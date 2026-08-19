param(
    [ValidateRange(2, 120)]
    [int]$VerifySeconds = 8
)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$code = Join-Path $root 'code'
$out = Join-Path $root 'out'
$script = Join-Path $code 'dashboard_unified_refresh.py'
$python = Join-Path $code '.venv\Scripts\python.exe'
$lock = Join-Path $out 'dashboard_unified_refresh.loop.lock'
$rolling = Join-Path $out 'rolling_performance.json'

foreach ($required in @($script, $python, $out)) {
    if (-not (Test-Path -LiteralPath $required)) {
        throw "Required dashboard path is missing: $required"
    }
}

if (Test-Path -LiteralPath $lock) {
    $resolvedLock = (Resolve-Path -LiteralPath $lock).Path
    $resolvedOut = (Resolve-Path -LiteralPath $out).Path
    if (-not $resolvedLock.StartsWith($resolvedOut, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw 'Dashboard lock escaped the intended output directory.'
    }

    $payload = Get-Content -LiteralPath $resolvedLock -Raw | ConvertFrom-Json
    $ownerPid = [int]$payload.pid
    $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerPid" -ErrorAction SilentlyContinue
    if ($owner) {
        $expectedName = [System.IO.Path]::GetFileName($script)
        if ($owner.Name -notmatch '^python(?:\.exe)?$' -or $owner.CommandLine -notmatch [regex]::Escape($expectedName)) {
            throw "Refusing to stop unverified lock owner PID $ownerPid."
        }
        Stop-Process -Id $ownerPid -Force
        Wait-Process -Id $ownerPid -Timeout 10 -ErrorAction SilentlyContinue
        if (Get-Process -Id $ownerPid -ErrorAction SilentlyContinue) {
            throw "Dashboard publisher PID $ownerPid did not stop. Run this script from an elevated PowerShell session."
        }
    }
    Remove-Item -LiteralPath $resolvedLock -Force
}

$process = Start-Process -WindowStyle Hidden -FilePath $python -ArgumentList $script, '--loop' -WorkingDirectory $code -PassThru
Start-Sleep -Seconds $VerifySeconds

if (-not (Get-Process -Id $process.Id -ErrorAction SilentlyContinue)) {
    throw 'The dashboard publisher exited during startup verification.'
}
if (-not (Test-Path -LiteralPath $lock)) {
    throw 'The dashboard publisher did not acquire its singleton lock.'
}

$newLock = Get-Content -LiteralPath $lock -Raw | ConvertFrom-Json
if ([int]$newLock.pid -ne $process.Id) {
    throw 'The singleton lock does not belong to the newly started publisher.'
}
if (-not (Test-Path -LiteralPath $rolling)) {
    throw 'The publisher did not create rolling_performance.json.'
}

$status = Get-Content -LiteralPath $rolling -Raw | ConvertFrom-Json
if ($status.live_now -ne $false -or $status.live_orders_enabled -ne $false -or $status.claim_status -ne 'PAPER_ONLY') {
    throw 'The refreshed performance artifact does not preserve the paper-only claim boundary.'
}

[pscustomobject]@{
    status = 'PASS'
    publisher_pid = $process.Id
    execution_mode = $status.execution_mode
    claim_status = $status.claim_status
    live_orders_enabled = $status.live_orders_enabled
    rolling_performance_path = $rolling
} | ConvertTo-Json
