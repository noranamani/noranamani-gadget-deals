#Requires -Version 5.1
# Manual operator tool. Check is read-only. Nothing is scheduled by opening this file.
[CmdletBinding()]
param([ValidateSet('Check','Install','Status','Disable','Remove')][string]$Mode='Check')
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$kit = Join-Path (Split-Path -Parent $PSScriptRoot) 'f2311a0'
$worker = Join-Path $PSScriptRoot 'review_clock.py'
$runtime = Join-Path $PSScriptRoot 'runtime.json'
$description = 'Noranamani Insights f2311a0 / private review only / v1'
$account = [Security.Principal.WindowsIdentity]::GetCurrent()
$dailyName = 'Noranamani-GadgetInsights-Daily-1212'
$weeklyName = 'Noranamani-GadgetInsights-Tuesday-1312'

function Assert-InsightsSetting([bool]$Match,[string]$Code) {
    if (!$Match) { throw "INSIGHTS_STOP $Code" }
}

function Test-InsightsOwner([string]$PrincipalId) {
    if ($PrincipalId -eq $account.User.Value -or $PrincipalId -ieq $account.Name) { return $true }
    try {
        return [Security.Principal.NTAccount]::new($PrincipalId).Translate([Security.Principal.SecurityIdentifier]).Value -eq $account.User.Value
    } catch { return $false }
}

function Read-InsightsRuntime {
    Assert-InsightsSetting ($PSScriptRoot -match '^D:\\' -and $PSScriptRoot -notmatch '["\r\n]') 'location'
    foreach ($path in @($runtime,$worker,$PSScriptRoot,$kit)) {
        $item = Get-Item -LiteralPath $path -Force
        Assert-InsightsSetting (!(($item.Attributes) -band [IO.FileAttributes]::ReparsePoint)) 'linked-path'
    }
    $r = Get-Content -Raw -Encoding UTF8 -LiteralPath $runtime | ConvertFrom-Json
    Assert-InsightsSetting ($r.version -eq 1 -and $r.worker -ceq (Get-FileHash -LiteralPath $worker).Hash) 'runner-hash'
    foreach ($part in 'python','pythonw') {
        $file = $r.$part.path
        Assert-InsightsSetting ([IO.Path]::IsPathRooted($file) -and $file -match '^[A-Za-z]:\\' -and
            [IO.Path]::GetFileName($file) -ieq ($part + '.exe') -and
            $r.$part.sha256 -ceq (Get-FileHash -LiteralPath $file).Hash) 'python-changed'
    }
    Assert-InsightsSetting ((Split-Path -Parent $r.python.path) -eq (Split-Path -Parent $r.pythonw.path)) 'runtime-pair'
    return $r
}

function Get-InsightsPlans([string]$Program) {
    foreach ($item in 'daily','weekly') {
        $daily = $item -eq 'daily'
        [pscustomobject]@{
            Name = $(if ($daily) {$dailyName} else {$weeklyName})
            Phase = $item
            Time = $(if ($daily) {'12:12'} else {'13:12'})
            Program = $Program
            Arguments = '-I -B -S -X utf8 "' + $worker + '" run ' + $item
        }
    }
}

