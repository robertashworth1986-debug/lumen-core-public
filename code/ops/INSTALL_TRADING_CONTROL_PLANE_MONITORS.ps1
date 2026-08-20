[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$StartNow
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$PolicyPath = Join-Path $RepoRoot 'config\trading_control_plane_monitor_policy_v1.json'
$VerifierPath = Join-Path $RepoRoot 'code\ops\VERIFY_TRADING_CONTROL_PLANE_MONITORS.py'
$ReceiptPath = Join-Path $RepoRoot 'out\ops\trading_control_plane_task_install_latest.json'
$Policy = Get-Content -LiteralPath $PolicyPath -Raw | ConvertFrom-Json
$PythonPath = (Get-Command python.exe -ErrorAction Stop).Source
$PrincipalId = [Security.Principal.WindowsIdentity]::GetCurrent().Name

function Format-TaskArgument([string]$Value) {
    return '"' + $Value.Replace('"', '\"') + '"'
}

function Get-RelativeSourceHash([string]$RelativePath) {
    $Path = Join-Path $RepoRoot ($RelativePath.Replace('/', '\'))
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Required source is missing: $RelativePath"
    }
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

$TaskPlans = @()
foreach ($Spec in $Policy.tasks) {
    $ScriptPath = Join-Path $RepoRoot ([string]$Spec.script).Replace('/', '\')
    if (-not (Test-Path -LiteralPath $ScriptPath)) {
        throw "Monitor script is missing: $ScriptPath"
    }
    $CommandParts = @((Format-TaskArgument $ScriptPath))
    foreach ($Argument in @($Spec.arguments)) {
        $CommandParts += Format-TaskArgument ([string]$Argument)
    }
    $ActionArguments = $CommandParts -join ' '
    foreach ($Forbidden in @($Policy.forbidden_command_markers)) {
        if ($ActionArguments.IndexOf([string]$Forbidden, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
            throw "Task $($Spec.task_name) contains forbidden command marker: $Forbidden"
        }
    }
    $TaskPlans += [ordered]@{
        id = [string]$Spec.id
        task_name = [string]$Spec.task_name
        execute = $PythonPath
        arguments = $ActionArguments
        working_directory = $RepoRoot
        script = [string]$Spec.script
        receipt = [string]$Spec.receipt
    }
}

$Result = [ordered]@{
    schema = 'trading_control_plane_task_install_receipt_v1'
    generated_utc = (Get-Date).ToUniversalTime().ToString('o')
    status = if ($Apply) { 'APPLY_REQUESTED' } else { 'DRY_RUN' }
    mutation_performed = $false
    started_now = $false
    principal = [ordered]@{
        user_id = $PrincipalId
        logon_type = [string]$Policy.principal.logon_type
        run_level = [string]$Policy.principal.run_level
    }
    task_settings = $Policy.task_settings
    tasks = $TaskPlans
    source_hashes = [ordered]@{
        'code/ops/INSTALL_TRADING_CONTROL_PLANE_MONITORS.ps1' = Get-RelativeSourceHash 'code/ops/INSTALL_TRADING_CONTROL_PLANE_MONITORS.ps1'
        'code/ops/VERIFY_TRADING_CONTROL_PLANE_MONITORS.py' = Get-RelativeSourceHash 'code/ops/VERIFY_TRADING_CONTROL_PLANE_MONITORS.py'
        'config/trading_control_plane_monitor_policy_v1.json' = Get-RelativeSourceHash 'config/trading_control_plane_monitor_policy_v1.json'
    }
    execution_authorized = $false
    claim_boundary = [string]$Policy.claim_boundary
}

if ($StartNow -and -not $Apply) {
    throw '-StartNow requires -Apply.'
}

if (-not $Apply) {
    $Result | ConvertTo-Json -Depth 10
    exit 0
}

$Settings = New-ScheduledTaskSettingsSet `
    -Hidden `
    -MultipleInstances IgnoreNew `
    -StartWhenAvailable `
    -RestartCount ([int]$Policy.task_settings.restart_count) `
    -RestartInterval (New-TimeSpan -Seconds ([int]$Policy.task_settings.restart_interval_seconds)) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries
$Principal = New-ScheduledTaskPrincipal `
    -UserId $PrincipalId `
    -LogonType Interactive `
    -RunLevel Limited

foreach ($Plan in $TaskPlans) {
    $Action = New-ScheduledTaskAction `
        -Execute $Plan.execute `
        -Argument $Plan.arguments `
        -WorkingDirectory $Plan.working_directory
    $Trigger = New-ScheduledTaskTrigger -AtLogOn -User $PrincipalId
    $Task = New-ScheduledTask `
        -Action $Action `
        -Trigger $Trigger `
        -Settings $Settings `
        -Principal $Principal `
        -Description 'LumenCore fail-closed trading control-plane monitor; no order authority.'
    Register-ScheduledTask -TaskName $Plan.task_name -InputObject $Task -Force | Out-Null
}

$Registered = @()
foreach ($Plan in $TaskPlans) {
    $Task = Get-ScheduledTask -TaskName $Plan.task_name -ErrorAction Stop
    $Action = @($Task.Actions)[0]
    $TaskPassed = (
        [string]$Action.Execute -eq [string]$Plan.execute -and
        [string]$Action.Arguments -eq [string]$Plan.arguments -and
        [string]$Action.WorkingDirectory -eq [string]$Plan.working_directory -and
        [string]$Task.Principal.RunLevel -eq 'Limited' -and
        [string]$Task.Settings.MultipleInstances -eq 'IgnoreNew' -and
        [bool]$Task.Settings.Hidden
    )
    if (-not $TaskPassed) {
        throw "Registered task failed exact-action or least-privilege verification: $($Plan.task_name)"
    }
    $Registered += [ordered]@{
        task_name = $Plan.task_name
        state = [string]$Task.State
        enabled = [bool]$Task.Settings.Enabled
        exact_action_verified = $true
        least_privilege_verified = $true
    }
}

if ($StartNow) {
    foreach ($Plan in $TaskPlans) {
        Start-ScheduledTask -TaskName $Plan.task_name
    }
    $Result.started_now = $true
}

$Result.status = 'APPLIED'
$Result.mutation_performed = $true
$Result.registered_tasks = $Registered
$ReceiptDirectory = Split-Path -Parent $ReceiptPath
New-Item -ItemType Directory -Path $ReceiptDirectory -Force | Out-Null
$Result | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $ReceiptPath -Encoding utf8
$Result | ConvertTo-Json -Depth 10
