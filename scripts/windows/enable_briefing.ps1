<#
.SYNOPSIS
    Switches a briefing on or off for this machine, and gives it an outbound account - no editor, no paste.

.DESCRIPTION
    Writes the machine's half of a briefing (docs/architecture/briefing.md):

      - user_configs/briefings/<id>.json: `enabled` and `recipients`, keeping any other key already there.
        Several recipients are separated by commas (-Recipient a@example.com,b@example.com) and replace the
        list; each gets a copy of their own, addressed to them alone;
      - with -SmtpHost: `outbound_mail.host`, and `from_mailbox` with -FromMailbox, in user_configs/app_config.json;
      - with -SenderName: `outbound_mail.sender` as 'Name <account>', the account being the one that signs in;
      - with -ImageContact: `image_contact` in the briefing's machine file - the contact Wikimedia's User-Agent
        carries for the image lookups (an address or a URL; 'none' removes it). Given alone, it changes nothing
        else: the switch and the recipients stay as they are.

    Then it loads the configuration with the engine and checks what the briefing needs to be scheduled: the
    briefing exists, its e-mail source is enabled, an outbound account resolves, its instruction template exists
    and its model is allowed. On any failure both files are put back byte for byte. The recipients are never
    printed - only their count - and travel to Python in this process's environment, not on a command line.

    It takes effect at the engine's next start (deploy_service.ps1). ASCII only, like deploy_service.ps1.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\enable_briefing.ps1 -Briefing <id> -Recipient reader@example.com -SmtpHost smtp.example.com -FromMailbox <mail source id>

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\enable_briefing.ps1 -Briefing <id> -Disable

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\enable_briefing.ps1 -Briefing <id> -ImageContact https://example.org/contact
#>
param(
    [Parameter(Mandatory = $true)][string]$Briefing,
    [string[]]$Recipient = @(),
    [string]$SmtpHost = '',
    [string]$FromMailbox = '',
    [string]$SenderName = '',
    [string]$ImageContact = '',
    [switch]$Disable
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
if (-not $Disable -and $Recipient.Count -eq 0 -and -not $ImageContact) { throw '-Recipient is required to switch a briefing on' }

$enabled = '1'
if ($Disable) { $enabled = '0' }
$env:FINIEX_BRIEFING_ID = $Briefing
$env:FINIEX_BRIEFING_ENABLED = $enabled
$env:FINIEX_BRIEFING_RECIPIENTS = ($Recipient -join ';')
$env:FINIEX_SMTP_HOST = $SmtpHost
$env:FINIEX_FROM_MAILBOX = $FromMailbox
$env:FINIEX_SENDER_NAME = $SenderName
$env:FINIEX_IMAGE_CONTACT = $ImageContact

$script = Join-Path $env:TEMP 'finiex_enable_briefing.py'
@'
import json
import os
import sys
from pathlib import Path

root = Path('user_configs')
briefing_id = os.environ['FINIEX_BRIEFING_ID']
enabled = os.environ['FINIEX_BRIEFING_ENABLED'] == '1'
recipients = [part.strip() for chunk in os.environ.get('FINIEX_BRIEFING_RECIPIENTS', '').split(';')
              for part in chunk.split(',') if part.strip()]
smtp_host = os.environ.get('FINIEX_SMTP_HOST', '')
from_mailbox = os.environ.get('FINIEX_FROM_MAILBOX', '')
sender_name = os.environ.get('FINIEX_SENDER_NAME', '')
image_contact = os.environ.get('FINIEX_IMAGE_CONTACT', '').strip()

briefing_path = root / 'briefings' / (briefing_id + '.json')
app_path = root / 'app_config.json'
originals = {path: (path.read_bytes() if path.exists() else None) for path in (briefing_path, app_path)}


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}


def write(path, data):
    # UTF-8 without a byte-order mark: the engine reads its overlays as plain UTF-8.
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def restore():
    for path, content in originals.items():
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(content)


try:
    machine = load(briefing_path)
    # -ImageContact alone changes nothing else: the switch moves only with -Recipient or -Disable.
    if recipients or not enabled:
        machine['enabled'] = enabled
    if recipients:
        machine['recipients'] = recipients
    if image_contact.lower() == 'none':
        machine.pop('image_contact', None)
    elif image_contact:
        machine['image_contact'] = image_contact
    write(briefing_path, machine)
    if smtp_host:
        app = load(app_path)
        outbound = dict(app.get('outbound_mail') or {})
        outbound['host'] = smtp_host
        if from_mailbox:
            outbound['from_mailbox'] = from_mailbox
        app['outbound_mail'] = outbound
        write(app_path, app)

    from finiexragengine.configuration.app_config_manager import AppConfigManager
    from finiexragengine.core.digest.mail_sender import resolve_account
    from finiexragengine.core.digest.story_matcher import split_sources
    from finiexragengine.core.llm.prompt_builder import PromptBuilder

    manager = AppConfigManager()
    config = manager.get_config()
    account = resolve_account(config.outbound_mail, config.mail.mailboxes)
    if sender_name:
        # The From line's display name, around the account that signs in - nobody types the address.
        if account is None:
            raise SystemExit('refused: -SenderName needs an outbound account')
        from email.utils import formataddr
        app = load(app_path)
        app['outbound_mail'] = {**(app.get('outbound_mail') or {}),
                                'sender': formataddr((sender_name, account.username))}
        write(app_path, app)
        manager = AppConfigManager()
        config = manager.get_config()
        account = resolve_account(config.outbound_mail, config.mail.mailboxes)
    briefing = manager.build_briefing_registry().get(briefing_id)
    PromptBuilder(manager.get_prompt_dirs()).metadata(briefing.prompt_name, str(briefing.prompt_version))
    mail_ids, _feeds = split_sources(manager.build_source_set_registry().list_sets())
    allowed = config.llm.allowed_models
    problems = []
    if briefing.enabled and account is None:
        problems.append('no outbound account (outbound_mail.host is empty)')
    if briefing.enabled and not briefing.recipients:
        problems.append('no recipients')
    if briefing.mail_source not in mail_ids:
        problems.append('its mail_source %s is not an enabled e-mail source' % briefing.mail_source)
    if allowed and briefing.model not in allowed:
        problems.append('its model %s is not in llm.allowed_models' % briefing.model)
    if problems:
        raise SystemExit('refused: ' + '; '.join(problems))
except BaseException as exc:
    restore()
    print('NOT WRITTEN, both files as they were - %s: %s' % (type(exc).__name__, exc))
    sys.exit(1)

print('briefing %s: %s | %d recipient(s) | %s %02d:%02d %s | outbound account %s | image contact %s'
      % (briefing.briefing_id, 'ON' if briefing.enabled else 'off', len(briefing.recipients),
         ','.join(briefing.weekdays), briefing.hour, briefing.minute, briefing.timezone,
         ('resolves' + (' | sender name set' if sender_name else '')) if account else 'not configured',
         'set' if briefing.image_contact else 'none'))
print('takes effect at the next start of the engine')
'@ | Set-Content -Path $script -Encoding ascii

$env:PYTHONPATH = $Root
& $Python $script
$code = $LASTEXITCODE
Remove-Item $script -ErrorAction SilentlyContinue
Remove-Item env:FINIEX_BRIEFING_RECIPIENTS -ErrorAction SilentlyContinue
Remove-Item env:FINIEX_IMAGE_CONTACT -ErrorAction SilentlyContinue
if ($code -ne 0) { throw 'nothing written' }
