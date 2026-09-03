param(
    [string]$Controller = "Robert",
    [int]$GatewayPort = 8787,
    [string]$GatewayHost = "127.0.0.1",
    [string]$ActionTimeApproval = "",
    [string]$ExpectedRuntimeSha256 = ""
)

$ErrorActionPreference = "Stop"

$stackRoot = "c:\LumaTrader\INSTITUTIONAL_STACK_V2"
$codeDir = Join-Path $stackRoot "code"
$execDir = Join-Path $codeDir "execution"
$runtimeControlPath = Join-Path $stackRoot "config\runtime_control.json"
$safetyAuditPath = Join-Path $stackRoot "out\ops\trading_stack_safety_audit_latest.json"
$approvalReceiptPath = Join-Path $stackRoot "out\execution\live_action_time_approval_receipt_latest.json"
$requiredApprovalPhrase = "ARM LUMENCORE LIVE COMPOUNDING"

$gatewayPy = Join-Path $stackRoot ".venv\Scripts\python.exe"
$runtimePy = "c:\LumaTrader\venv3.11\Scripts\python.exe"
$systemPy = "C:\Program Files\Python311\python.exe"
if (Test-Path $systemPy) {
    $daemonPy = $systemPy
} else {
    $daemonPy = $runtimePy
}

$gatewayScriptArgs = @(
    "-m", "uvicorn", "luma_experience_gateway:app",
    "--host", $GatewayHost,
    "--port", "$GatewayPort",
    "--log-level", "warning"
)

$daemonScript = Join-Path $execDir "approval_autofire_daemon.py"
$daemonArgs = @(
    $daemonScript,
    "--gateway-url", "http://$GatewayHost`:$GatewayPort",
    "--controller", $Controller,
    "--interval-sec", "5",
    "--include-existing"
)

$executorScript = Join-Path $execDir "live_executor.py"
$executorArgs = @($executorScript)

function Get-ProcsByPattern {
    param([string]$Pattern)
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like $Pattern }
}

function Assert-LiveExecutionHumanUnlock {
    if (Test-Path -LiteralPath "$runtimeControlPath.inventory-halt" -ErrorAction Stop) {
        throw "Inventory reconciliation remains unresolved; live startup is blocked."
    }
    if ($ActionTimeApproval -cne $requiredApprovalPhrase) {
        throw "Live execution requires the exact action-time phrase: $requiredApprovalPhrase"
    }

    $unlockToken = [string]$env:LUMA_HUMAN_UNLOCK_TOKEN
    if ([string]::IsNullOrWhiteSpace($unlockToken) -or $unlockToken.Length -lt 32) {
        throw "Live execution is disabled until private LUMA_HUMAN_UNLOCK_TOKEN is configured with at least 32 characters."
    }

    if ($ExpectedRuntimeSha256 -notmatch '^[0-9A-Fa-f]{64}$') {
        throw "Live execution requires -ExpectedRuntimeSha256 bound to the exact pre-arm runtime control file."
    }
    if (-not (Test-Path -LiteralPath $runtimeControlPath -PathType Leaf)) {
        throw "Canonical runtime control is missing: $runtimeControlPath"
    }
    if (-not (Test-Path -LiteralPath $safetyAuditPath -PathType Leaf)) {
        throw "A fresh trading safety audit is required before live execution."
    }

    $safetyAudit = Get-Content -LiteralPath $safetyAuditPath -Raw | ConvertFrom-Json
    $safetyAuditGenerated = [datetimeoffset]::Parse([string]$safetyAudit.generated_utc)
    $safetyAuditAgeSeconds = ((Get-Date).ToUniversalTime() - $safetyAuditGenerated.UtcDateTime).TotalSeconds
    if ($safetyAuditAgeSeconds -lt 0 -or $safetyAuditAgeSeconds -gt 300) {
        throw "Trading safety audit must be regenerated within five minutes of live approval."
    }
    if (
        [string]$safetyAudit.posture -cne "PAPER_OK" -or
        @($safetyAudit.blockers).Count -ne 0
    ) {
        throw "Trading safety audit has unresolved blockers; live execution remains disabled."
    }

    $promotionValidator = Join-Path $execDir "live_action_authority.py"
    $promotionJson = & $daemonPy $promotionValidator --check-promotion-audit $safetyAuditPath
    if ($LASTEXITCODE -ne 0) {
        throw "Live-promotion eligibility is missing, stale or failed; live execution remains disabled."
    }
    $promotion = $promotionJson | ConvertFrom-Json
    if ($promotion.eligible -isnot [bool] -or $promotion.eligible -ne $true) {
        throw "Live-promotion eligibility did not explicitly pass."
    }
    $script:approvedSafetyAuditSha256 = [string]$promotion.audit_sha256

    $actualRuntimeSha256 = (Get-FileHash -LiteralPath $runtimeControlPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualRuntimeSha256 -cne $ExpectedRuntimeSha256.ToLowerInvariant()) {
        throw "Runtime control changed after approval; obtain a fresh action-time approval and hash."
    }

    $preArmRuntime = Get-Content -LiteralPath $runtimeControlPath -Raw | ConvertFrom-Json
    if (
        ([string]$preArmRuntime.mode).ToLowerInvariant() -ne "paper" -or
        $preArmRuntime.allow_live_orders -isnot [bool] -or
        $preArmRuntime.allow_live_orders -ne $false -or
        $preArmRuntime.paper_enabled -isnot [bool] -or
        $preArmRuntime.paper_enabled -ne $true -or
        $preArmRuntime.kill_switch -isnot [bool] -or
        $preArmRuntime.kill_switch -ne $true
    ) {
        throw "Pre-arm runtime must be fail-closed: mode=paper, allow_live_orders=false, paper_enabled=true, kill_switch=true."
    }

    Remove-Variable unlockToken -ErrorAction SilentlyContinue
    return $actualRuntimeSha256
}

