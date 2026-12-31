<#
.SYNOPSIS
    Deploys the engine on a Windows host where it runs as an NSSM service - one file, nothing to paste.

.DESCRIPTION
    The sequence of engineering_rules.md ("Versioning & releases"), with a check after every step:

      1. check out the branch from origin; pull the private layer and the mascot set when they are there
         (fast-forward only);
      2. read the service's environment from NSSM into this process (DATABASE_URL, OPENAI_API_KEY, ...);
      3. load the whole configuration with the engine itself - app config, pipelines, source sets,
         briefings, and the character card and pictures of every briefing with a persona - while the
         running engine is untouched, so a broken overlay or a missing mascot set stops the deploy here;
      4. wait for the minute after a ten-minute tick (:x1, never :01 - the hourly tick), so the restart
         never lands on a pass;
      5. stop the service, install the requirements, migrate, start;
      6. wait until the engine answers on its port and print the build it reports.

    A failed step stops the script, and nothing after it runs. Nothing opens a pager, an editor or a prompt:
    git runs without a pager and pip without input. The environment is read into this process only and is
    never printed - only the names of its variables are.

    Windows PowerShell 5.1 reads a script file without a byte-order mark as ANSI, so this file is ASCII only.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\deploy_service.ps1

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\deploy_service.ps1 -CheckOnly
    Steps 1-3 only: pull and check the configuration, stop nothing.
