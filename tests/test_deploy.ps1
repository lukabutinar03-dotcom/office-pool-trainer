# Run on Windows with Python and robocopy. Scheduled task calls use a stub.
$ErrorActionPreference = 'Stop'
$root = Join-Path ([IO.Path]::GetTempPath()) ("pool-deploy-test-" + [guid]::NewGuid().ToString('N'))
$repo = Join-Path $root 'checkout'
$appDir = Join-Path $root 'installed'
$deployedFile = Join-Path $appDir 'app\release.txt'
$versionFile = Join-Path $appDir 'deployed-version.txt'
$dataFile = Join-Path $appDir 'app\data\scores.txt'
$deploy = Join-Path $repo 'scripts\deploy.ps1'

$taskState = @{ State = 'Running'; Stops = 0; Starts = 0; FailStart = $false }

function git { $global:LASTEXITCODE = 0; 'new-rev' }
function Get-ScheduledTask { @{ State = $taskState.State } }
function Stop-ScheduledTask { $taskState.State = 'Ready'; $taskState.Stops++ }
function Start-ScheduledTask {
    $taskState.Starts++
    if ($taskState.Starts -eq 1 -and $taskState.FailStart) { throw 'simulated task start failure' }
    $taskState.State = 'Running'
}
function Start-Sleep {}

function Assert-Equal($actual, $expected) {
    if ($actual -ne $expected) { throw "Expected '$expected', got '$actual'." }
}

function Invoke-DeployFailure([string]$message) {
    try { & $deploy -AppDir $appDir } catch {
        if ($_ -notlike "*$message*") { throw }
        return
    }
    throw "Expected deployment to fail with '$message'."
}

try {
    New-Item -ItemType Directory -Force -Path (Join-Path $repo 'scripts'), (Join-Path $repo 'replay'), (Join-Path $appDir 'app\data') | Out-Null
    Copy-Item (Join-Path $PSScriptRoot '..\scripts\deploy.ps1') $deploy
    Set-Content $deployedFile 'old'
    Set-Content $versionFile 'old-rev'
    Set-Content $dataFile 'score'
    Set-Content (Join-Path $repo 'release.txt') 'new'
    Set-Content (Join-Path $repo 'requirements.txt') '# No packages needed for this fixture'
    Set-Content (Join-Path $repo 'replay\replay.py') '# OK'
    Set-Content (Join-Path $repo 'replay\web.py') 'raise SystemExit(4)'
    py -3 -m venv --without-pip (Join-Path $appDir '.venv')
    Assert-Equal $LASTEXITCODE 0
    $taskState.State = 'Running'
    $taskState.Stops = 0
    $taskState.Starts = 0
    $taskState.FailStart = $false

    Invoke-DeployFailure 'web app startup check failed'
    Assert-Equal $taskState.Stops 0
    Assert-Equal (Get-Content $deployedFile) 'old'
    Assert-Equal (Get-Content $versionFile) 'old-rev'

    Set-Content (Join-Path $repo 'replay\web.py') '# OK'
    $taskState.FailStart = $true
    Invoke-DeployFailure 'simulated task start failure'
    Assert-Equal $taskState.Stops 1
    Assert-Equal $taskState.Starts 2
    Assert-Equal $taskState.State 'Running'
    Assert-Equal (Get-Content $deployedFile) 'old'
    Assert-Equal (Get-Content $versionFile) 'old-rev'
    Assert-Equal (Get-Content $dataFile) 'score'

    $taskState.FailStart = $false
    & $deploy -AppDir $appDir
    Assert-Equal $taskState.State 'Running'
    Assert-Equal (Get-Content $deployedFile) 'new'
    Assert-Equal (Get-Content $versionFile) 'new-rev'
    Assert-Equal (Get-Content $dataFile) 'score'
    & (Join-Path $appDir '.venv\Scripts\python.exe') -m pip --version | Out-Null
    Assert-Equal $LASTEXITCODE 0
    Write-Host 'Deployment checks passed'
} finally {
    # The test creates a unique child of the system temp directory.
    if ((Test-Path -LiteralPath $root) -and (Split-Path -Leaf $root) -match '^pool-deploy-test-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $root -Recurse -Force
    }
}
