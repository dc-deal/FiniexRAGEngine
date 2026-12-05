<#
.SYNOPSIS
    Adds newsletter senders to an e-mail source's allowlist on this machine - no editor, no paste.

.DESCRIPTION
    An e-mail source accepts mail only from the From addresses in `mail.mailboxes.<source>.senders` of this
    machine's user_configs/app_config.json (the sender gate, #138); everything else is stored as rejected, without
    its text. This script adds addresses to that list (lower-cased, each once, the existing ones kept), then loads
    the configuration with the engine to check the result. On any failure the file is put back byte for byte.

    It takes effect at the engine's next start (deploy_service.ps1). A mail rejected before its sender was allowed
    is not taken in afterwards: only its sender was kept.

    Windows PowerShell 5.1 reads a script without a byte-order mark as ANSI, so this file is ASCII only.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\allow_mail_senders.ps1 -Source <mail source id> -Sender news@example.com,digest@example.com
#>
param(
    [Parameter(Mandatory = $true)][string]$Source,
    [Parameter(Mandatory = $true)][string[]]$Sender
)

$ErrorActionPreference = 'Stop'

function Find-Root {
    # The engine checkout: the current folder or one above it, else the script's own folder or one above it.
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
$env:FINIEX_MAIL_SOURCE = $Source
$env:FINIEX_MAIL_SENDERS = ($Sender -join ';')

$script = Join-Path $env:TEMP 'finiex_allow_mail_senders.py'
@'
import json
import os
import sys
from pathlib import Path

path = Path('user_configs') / 'app_config.json'
source = os.environ['FINIEX_MAIL_SOURCE']
wanted = [part.strip().lower() for chunk in os.environ.get('FINIEX_MAIL_SENDERS', '').split(';')
          for part in chunk.split(',') if part.strip()]
original = path.read_bytes() if path.exists() else None

try:
    if not wanted or any('@' not in address for address in wanted):
        raise SystemExit('refused: every sender must be an address with an @')
    config = json.loads(original.decode('utf-8-sig')) if original else {}
    box = config.setdefault('mail', {}).setdefault('mailboxes', {}).setdefault(source, {})
    held = [str(address).strip().lower() for address in box.get('senders') or []]
    unique = list(dict.fromkeys(wanted))
    added = [address for address in unique if address not in held]
    box['senders'] = held + added
    # UTF-8 without a byte-order mark: the engine reads its overlays as plain UTF-8.
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    from finiexragengine.configuration.app_config_manager import AppConfigManager
    loaded = AppConfigManager().get_config().mail.mailboxes.get(source)
    if loaded is None:
        raise SystemExit('refused: %s is not a mail source of this configuration' % source)
    missing = [address for address in wanted if address not in {s.lower() for s in loaded.senders}]
    if missing:
        raise SystemExit('refused: the loaded configuration does not carry %s' % ', '.join(missing))
except BaseException as exc:
    if original is None:
        path.unlink(missing_ok=True)
    else:
        path.write_bytes(original)
    print('NOT WRITTEN, the file is as it was - %s: %s' % (type(exc).__name__, exc))
    sys.exit(1)

print('%s: %d added (%s), %d already there, %d senders allowed in all'
      % (source, len(added), ', '.join(added) or '-', len(unique) - len(added), len(box['senders'])))
print('takes effect at the next start of the engine')
'@ | Set-Content -Path $script -Encoding ascii

$env:PYTHONPATH = $Root
& $Python $script
$code = $LASTEXITCODE
Remove-Item $script -ErrorAction SilentlyContinue
if ($code -ne 0) { throw 'nothing written' }
