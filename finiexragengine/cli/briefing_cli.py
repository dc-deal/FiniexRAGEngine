"""CLI entry point: compose one briefing issue — preview it, or send it (the operator's briefing, step 2).

Spends one writing call per run (two when the first answer runs over the refusal limit). Without `--send` the issue
is only rendered to a file under the briefing's output directory, and its census printed.

    python -m finiexragengine.cli.briefing_cli --briefing daily                      # preview
    python -m finiexragengine.cli.briefing_cli --briefing daily --send               # to its recipients, once a day
    python -m finiexragengine.cli.briefing_cli --briefing daily --send --to a@b.c    # a test send, not recorded
    python -m finiexragengine.cli.briefing_cli --briefing daily --send --to a@b.c --co-report   # with a field report

A send to the configured recipients records the issue date, so the scheduled issue of that day is not sent again;
`--force` sends regardless. A test send with `--to` records nothing, and its address is never stored.
`--co-report` opens the second correspondent's field report for that run whatever this week's count — for a preview
or a test send only, never with the configured recipients; the census marks it `forced`, and the week's count never
reads it.
"""
import argparse
import logging
import os
from datetime import datetime, timezone

from finiexragengine.configuration.app_config_manager import AppConfigManager
from finiexragengine.core.digest.briefing_job import build_briefing_job, format_census
from finiexragengine.utils.console_encoding import use_utf8_output


def main() -> None:
    use_utf8_output()
    # The run's stage lines ('[BRIEFING] … matching …', '… writing', '… sending') show where a run of a minute
    # or two stands; everything else stays at warnings, as in every CLI.
    logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(message)s', datefmt='%H:%M:%S')
    logging.getLogger('finiexragengine.core.digest').setLevel(logging.INFO)
    parser = argparse.ArgumentParser(description='Compose one briefing issue: preview it, or send it')
    parser.add_argument('--briefing', required=True, help='the briefing id (briefings/<id>.json)')
    parser.add_argument('--send', action='store_true', help='send the issue (default: preview only)')
    parser.add_argument('--to', action='append', default=None, metavar='ADDRESS',
                        help='send to this address instead of the recipients — a test send, not recorded')
    parser.add_argument('--force', action='store_true', help="send even when today's issue already went out")
    parser.add_argument('--co-report', action='store_true',
                        help="open the second correspondent's field report whatever this week's count (a preview "
                             'or a test send with --to only)')
    parser.add_argument('--at', default=None, metavar='ISO',
                        help='compose as if it were this moment (UTC if no zone) — the window ends here')
    args = parser.parse_args()
    database_url = os.environ.get('DATABASE_URL')
    if not database_url:
        parser.error('DATABASE_URL is not set (point it at the pgvector Postgres)')
    if args.to and not args.send:
        parser.error('--to needs --send')
    if args.co_report and args.send and not args.to:
        parser.error('--co-report is for a preview or a test send (--to), never the configured recipients')
    now = datetime.now(timezone.utc)
    if args.at:
        now = datetime.fromisoformat(args.at)
        now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)

    job = build_briefing_job(AppConfigManager(), database_url, args.briefing)
    result = job.run(now, send=args.send, force=args.force, record=not args.to, recipients=args.to,
                     co_report=args.co_report)
    print(format_census(result))
    if result.preview:
        print(f'issue: {result.preview}')
    if result.usd is not None:
        print(f'spend: ${result.usd:.4f} (cost_log section briefing)')
    if result.error:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
