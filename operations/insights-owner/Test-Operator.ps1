#Requires -Version 5.1
# Entirely in memory. No ScheduledTasks cmdlet is loaded or called by this test.
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'Manage-Insights.ps1')
$script:db=@{}
$script:events=@()
$script:failure=''
$plans=@(Get-InsightsPlans 'mock-pythonw.exe')

function Get-ScheduledTask {
    [CmdletBinding()]param($TaskName,$TaskPath)
    if ($TaskName) {return $script:db[$TaskName]}
    return $script:db.Values
}
function Register-ScheduledTask {
    [CmdletBinding()]param($TaskPath,$TaskName,$InputObject)
    if ($script:db.ContainsKey($TaskName)) { throw 'duplicate' }
    if ($script:failure -eq 'register' -and $TaskName -eq $weeklyName) { throw 'simulated-register' }
    $script:events+='stage'
    $script:db[$TaskName]=$InputObject
    return $InputObject
}
function Enable-ScheduledTask {
    [CmdletBinding()]param($InputObject)
    if ($script:db.Count -ne 2) { throw 'partial-enable' }
    if ($script:failure -eq 'enable' -and $InputObject.TaskName -eq $weeklyName) { throw 'simulated-enable' }
    $script:events+='enable'
    $InputObject.Settings.Enabled=$true
    $InputObject.State='Ready'
}
function Disable-ScheduledTask {
    [CmdletBinding()]param($InputObject)
    $script:events+='disable'
    $InputObject.Settings.Enabled=$false
    $InputObject.State='Disabled'
}
function Unregister-ScheduledTask {
    [CmdletBinding(SupportsShouldProcess)]param($InputObject)
    if ($InputObject.Settings.Enabled) { throw 'remove-before-disable' }
    $script:events+='remove'
    $script:db.Remove($InputObject.TaskName)
}
function Get-ScheduledTaskInfo {
    [CmdletBinding()]param($InputObject)
    $at=[datetimeoffset]::Parse($InputObject.Triggers[0].StartBoundary).LocalDateTime
    if ($script:failure -eq 'time') { $at=$at.AddMinutes(1) }
    return [pscustomobject]@{NextRunTime=$at;LastRunTime=$null;LastTaskResult=267011}
}
foreach ($name in 'Get-ScheduledTask','Register-ScheduledTask','Enable-ScheduledTask','Disable-ScheduledTask','Unregister-ScheduledTask','Get-ScheduledTaskInfo') {
    Assert-InsightsSetting ((Get-Command $name).CommandType -eq 'Function') 'mock-isolation'
}

function New-SimulatedPair {
    $definitions=@{}
    foreach($p in $plans) {
        $start=[datetime]::Today.Add([timespan]::Parse($p.Time))
        if($start -le (Get-Date).AddMinutes(1)){ $start=$start.AddDays(1) }
        $class='MSFT_TaskDailyTrigger'
        if($p.Phase -eq 'weekly'){
            $class='MSFT_TaskWeeklyTrigger'
            while($start.DayOfWeek -ne [DayOfWeek]::Tuesday){$start=$start.AddDays(1)}
        }
        $trigger=[pscustomobject]@{
            Enabled=$true;EndBoundary=$null;Repetition=$null;RandomDelay=$null
            StartBoundary=$start.ToString('yyyy-MM-ddTHH:mm:ss');CimClass=@{CimClassName=$class}
            DaysInterval=1;WeeksInterval=1;DaysOfWeek=4
        }
        $definitions[$p.Name]=[pscustomobject]@{
            TaskName=$p.Name;TaskPath='\';Description=$description;State='Disabled'
            Principal=@{LogonType='Interactive';RunLevel='Limited';UserId=$account.Name}
            Actions=@([pscustomobject]@{Arguments=$p.Arguments;Execute=$p.Program;WorkingDirectory=$kit})
            Triggers=@($trigger)
            Settings=@{Enabled=$false;MultipleInstances='IgnoreNew';ExecutionTimeLimit='PT5M'
                       StartWhenAvailable=$false;WakeToRun=$false;RestartCount=0
                       DisallowStartIfOnBatteries=$false;StopIfGoingOnBatteries=$false
                       RunOnlyIfIdle=$false;RunOnlyIfNetworkAvailable=$false}
        }
    }
    return $definitions
}

function Invoke-Simulation {
    $known=Get-InsightsPair $plans
    Install-InsightsPair $plans $known (New-SimulatedPair)
}
function Test-SimulatedRejection([string]$Pattern) {
    try { Invoke-Simulation } catch {
        if ($_.Exception.Message -notmatch $Pattern) {throw}
        return
    }
    throw 'expected-failure'
}
foreach ($fail in 'register','enable','time') {
    $script:failure=$fail
    Test-SimulatedRejection 'simulated-register|simulated-enable|next-run'
    Assert-InsightsSetting ($script:db.Count -eq 0) 'failed-recovery'
}
$script:failure=''
$script:events=@()
Invoke-Simulation
Invoke-Simulation
Assert-InsightsSetting (($script:events -join ',') -eq 'stage,stage,enable,enable') 'order-or-duplicate'
$first=$script:db[$dailyName]
$second=$script:db[$weeklyName]
$script:db.Remove($weeklyName)
$script:failure='enable'
Test-SimulatedRejection 'simulated-enable'
Assert-InsightsSetting ($script:db.Count -eq 1 -and $first.Settings.Enabled) 'preexisting'
$first.Settings.Enabled=$false
$first.State='Disabled'
Test-SimulatedRejection 'simulated-enable'
Assert-InsightsSetting ($script:db.Count -eq 1 -and !$first.Settings.Enabled) 'restored-disabled'
$script:failure=''
$first.Actions[0].Arguments='unrelated'
Test-SimulatedRejection 'INSIGHTS_STOP action'
$script:db=@{foreign=[pscustomobject]@{TaskName='foreign';Actions=$second.Actions}}
Test-SimulatedRejection 'other-registration'
$script:db=New-SimulatedPair
$script:db[$weeklyName].Principal.RunLevel='Highest'
Test-SimulatedRejection 'identity-or-shape'
$script:db=New-SimulatedPair
$script:db[$dailyName].Settings.StartWhenAvailable=$true
Test-SimulatedRejection 'INSIGHTS_STOP settings'
$script:db=New-SimulatedPair
$script:db[$weeklyName].Triggers[0].DaysOfWeek=2
Test-SimulatedRejection 'weekly-trigger'
Write-Output 'SIMULATION_OK'
