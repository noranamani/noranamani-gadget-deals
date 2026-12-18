# Run in the operating user's interactive PowerShell after the reviewed switch.
# Default: eligibility only. This script never deploys code or runs the pipeline.
[CmdletBinding()]
param([switch]$Authorize)

$ErrorActionPreference = 'Stop'
$production = Join-Path $env:USERPROFILE 'GadgetPipeline\windows-production'
$manifest = Join-Path $production 'code-source.json'
$proof = Join-Path $production 'state\affiliate-proof.json'
$python = 'C:\Python312\python.exe'
$pin = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
$sha = $pin.sourceCommit
if ($sha -cnotmatch '^[a-f0-9]{40}$') { throw 'INVALID_CODE_PIN' }
$folder = Join-Path $production "code\$sha\scripts"
$tool = Join-Path $folder 'windows_credentials.py'
$driver = Join-Path $folder 'run_windows_daily.py'

foreach ($file in @('affiliate_continuity.py', 'windows_credentials.py', 'pipeline_common.py',
                     'collection_pipeline.py', 'publication_pipeline.py', 'run_windows_daily.py',
                     'run_windows_update.py')) {
    $target = Join-Path $folder $file
    $digest = $pin.filesSha256.PSObject.Properties[$file]
    if (!$digest -or !(Test-Path -LiteralPath $target -PathType Leaf) -or
        $digest.Value -ne (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash) {
        throw 'REVIEWED_V3_INSTALLATION_REQUIRED'
    }
}
$config = Get-Content -LiteralPath (Join-Path $production 'pipeline-local.json') -Raw -Encoding UTF8 |
    ConvertFrom-Json
if ($config.affiliate_proof -ne $proof -or $config.enabled -ne $true) { throw 'CONFIG_MISMATCH' }
foreach ($name in 'Noranamani-GadgetDeals-Windows-0610','Noranamani-GadgetDeals-Windows-Recovery') {
    $task = Get-ScheduledTask -TaskName $name
    if ($task.State -ne 'Ready' -or $task.Actions.Count -ne 1 -or
        $task.Actions[0].Execute -ne $python -or
        $task.Actions[0].Arguments.IndexOf($driver, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
        throw 'TASK_PIN_MISMATCH_OR_BUSY'
    }
}

& $python -E -s -B -X utf8 $tool --check-maintenance-20261215 $proof
if ($LASTEXITCODE -ne 0) { throw 'PREFLIGHT_STOPPED' }
if (!$Authorize) {
    Write-Output 'CHECK_ONLY_NO_APPROVAL'
    return
}
& $python -E -s -B -X utf8 $tool --authorize-maintenance-20261215 $proof
if ($LASTEXITCODE -ne 0) { throw 'CONSENT_STOPPED_CHECK_STATE_BEFORE_ANY_RETRY' }
& $python -E -s -B -X utf8 $tool --check-affiliate-proof $proof
if ($LASTEXITCODE -ne 0) { throw 'VERIFICATION_STOPPED_DO_NOT_REISSUE' }