function Ensure-Gateway {
    $listener = Get-NetTCPConnection -LocalPort $GatewayPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($listener) {
        Write-Host "[STACK] gateway already listening on $GatewayHost`:$GatewayPort (pid=$($listener.OwningProcess))"
        return
    }

    Push-Location $codeDir
    try {
        Start-Process -FilePath $gatewayPy -ArgumentList $gatewayScriptArgs -WindowStyle Hidden | Out-Null
    } finally {
        Pop-Location
    }

    $deadline = (Get-Date).AddSeconds(20)
    do {
        Start-Sleep -Milliseconds 400
        $listener = Get-NetTCPConnection -LocalPort $GatewayPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    } while (-not $listener -and (Get-Date) -lt $deadline)

    if (-not $listener) {
        throw "gateway failed to bind on $GatewayHost`:$GatewayPort"
    }

    Write-Host "[STACK] gateway started on $GatewayHost`:$GatewayPort (pid=$($listener.OwningProcess))"
}

function Ensure-Daemon {
    $running = Get-ProcsByPattern "*approval_autofire_daemon.py*" | Select-Object -First 1
    if ($running) {
        Write-Host "[STACK] autofire daemon already running (pid=$($running.ProcessId))"
        return
    }

    Start-Process -FilePath $daemonPy -ArgumentList $daemonArgs -WindowStyle Hidden | Out-Null

    $deadline = (Get-Date).AddSeconds(15)
    do {
        Start-Sleep -Milliseconds 400
        $running = Get-ProcsByPattern "*approval_autofire_daemon.py*" | Select-Object -First 1
    } while (-not $running -and (Get-Date) -lt $deadline)

    if (-not $running) {
        throw "autofire daemon failed to start"
    }

    Write-Host "[STACK] autofire daemon running (pid=$($running.ProcessId))"
}

function Ensure-LiveExecutor {
    $matches = @(Get-ExecutorProcesses)
    if ($matches.Count -gt 1) { throw "Multiple executor processes; resolve ownership before approval." }
    $running = $matches | Select-Object -First 1
    if ($running) {
        Write-Host "[STACK] live executor already running (pid=$($running.ProcessId))"
        return [int]$running.ProcessId
    }

    # Clear stale duplicate-child marker so PID recycling can't false-block the executor.
    $env:LUMA_LIVE_EXECUTOR_ROOT_PID = ""

    Push-Location $execDir
    try {
        Start-Process -FilePath $runtimePy -ArgumentList $executorArgs -WindowStyle Hidden | Out-Null
    } finally {
        Pop-Location
    }

    $deadline = (Get-Date).AddSeconds(15)
    do {
        Start-Sleep -Milliseconds 400
        $matches = @(Get-ExecutorProcesses)
        if ($matches.Count -gt 1) { throw "Multiple executor processes; no approval issued." }
        $running = $matches | Select-Object -First 1
    } while (-not $running -and (Get-Date) -lt $deadline)

    if (-not $running) {
        throw "live executor failed to start"
    }

    Write-Host "[STACK] live executor running (pid=$($running.ProcessId))"
    return [int]$running.ProcessId
}

function Get-ExecutorProcesses {
    $scriptPattern = '(?i)(?:^|\s)"?' + [regex]::Escape($executorScript) + '"?(?:\s|$)'
    $candidates = @(Get-CimInstance Win32_Process | Where-Object {
        @($runtimePy, $executorBasePy) -icontains $_.ExecutablePath -and $_.CommandLine -match $scriptPattern
    })
    # A Windows venv redirector and its Python worker share the command line.
    # Only leaf workers may own approval; multiple workers remain an error.
    $candidates | Where-Object {
        $candidatePid = $_.ProcessId
        @($candidates | Where-Object { $_.ParentProcessId -eq $candidatePid }).Count -eq 0
    }
}

