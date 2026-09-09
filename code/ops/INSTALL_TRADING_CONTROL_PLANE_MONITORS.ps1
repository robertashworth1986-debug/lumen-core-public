[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$StartNow,
    [ValidateNotNullOrEmpty()]
    [string[]]$TaskName
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$PolicyPath = Join-Path $RepoRoot 'config\trading_control_plane_monitor_policy_v1.json'
$VerifierPath = Join-Path $RepoRoot 'code\ops\VERIFY_TRADING_CONTROL_PLANE_MONITORS.py'
$ReceiptPath = Join-Path $RepoRoot 'out\ops\trading_control_plane_task_install_latest.json'
$Policy = Get-Content -LiteralPath $PolicyPath -Raw | ConvertFrom-Json
$PythonPath = (Get-Command python.exe -ErrorAction Stop).Source
$PrincipalId = [Security.Principal.WindowsIdentity]::GetCurrent().Name

$SelectedSpecs = @($Policy.tasks)
if ($PSBoundParameters.ContainsKey('TaskName')) {
    $UnknownTasks = @($TaskName | Where-Object { $_ -notin @($Policy.tasks.task_name) })
    if ($UnknownTasks.Count -gt 0) {
        throw 'Every -TaskName must exactly name a task in the monitor policy.'
    }
    $SelectedSpecs = @($Policy.tasks | Where-Object { $_.task_name -in $TaskName })
}
if ($SelectedSpecs.Count -eq 0) {
    throw 'No monitor tasks selected.'
}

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
foreach ($Spec in $SelectedSpecs) {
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
        task_mode = if ([string]::IsNullOrWhiteSpace([string]$Spec.task_mode)) { 'daemon' } else { [string]$Spec.task_mode }
        recovery_interval_seconds = if ($null -eq $Spec.recovery_interval_seconds) {
            [int]$Policy.task_settings.recovery_interval_seconds
        } else {
            [int]$Spec.recovery_interval_seconds
        }
    }
}

$Result = [ordered]@{
    schema = 'trading_control_plane_task_install_receipt_v1'
    generated_utc = (Get-Date).ToUniversalTime().ToString('o')
    status = if ($Apply) { 'APPLY_REQUESTED' } else { 'DRY_RUN' }
    mutation_performed = $false
    started_now = $false
    scope = if ($PSBoundParameters.ContainsKey('TaskName')) { 'SELECTED_TASKS' } else { 'ALL_POLICY_TASKS' }
    selected_task_names = @($SelectedSpecs.task_name)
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
    $LogonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $PrincipalId
    $RecoveryTrigger = New-ScheduledTaskTrigger `
        -Once `
        -At (Get-Date).AddSeconds(20) `
        -RepetitionInterval (New-TimeSpan -Seconds ([int]$Plan.recovery_interval_seconds)) `
        -RepetitionDuration (New-TimeSpan -Days ([int]$Policy.task_settings.recovery_duration_days))
    $Task = New-ScheduledTask `
        -Action $Action `
        -Trigger @($LogonTrigger, $RecoveryTrigger) `
        -Settings $Settings `
        -Principal $Principal `
        -Description 'LumenCore fail-closed trading control-plane monitor; no order authority.'
    Register-ScheduledTask -TaskPath '\' -TaskName $Plan.task_name -InputObject $Task -Force | Out-Null
}

$Registered = @()
foreach ($Plan in $TaskPlans) {
    $Matches = @(Get-ScheduledTask -TaskName $Plan.task_name -ErrorAction Stop)
    if ($Matches.Count -ne 1 -or [string]$Matches[0].TaskPath -ne '\') {
        throw "Registered task identity is not unique in the root folder: $($Plan.task_name)"
    }
    $Task = $Matches[0]
    $Actions = @($Task.Actions)
    if ($Actions.Count -ne 1 -or [string]$Actions[0].CimClass.CimClassName -ne 'MSFT_TaskExecAction') {
        throw "Registered task must contain exactly one executable action: $($Plan.task_name)"
    }
    $Action = $Actions[0]
    $Triggers = @($Task.Triggers)
    $HasLogonTrigger = @($Triggers | Where-Object {
        $_.CimClass.CimClassName -eq 'MSFT_TaskLogonTrigger' -and $_.Enabled -eq $true
    }).Count -eq 1
    $HasRecoveryTrigger = @($Triggers | Where-Object {
        $_.CimClass.CimClassName -eq 'MSFT_TaskTimeTrigger' -and
        $_.Enabled -eq $true -and
        [int][System.Xml.XmlConvert]::ToTimeSpan([string]$_.Repetition.Interval).TotalSeconds -eq
            [int]$Plan.recovery_interval_seconds -and
        [long][System.Xml.XmlConvert]::ToTimeSpan([string]$_.Repetition.Duration).TotalSeconds -eq
            ([long]$Policy.task_settings.recovery_duration_days * 86400)
    }).Count -eq 1
    $TaskPassed = (
        [string]$Action.Execute -eq [string]$Plan.execute -and
        [string]$Action.Arguments -eq [string]$Plan.arguments -and
        [string]$Action.WorkingDirectory -eq [string]$Plan.working_directory -and
        [string]$Task.Principal.RunLevel -eq 'Limited' -and
        [string]$Task.Settings.MultipleInstances -eq 'IgnoreNew' -and
        [bool]$Task.Settings.Hidden -and
        $Triggers.Count -eq 2 -and
        $HasLogonTrigger -and
        $HasRecoveryTrigger
    )
    if (-not $TaskPassed) {
        throw "Registered task failed exact-action or least-privilege verification: $($Plan.task_name)"
    }
    $Registered += [ordered]@{
        task_name = $Plan.task_name
        task_path = [string]$Task.TaskPath
        action_count = $Actions.Count
        state = [string]$Task.State
        task_mode = [string]$Plan.task_mode
        recovery_interval_seconds = [int]$Plan.recovery_interval_seconds
        enabled = [bool]$Task.Settings.Enabled
        exact_action_verified = $true
        least_privilege_verified = $true
        dual_trigger_recovery_verified = $true
    }
}

if ($StartNow) {
    foreach ($Plan in $TaskPlans) {
        Start-ScheduledTask -TaskPath '\' -TaskName $Plan.task_name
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
