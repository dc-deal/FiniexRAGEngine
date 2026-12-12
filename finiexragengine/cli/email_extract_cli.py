"""CLI entry point: one extract batch for an e-mail source, outside the service (#138 addendum). 💸

    python -m finiexragengine.cli.email_extract_cli --source <source_id> --limit 10 [--dry-run]
    python -m finiexragengine.cli.email_extract_cli --source <source_id> --reopen-failed --since <ISO> [--dry-run]

`--reopen-failed` extracts nothing: it gives the mails whose every attempt failed since `--since` their attempts back,
so the service takes them up again — after the cause is gone, such as a model the vendor shut down. Allowed in either
mode, since it spends nothing itself.

The oldest pending mails first. Refused while the source's `extract.mode` is `live`: the service would
be extracting the same backlog, and a mail would be paid for twice. The service delivers the stories on
its next pass. Spend is recorded under `mail_extract`, like the service's own extracts.
"""
import argparse
import os
from datetime import datetime, timezone

from finiexragengine.configuration.app_config_manager import AppConfigManager
from finiexragengine.core.mail.extract_batch import run_batch
from finiexragengine.core.mail.mail_store import MailStore
from finiexragengine.core.pipeline.pipeline_assembler import PipelineAssembler
from finiexragengine.utils.console_encoding import use_utf8_output


def main() -> None:
    use_utf8_output()
    parser = argparse.ArgumentParser(description='Extract one batch of stored mails, oldest first (paid)')
    parser.add_argument('--source', required=True, help='the e-mail source id (a key of mail.mailboxes)')
    parser.add_argument('--limit', type=int, default=None, help='how many mails this batch takes')
    parser.add_argument('--dry-run', action='store_true', help='show the batch, extract nothing')
    parser.add_argument('--reopen-failed', action='store_true',
                        help='give mails whose every attempt failed their attempts back (extracts nothing)')
    parser.add_argument('--since', default=None, metavar='ISO',
                        help='with --reopen-failed: only mails sent at or after this moment (UTC if no zone)')
    args = parser.parse_args()
    database_url = os.environ.get('DATABASE_URL')
    if not database_url:
        parser.error('DATABASE_URL is not set (point it at the pgvector Postgres)')
    manager = AppConfigManager()
    mailbox = manager.get_config().mail.mailboxes.get(args.source)
    if mailbox is None:
        parser.error(f'no mail.mailboxes.{args.source} block')
    if args.reopen_failed:
        if not args.since:
            parser.error('--reopen-failed needs --since')
        since = datetime.fromisoformat(args.since)
        since = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
        reopen_failed(MailStore(database_url), args.source, mailbox.extract.prompt_version, since, args.dry_run)
        return
    if args.limit is None or args.limit < 1:
        parser.error('--limit must be at least 1')
    if mailbox.extract.mode != 'manual':
        parser.error(f"mail.mailboxes.{args.source}.extract.mode is '{mailbox.extract.mode}' — the service "
                     "extracts this backlog itself; set it to 'manual' for a separate run")
    assembler = PipelineAssembler(manager, database_url)
    recorder = assembler.get_cost_recorder()
    extractor = assembler.build_mail_extractor(args.source)
    with recorder.pass_scope('manual'):
        census = run_batch(MailStore(database_url), extractor, args.source, args.limit, dry_run=args.dry_run)
    for line in census.lines(args.dry_run):
        print(line)


def reopen_failed(store: MailStore, source_id: str, version: int, since: datetime, dry_run: bool) -> int:
    """List the given-up mails, reopen them unless `dry_run`, and print the count either way."""
    failed = store.failed(source_id, version, since)
    for _mail_id, message_id, sent_at, sender in failed:
        print(f'  {sent_at:%Y-%m-%d %H:%M} UTC · {sender} · {message_id[:60]}')
    reopened = 0 if dry_run else store.reopen([row[0] for row in failed], version)
    verb = 'would reopen' if dry_run else 'reopened'
    print(f'reopen · {source_id} · extract v{version} · since {since:%Y-%m-%d %H:%M} UTC · {len(failed)} given up · '
          f'{verb} {len(failed) if dry_run else reopened}' + ('' if dry_run else ' — the service extracts them on its next pass'))
    return reopened


if __name__ == '__main__':
    main()