# A live transition is consequential and must be bound to the exact disarmed file.
$preArmRuntimeSha256 = Assert-LiveExecutionHumanUnlock
$safetyAuditSha256 = (Get-FileHash -LiteralPath $safetyAuditPath -Algorithm SHA256).Hash.ToLowerInvariant()
if ($safetyAuditSha256 -cne $script:approvedSafetyAuditSha256) {
    throw "Trading safety audit changed after eligibility validation; obtain fresh approval."
}
$executorBasePy = & $runtimePy -c "import sys; print(sys._base_executable)"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $executorBasePy -PathType Leaf)) {
    throw "Cannot resolve the configured executor interpreter; no live transition permitted."
}
# Re-arming identical bytes must not temporarily revive an earlier receipt.
if (Test-Path -LiteralPath $approvalReceiptPath) {
    Remove-Item -LiteralPath $approvalReceiptPath -ErrorAction Stop
}
$runtime = Get-Content -LiteralPath $runtimeControlPath -Raw | ConvertFrom-Json
$runtime.mode = "live"
$runtime.allow_live_orders = $true
$runtime.paper_enabled = $false
$runtime.kill_switch = $false
$runtimeTempPath = "$runtimeControlPath.tmp.$PID"
$runtime | ConvertTo-Json -Depth 99 | Set-Content -LiteralPath $runtimeTempPath -Encoding utf8
Move-Item -LiteralPath $runtimeTempPath -Destination $runtimeControlPath -Force
$armedRuntimeSha256 = (Get-FileHash -LiteralPath $runtimeControlPath -Algorithm SHA256).Hash.ToLowerInvariant()

Ensure-Gateway
Ensure-Daemon
$executorPid = Ensure-LiveExecutor
$identityJson = & $daemonPy (Join-Path $execDir "live_action_authority.py") --process-identity $executorPid
if ($LASTEXITCODE -ne 0) { throw "Executor process identity unavailable; no approval issued." }
$identity = $identityJson | ConvertFrom-Json
if ($identity.execution_authorized -isnot [bool] -or $identity.execution_authorized -ne $false -or
    $identity.process_binding.pid -ne $executorPid -or
    [string]::IsNullOrWhiteSpace([string]$identity.process_binding.creation_identity)) {
    throw "Invalid executor process identity; no approval issued."
}
if ((Get-FileHash -LiteralPath $runtimeControlPath -Algorithm SHA256).Hash.ToLowerInvariant() -cne $armedRuntimeSha256 -or
    (Get-FileHash -LiteralPath $safetyAuditPath -Algorithm SHA256).Hash.ToLowerInvariant() -cne $safetyAuditSha256 -or
    (Test-Path -LiteralPath "$runtimeControlPath.inventory-halt" -ErrorAction Stop)) {
    throw "Safety state changed during startup; no approval issued."
}

$approvalReceiptDir = Split-Path -Parent $approvalReceiptPath
New-Item -ItemType Directory -Path $approvalReceiptDir -Force | Out-Null
@{
    schema = "live_action_time_approval_receipt_v2"
    generated_utc = (Get-Date).ToUniversalTime().ToString("o")
    controller = $Controller
    human_unlock_verified = $true
    exact_action_time_phrase_verified = $true
    pre_arm_runtime_sha256 = $preArmRuntimeSha256
    armed_runtime_sha256 = $armedRuntimeSha256
    safety_audit_sha256 = $safetyAuditSha256
    runtime_control_path = "config/runtime_control.json"
    authorization_scope = "single_live_stack_start"
    reusable_for_restart = $false
    process_binding = $identity.process_binding
} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath "$approvalReceiptPath.tmp.$PID" -Encoding utf8
Move-Item -LiteralPath "$approvalReceiptPath.tmp.$PID" -Destination $approvalReceiptPath -Force
Write-Host "[STACK] runtime control set to live / allow_live_orders=true / max_open_positions=$($runtime.max_open_positions) / loop_seconds=$($runtime.loop_seconds)"

# Final health summary
$q = Invoke-RestMethod -Uri "http://$GatewayHost`:$GatewayPort/api/master/approval-queue" -Method Get
$pending = @($q.tickets | Where-Object { $_.approval_state -eq "PENDING_HUMAN_APPROVAL" }).Count
Write-Host "[STACK] control.max_open_positions=$($q.control_flags.max_open_positions) pending_approvals=$pending"
Write-Host "[STACK] live compounding stack is up"