#>
param(
    [string]$Branch = 'dev-v1-0-0',
    [string]$Service = 'FiniexRAGEngine',
    [string]$Nssm = 'C:\nssm\nssm.exe',
    [int]$Port = 8100,
    [switch]$Now,
    [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'

function Find-Root {
    # The engine checkout: the current folder or one above it, else the script's own folder or one above
    # it - so the file works from scripts\windows\ and as a copy anywhere inside the checkout.
    foreach ($start in @((Get-Location).Path, $PSScriptRoot)) {
        $dir = $start
        while ($dir) {
            if ((Test-Path (Join-Path $dir '.git')) -and (Test-Path (Join-Path $dir 'finiexragengine'))) { return $dir }
            $dir = Split-Path -Parent $dir
        }
    }
    throw 'not inside the engine checkout - run it from the FiniexRAGEngine folder'
}

$Root = Find-Root
Set-Location $Root
$Python = Join-Path $Root '.venv\Scripts\python.exe'
# Nothing in this run may stop for input.
$env:GIT_PAGER = 'cat'
$env:GIT_TERMINAL_PROMPT = '0'
$env:GIT_MERGE_AUTOEDIT = 'no'
$env:PIP_NO_INPUT = '1'

function Write-Step([string]$Text) {
    Write-Host ''
    Write-Host ('== ' + $Text) -ForegroundColor Cyan
}

function Assert-Exit([string]$What) {
    # $ErrorActionPreference does not cover a native program's exit code in Windows PowerShell.
    if ($LASTEXITCODE -ne 0) { throw ($What + ' failed (exit ' + $LASTEXITCODE + ') - nothing after this step ran') }
}

function Get-Local([string]$Path) {
    # The engine's own answer on this host. Any HTTP status counts as "it answers" - only a refused or
    # timed-out connection means the process is not listening yet.
    try {
        return Invoke-RestMethod -UseBasicParsing -TimeoutSec 5 -Uri ('http://127.0.0.1:' + $Port + $Path)
    } catch {
        if ($_.Exception.Response) { return ('HTTP ' + [int]$_.Exception.Response.StatusCode) }
        return $null
    }
}

# --- 1 ---------------------------------------------------------------------------------------------
Write-Step ('1  code: ' + $Branch)
git --no-pager fetch -q origin
Assert-Exit 'git fetch'
git --no-pager checkout -q -B $Branch ('origin/' + $Branch)
Assert-Exit 'git checkout'
Write-Host ('engine   ' + (git --no-pager log -1 --format='%h  %s'))
if (Test-Path (Join-Path $Root 'configs_private\.git')) {
    git -C configs_private --no-pager pull -q --ff-only
    Assert-Exit 'git pull (configs_private)'
    Write-Host ('private  ' + (git -C configs_private --no-pager log -1 --format='%h  %s'))
} else {
    Write-Host 'private  (no private layer on this machine)'
}
# The mascot set: its own repository, cloned into assets\mascot once (running_as_a_service.md).
if (Test-Path (Join-Path $Root 'assets\mascot\.git')) {
    git -C assets\mascot --no-pager pull -q --ff-only
    Assert-Exit 'git pull (assets\mascot)'
    Write-Host ('mascot   ' + (git -C assets\mascot --no-pager log -1 --format='%h  %s'))
} else {
    Write-Host 'mascot   (no mascot set on this machine)'
}

# --- 2 ---------------------------------------------------------------------------------------------
Write-Step '2  the service environment (this process only)'
$lines = & $Nssm get $Service AppEnvironmentExtra
Assert-Exit 'nssm get'
$names = @()
foreach ($line in $lines) {
    # nssm writes UTF-16: as read here, every character carries a NUL, and the first line may carry the
    # byte-order mark - hence no anchor before the name.
    $clean = ([string]$line -replace "`0", '').Trim()
    if ($clean -match '([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        Set-Item -Path ('env:' + $Matches[1]) -Value $Matches[2]
        $names += $Matches[1]
    }
}
if (-not $env:DATABASE_URL) { throw ('DATABASE_URL is not in the environment of ' + $Service + ' (nssm AppEnvironmentExtra)') }
Write-Host ('read: ' + ($names -join ', '))

# --- 3 ---------------------------------------------------------------------------------------------
Write-Step '3  the configuration, loaded by the engine (the running engine is untouched)'
$check = Join-Path $env:TEMP 'finiex_config_check.py'
@'
from finiexragengine.configuration.app_config_manager import AppConfigManager
from finiexragengine.core.digest.mail_sender import resolve_account
from finiexragengine.core.digest.mascot import cast_problems

manager = AppConfigManager()
config = manager.get_config()
pipelines = manager.build_pipeline_registry().list_pipelines()
source_sets = manager.build_source_set_registry().list_sets()
briefings = manager.build_briefing_registry().list_briefings()
account = resolve_account(config.outbound_mail, config.mail.mailboxes)
print('config OK | %d pipelines | %d source sets | outbound mail %s'
      % (len(pipelines), len(source_sets), 'configured' if account else 'off'))
missing = []
for item in briefings:
    print('  briefing %s: %s | %d recipient(s) | %s %02d:%02d %s'
          % (item.briefing_id, 'ON' if item.enabled else 'off', len(item.recipients),
             ','.join(item.weekdays), item.hour, item.minute, item.timezone))
    # A persona's cards and pictures come from the mascot set - the second correspondent's too: without them the
    # briefing would not be scheduled. The same check the assembly runs.
    if item.enabled:
        missing += ['briefing %s: %s' % (item.briefing_id, problem) for problem in cast_problems(item.persona)]
if missing:
    print('the mascot set is missing or incomplete - clone or pull it into assets\\mascot (running_as_a_service.md):')
    for line in missing:
        print('  ' + line)
    raise SystemExit(1)
'@ | Set-Content -Path $check -Encoding ascii
$env:PYTHONPATH = $Root
& $Python $check
$code = $LASTEXITCODE
Remove-Item $check -ErrorAction SilentlyContinue
if ($code -ne 0) { throw 'the configuration does not load - fix it first; the running engine was not touched' }

if ($CheckOnly) {
    Write-Host ''
    Write-Host 'check only - nothing stopped.'
    exit 0
}

# --- 4 ---------------------------------------------------------------------------------------------
if (-not $Now) {
    $clock = Get-Date
    $slot = $clock.Date.AddHours($clock.Hour).AddMinutes([math]::Floor($clock.Minute / 10) * 10 + 1)
    while ($slot -le $clock.AddSeconds(5) -or $slot.Minute -eq 1) { $slot = $slot.AddMinutes(10) }
    Write-Step ('4  waiting until ' + $slot.ToString('HH:mm') + ' (Ctrl+C aborts - nothing is stopped yet)')
    Start-Sleep -Seconds ([math]::Max(0, [int][math]::Ceiling(($slot - (Get-Date)).TotalSeconds)))
}

# --- 5 ---------------------------------------------------------------------------------------------
Write-Step ('5  restart ' + $Service)
Stop-Service $Service
$stopped = Get-Date
Write-Host ('stopped  ' + $stopped.ToString('HH:mm:ss'))
try {
    & $Python -m pip install -q --disable-pip-version-check -r requirements.txt
    Assert-Exit 'pip install'
    & $Python -m finiexragengine.cli.migrate_cli
    Assert-Exit 'migrate'
} catch {
    Write-Host ($Service + ' is STOPPED - ' + $_.Exception.Message) -ForegroundColor Red
    throw
}
Start-Service $Service
Write-Host ('started  ' + (Get-Date).ToString('HH:mm:ss'))

# --- 6 ---------------------------------------------------------------------------------------------
Write-Step '6  waiting for the engine to answer'
$deadline = (Get-Date).AddSeconds(240)
$health = $null
while (-not $health) {
    if ((Get-Service $Service).Status -eq 'Stopped') {
        throw ($Service + ' stopped again - read logs\ (exit 2 means: must not run - configuration, schema, or another owner of the journal)')
    }
    if ((Get-Date) -gt $deadline) { throw ('no answer on port ' + $Port + ' after 240 s - read logs\') }
    Start-Sleep -Seconds 5
    $health = Get-Local '/v1/health'
}
$build = Get-Local '/v1/build'
$down = [int]((Get-Date) - $stopped).TotalSeconds
$status = if ($health -is [string]) { $health } else { $health.status }
if ($build -is [string] -or -not $build) {
    Write-Host ('answers after ' + $down + ' s down | health ' + $status + ' | build: ' + $build)
} else {
    Write-Host ('answers after ' + $down + ' s down | health ' + $status + ' | build ' + $build.commit +
                ' / private ' + $build.private_commit + ' / mascot ' + $build.mascot_commit + ' | dirty ' +
                $build.dirty) -ForegroundColor Green
}