function Get-InsightsPair($Plans,[switch]$OnlyNamed) {
    $known = @{}
    foreach ($task in @(Get-ScheduledTask -ErrorAction Stop)) {
        if ($task.TaskName -in @($dailyName,$weeklyName)) {
            Assert-InsightsSetting ($task.TaskPath -eq '\' -and !$known.ContainsKey($task.TaskName)) 'name-conflict'
            $known[$task.TaskName] = $task
        } elseif (!$OnlyNamed) {
            foreach ($a in @($task.Actions)) {
                $text = @($task.TaskName)
                foreach ($field in @('Execute','WorkingDirectory','Arguments')) {
                    if ($null -ne $a -and $a.PSObject.Properties[$field]) { $text += [string]$a.$field }
                }
                Assert-InsightsSetting (($text -join ' ') -notmatch 'gadget[-_ ]?insights|gadget[-_ ]?review|review_clock\.py|insights[" ]+\s*cycle\b') 'other-registration'
            }
        }
    }
    foreach ($p in $Plans) {
        if ($known.ContainsKey($p.Name)) { Assert-InsightsTask $known[$p.Name] $p }
    }
    return $known
}

function Assert-InsightsTask($Task,$Plan) {
    Assert-InsightsSetting ($Task.TaskName -ceq $Plan.Name -and $Task.TaskPath -eq '\' -and
        $Task.Description -ceq $description -and @($Task.Actions).Count -eq 1 -and
        @($Task.Triggers).Count -eq 1 -and (Test-InsightsOwner $Task.Principal.UserId) -and
        [string]$Task.Principal.LogonType -eq 'Interactive' -and
        [string]$Task.Principal.RunLevel -eq 'Limited') 'identity-or-shape'
    $a = @($Task.Actions)[0]
    $t = @($Task.Triggers)[0]
    $s = $Task.Settings
    Assert-InsightsSetting ($a.Execute -ieq $Plan.Program -and $a.WorkingDirectory -ieq $kit -and
        $a.Arguments -ceq $Plan.Arguments) 'action'
    Assert-InsightsSetting ($t.Enabled -and !$t.EndBoundary -and (!$t.Repetition -or !$t.Repetition.Interval) -and
        $t.StartBoundary -match '^\d{4}-\d{2}-\d{2}T\d\d:\d\d:00(?:\.0+)?(?:Z|\+09:00)?$' -and
        [datetimeoffset]::Parse($t.StartBoundary,[cultureinfo]::InvariantCulture).LocalDateTime.ToString('HH:mm') -eq $Plan.Time -and
        (!$t.RandomDelay -or $t.RandomDelay -eq 'PT0S')) 'time'
    if ($Plan.Phase -eq 'daily') {
        Assert-InsightsSetting ($t.CimClass.CimClassName -eq 'MSFT_TaskDailyTrigger' -and
            $t.DaysInterval -eq 1) 'daily-trigger'
    } else {
        Assert-InsightsSetting ($t.CimClass.CimClassName -eq 'MSFT_TaskWeeklyTrigger' -and
            [datetimeoffset]::Parse($t.StartBoundary,[cultureinfo]::InvariantCulture).LocalDateTime.DayOfWeek -eq [DayOfWeek]::Tuesday -and
            $t.WeeksInterval -eq 1 -and [int]$t.DaysOfWeek -eq 4) 'weekly-trigger'
    }
    Assert-InsightsSetting ([string]$s.MultipleInstances -eq 'IgnoreNew' -and
        !$s.DisallowStartIfOnBatteries -and !$s.StopIfGoingOnBatteries -and
        !$s.StartWhenAvailable -and !$s.WakeToRun -and !$s.RestartCount -and
        !$s.RunOnlyIfIdle -and !$s.RunOnlyIfNetworkAvailable -and
        [Xml.XmlConvert]::ToTimeSpan($s.ExecutionTimeLimit).TotalSeconds -eq 300) 'settings'
}

function New-InsightsDefinition($Plan) {
    $at = [datetime]::Today.Add([timespan]::ParseExact($Plan.Time,'hh\:mm',[cultureinfo]::InvariantCulture))
    if ($at -le (Get-Date).AddMinutes(2)) { $at = $at.AddDays(1) }
    if ($Plan.Phase -eq 'daily') {
        $trigger = New-ScheduledTaskTrigger -Daily -DaysInterval 1 -At $at
    } else {
        while ($at.DayOfWeek -ne [DayOfWeek]::Tuesday) { $at = $at.AddDays(1) }
        $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Tuesday -WeeksInterval 1 -At $at
    }
    $action = New-ScheduledTaskAction -Execute $Plan.Program -WorkingDirectory $kit -Argument $Plan.Arguments
    $settings = New-ScheduledTaskSettingsSet -Disable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId $account.Name -LogonType Interactive -RunLevel Limited
    $def = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description $description
    Assert-InsightsSetting (!$def.Settings.Enabled) 'must-stage-disabled'
    return $def
}

function Test-InsightsRuntime($Runtime) {
    Assert-InsightsSetting ([TimeZoneInfo]::Local.Id -eq 'Tokyo Standard Time') 'timezone'
    Assert-InsightsSetting ((Get-Service -Name Schedule).Status -eq 'Running') 'scheduler-service'
    Push-Location -LiteralPath $kit
    try {
        foreach ($phase in 'daily','weekly') {
            $result = & $Runtime.python.path -I -B -S -X utf8 $worker check $phase
            $rc = $LASTEXITCODE
            Assert-InsightsSetting ($rc -in @(0,2) -and $null -ne $result) 'runtime-check'
            $obj = $result | ConvertFrom-Json
            Assert-InsightsSetting ($obj.mode -ceq 'check' -and $obj.phase -ceq $phase -and
                ($phase -eq 'daily' -or ($obj.site -eq 'ok' -and $obj.proof -in @('ok','review') -and $obj.topics -eq 'ready' -and
                    $obj.review.queue -gt 0)) -and $obj.published -eq 0) 'check-result'
            Write-Host $result
        }
    } finally { Pop-Location }
}

function Show-InsightsTasks($Plans,$Known,[bool]$Ensure) {
    foreach ($p in $Plans) {
        if (!$Known.ContainsKey($p.Name)) {
            Assert-InsightsSetting (!$Ensure) 'not-installed'
            Write-Host "$($p.Name) NotRegistered"
            continue
        }
        $task = $Known[$p.Name]
        $info = Get-ScheduledTaskInfo -InputObject $task
        $at = $info.NextRunTime
        if ($Ensure) {
            $current = Get-Date
            $days = if ($p.Phase -eq 'daily') {1} else {7}
            Assert-InsightsSetting ($task.Settings.Enabled -and $task.State -in @('Ready','Running') -and
                $at -gt $current -and $at -lt $current.AddDays($days).AddMinutes(3) -and
                $at.ToString('HH:mm:ss') -eq ($p.Time + ':00') -and
                ($days -eq 1 -or $at.DayOfWeek -eq [DayOfWeek]::Tuesday)) 'next-run'
        }
        $next = if ($task.Settings.Enabled -and $at -and $at.Year -ge 2000) { $at.ToString('yyyy-MM-dd HH:mm') } else { '-' }
        $last = if ($info.LastRunTime -and $info.LastRunTime.Year -ge 2000) { $info.LastRunTime.ToString('yyyy-MM-dd HH:mm') } else { '-' }
        Write-Host "$($p.Name) state=$($task.State) next=$next last=$last code=$($info.LastTaskResult)"
    }
}

function Install-InsightsPair($Plans,$Known,$Definitions) {
    $created = @()
    $changed = @()
    try {
        foreach ($p in $Plans) {
            if (!$Known.ContainsKey($p.Name)) {
                # Register without Force. Never replace an existing definition or run on demand.
                $registered = Register-ScheduledTask -TaskPath '\' -TaskName $p.Name -InputObject $Definitions[$p.Name] -ErrorAction Stop
                $created += $p.Name
                Assert-InsightsTask $registered $p
                Assert-InsightsSetting (!$registered.Settings.Enabled) 'staging'
            }
        }
        $pair = Get-InsightsPair $Plans
        Assert-InsightsSetting ($pair.Count -eq 2) 'staged-pair'
        foreach ($p in $Plans) {
            $task = $pair[$p.Name]
            Assert-InsightsSetting ($null -ne $task) 'staged-pair'
            if (!$task.Settings.Enabled) {
                $changed += $p.Name
                Enable-ScheduledTask -InputObject $task -ErrorAction Stop | Out-Null
            }
        }
        $pair = Get-InsightsPair $Plans
        Show-InsightsTasks $Plans $pair $true
        Write-Host 'PAIR_READY (enabled only, execution not asserted)'
    } catch {
        $original = $_
        # Leave previously enabled tasks alone. Only undo our own changes on a verified match.
        foreach ($p in $Plans) {
            if ($p.Name -notin ($created + $changed)) { continue }
            try {
                $task = Get-ScheduledTask -TaskPath '\' -TaskName $p.Name -ErrorAction Stop
                Assert-InsightsTask $task $p
                if ($task.Settings.Enabled) { Disable-ScheduledTask -InputObject $task -ErrorAction Stop | Out-Null }
                if ($p.Name -in $created -and $task.State -ne 'Running') {
                    Unregister-ScheduledTask -InputObject $task -Confirm:$false -ErrorAction Stop
                }
            } catch { Write-Warning "Rollback requires inspection: $($p.Name)" }
        }
        throw $original
    }
}

function Invoke-InsightsManagement([string]$Operation) {
    if ($Operation -in @('Install','Check')) {
        $rt = Read-InsightsRuntime
        Test-InsightsRuntime $rt
    } else {
        # Status and revocation do not execute a possibly updated interpreter.
        $rt = Get-Content -Raw -Encoding UTF8 -LiteralPath $runtime | ConvertFrom-Json
    }
    $plans = @(Get-InsightsPlans $rt.pythonw.path)
    $known = Get-InsightsPair $plans -OnlyNamed:($Operation -notin @('Install','Check'))
    if ($Operation -eq 'Status') { Show-InsightsTasks $plans $known $false; return }
    if ($Operation -in @('Disable','Remove')) {
        foreach ($task in $known.Values) {
            Assert-InsightsSetting ($task.State -in @('Ready','Disabled')) 'busy-or-unknown'
        }
        foreach ($p in $plans) {
            if (!$known.ContainsKey($p.Name)) { continue }
            $task = $known[$p.Name]
            if ($task.Settings.Enabled) { Disable-ScheduledTask -InputObject $task | Out-Null }
            if ($Operation -eq 'Remove') {
                $fresh = Get-ScheduledTask -TaskPath '\' -TaskName $p.Name
                Assert-InsightsTask $fresh $p
                Assert-InsightsSetting (!$fresh.Settings.Enabled -and $fresh.State -eq 'Disabled') 'disable-first'
                Unregister-ScheduledTask -InputObject $fresh -Confirm:$false
            }
        }
        $after = Get-InsightsPair $plans -OnlyNamed
        Assert-InsightsSetting (($Operation -eq 'Remove' -and $after.Count -eq 0) -or
            ($Operation -eq 'Disable' -and @($after.Values | Where-Object { $_.Settings.Enabled }).Count -eq 0)) 'recheck'
        Show-InsightsTasks $plans $after $false
        return
    }
    $definitions = @{}
    foreach ($p in $plans) {
        $def = New-InsightsDefinition $p
        $definitions[$p.Name] = $def
        $shape = [pscustomobject]@{
            TaskName=$p.Name; TaskPath='\'; Actions=$def.Actions; Triggers=$def.Triggers
            Description=$def.Description; Settings=$def.Settings; Principal=$def.Principal
        }
        Assert-InsightsTask $shape $p
        $start = [datetimeoffset]::Parse($def.Triggers[0].StartBoundary,[cultureinfo]::InvariantCulture).LocalDateTime
        Write-Host "$($p.Name) plan=$($start.ToString('yyyy-MM-dd HH:mm')) JST Interactive Limited"
    }
    if ($Operation -eq 'Check') {
        Show-InsightsTasks $plans $known $false
        Write-Host 'CHECK_OK (no changes)'
        return
    }
    Assert-InsightsSetting ($Operation -eq 'Install') 'operation'
    Install-InsightsPair $plans $known $definitions
}

if ($MyInvocation.InvocationName -ne '.') {
    $lock = $null
    try {
        if ($Mode -notin @('Check','Status')) {
            $lock = [IO.File]::Open((Join-Path $PSScriptRoot 'operator.lock'),'OpenOrCreate','ReadWrite','None')
        }
        Invoke-InsightsManagement $Mode
    } finally {
        if ($null -ne $lock) { $lock.Dispose() }
    }
}
