<#
.SYNOPSIS
  Deploys the checked-out repo to the table PC and restarts the app.

.DESCRIPTION
  Called by .github/workflows/deploy.yml after a merge to main, from the runner's checkout.
  Safe to run by hand too. Layout under -AppDir:
    app\      mirror of the repo (replaced on every deploy)
    .venv\    Python environment
    config\   local settings; never touched by a deploy
    logs\     the web app's log (web.log)
    data\     the database of players and games; never touched by a deploy
    edge-profile\  the screen browser's own Edge profile
    deployed-version.txt   commit that is currently deployed
  If the scheduled task (see install-app-task.ps1) exists, it is restarted, so the app comes back in
  the logged-in user's session. The Edge screen task is left alone: its page reconnects by itself.

.PARAMETER AppDir
  Where the app lives on this PC.
.PARAMETER TaskName
  Scheduled task that runs the app.
#>
param(
    [string]$AppDir = 'C:\apps\office-pool-trainer',
    [string]$TaskName = 'OfficePoolTrainer'
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$AppDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($AppDir)
$repoPrefix = $repo.TrimEnd('\') + '\'
$appPrefix = $AppDir.TrimEnd('\') + '\'
if ($appPrefix.StartsWith($repoPrefix, [StringComparison]::OrdinalIgnoreCase) -or
    $repoPrefix.StartsWith($appPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'The deploy destination and source checkout must be separate directories.'
}
$app = Join-Path $AppDir 'app'
$venv = Join-Path $AppDir '.venv'
$python = Join-Path $venv 'Scripts\python.exe'

function Assert-LastExit([string]$what, [int]$maxOk = 0) {
    if ($LASTEXITCODE -gt $maxOk) { throw "$what failed (exit code $LASTEXITCODE)" }
}

# A warning on the deploy's page in GitHub Actions too, not only in its log. The logs of this public repo are
# public, so a warning never names the PC's settings (camera addresses, network).
function Write-DeployWarning([string]$title, [string]$message) {
    Write-Warning $message
    Write-Host "::warning title=$title::$message"
}

# The setup version in scripts\app-task-version.txt: the last line that is just a number, 0 if there is none.
function Get-SetupVersion([string]$path) {
    if (-not (Test-Path $path)) { return 0 }
    $number = Get-Content $path | Where-Object { $_ -match '^\s*\d+\s*$' } | Select-Object -Last 1
    if ($number) { return [int]$number.Trim() }
    return 0
}

function Wait-AppTask([string]$state) {
    $deadline = (Get-Date).AddSeconds(30)
    do {
        if ((Get-ScheduledTask -TaskName $TaskName).State -eq $state) { return }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    throw "App task did not reach state '$state'."
}

Write-Host "Deploying $repo to $AppDir"
New-Item -ItemType Directory -Force -Path $AppDir, (Join-Path $AppDir 'config') | Out-Null
$version = git -C $repo rev-parse --short HEAD
Assert-LastExit 'read revision'
$versionFile = Join-Path $AppDir 'deployed-version.txt'

# Stage code and dependencies in a sibling directory, so the active Python DLLs stay untouched.
$stage = Join-Path $AppDir (".deploy-" + [guid]::NewGuid().ToString('N'))
$stagedApp = Join-Path $stage 'app'
$stagedVenv = Join-Path $stage '.venv'
$stagedPython = Join-Path $stagedVenv 'Scripts\python.exe'
$previousApp = Join-Path $stage 'previous-app'
$previousVenv = Join-Path $stage 'previous-venv'
$stagedVersion = Join-Path $stage 'version.txt'
$installedApp = $false
$installedVenv = $false
$movedData = $false
$attemptedStart = $false
$keepStage = $false

try {
    New-Item -ItemType Directory -Path $stage | Out-Null
    robocopy $repo $stagedApp /E /NFL /NDL /NJH /NJS /NP /XD .git .github .venv __pycache__ .pytest_cache .ruff_cache .claude tests docs .githooks data /XF .sensitive-patterns AGENTS.md
    Assert-LastExit 'copy' 7

    # Use the installed Python when possible to keep the runtime version stable across releases.
    if (Test-Path -LiteralPath $python) {
        & $python -m venv $stagedVenv
    } else {
        & py -3 -m venv $stagedVenv
    }
    Assert-LastExit 'venv creation'
    & $stagedPython -m pip install --disable-pip-version-check -q -r (Join-Path $stagedApp 'requirements.txt')
    Assert-LastExit 'pip install'
    & $stagedPython (Join-Path $stagedApp 'replay\web.py') --help | Out-Null
    Assert-LastExit 'web app startup check'
    & $stagedPython (Join-Path $stagedApp 'replay\replay.py') --help | Out-Null
    Assert-LastExit 'window app startup check'
    Set-Content -LiteralPath $stagedVersion -Value $version

    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    $restartPrevious = $task -and $task.State -in ('Running', 'Queued')
    try {
        if ($restartPrevious) {
            Stop-ScheduledTask -TaskName $TaskName
            Wait-AppTask 'Ready'
        }
        if (Test-Path -LiteralPath $app) { Move-Item -LiteralPath $app -Destination $previousApp }
        if (Test-Path -LiteralPath $venv) { Move-Item -LiteralPath $venv -Destination $previousVenv }
        Move-Item -LiteralPath $stagedApp -Destination $app
        $installedApp = $true
        Move-Item -LiteralPath $stagedVenv -Destination $venv
        $installedVenv = $true

        # The scheduled task points at the stable app and .venv paths, including on existing installs.
        $legacyData = Join-Path $previousApp 'data'
        if (Test-Path -LiteralPath $legacyData) {
            Move-Item -LiteralPath $legacyData -Destination (Join-Path $app 'data')
            $movedData = $true
        }

        if ($task -and $task.State -ne 'Disabled') {
            $attemptedStart = $true
            Start-ScheduledTask -TaskName $TaskName
            Wait-AppTask 'Running'
            Start-Sleep -Seconds 5
            if ((Get-ScheduledTask -TaskName $TaskName).State -ne 'Running') {
                throw 'App task exited during startup.'
            }
            Write-Host "Restarted task '$TaskName'"
        } elseif (-not $task) {
            Write-DeployWarning 'App task not found' "Scheduled task '$TaskName' not found. Run scripts\install-app-task.ps1 once."
        }
        if (Test-Path -LiteralPath $versionFile) {
            [IO.File]::Replace($stagedVersion, $versionFile, (Join-Path $stage 'previous-version.txt'))
        } else {
            Move-Item -LiteralPath $stagedVersion -Destination $versionFile
        }
    } catch {
        $deploymentError = $_
        try {
            if ($attemptedStart -and (Get-ScheduledTask -TaskName $TaskName).State -in ('Running', 'Queued')) {
                Stop-ScheduledTask -TaskName $TaskName
                Wait-AppTask 'Ready'
            }
            if ($movedData) { Move-Item -LiteralPath (Join-Path $app 'data') -Destination $legacyData }
            if ($installedVenv) { Move-Item -LiteralPath $venv -Destination $stagedVenv }
            if ($installedApp) { Move-Item -LiteralPath $app -Destination $stagedApp }
            if (Test-Path -LiteralPath $previousApp) { Move-Item -LiteralPath $previousApp -Destination $app }
            if (Test-Path -LiteralPath $previousVenv) { Move-Item -LiteralPath $previousVenv -Destination $venv }
            if ($restartPrevious -and (Get-ScheduledTask -TaskName $TaskName).State -ne 'Running') {
                Start-ScheduledTask -TaskName $TaskName
                Wait-AppTask 'Running'
            }
        } catch {
            $keepStage = $true
            Write-DeployWarning 'Rollback failed' 'The staged files were kept for manual recovery on the table PC.'
            throw
        }
        throw $deploymentError
    }
} finally {
    if (-not $keepStage -and (Test-Path -LiteralPath $stage)) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction Continue
    }
}

# A deploy restarts the task but never sets it up again. When install-app-task.ps1 sets up more than it did
# when it last ran here (for example phones reaching the remote), say so until someone runs it again.
$wanted = Get-SetupVersion (Join-Path $repo 'scripts\app-task-version.txt')
$done = Get-SetupVersion (Join-Path $AppDir 'config\app-task-version.txt')
if ($task -and $done -lt $wanted) {
    Write-DeployWarning 'Table PC setup is out of date' ("The app task was set up by an older install-app-task.ps1 " +
        "(setup $done, this version needs $wanted). Run scripts\install-app-task.ps1 again in an administrator " +
        'PowerShell, with the same options as before. See docs/deployment.md.')
}
Write-Host "Deployed $version"
