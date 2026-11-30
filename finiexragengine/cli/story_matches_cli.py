"""CLI entry point: newsletter stories against the fast feeds and the engine (the operator's briefing, step 1).

Read-only, no spend. `--json` writes the whole report — every story with its candidates and their
similarities — for the judged sample that calibrates the threshold.
"""
import argparse
import json
import os
from dataclasses import asdict

from finiexragengine.configuration.app_config_manager import AppConfigManager
from finiexragengine.core.observability.reports.report_catalog import (
    build_report,
    format_parameter_line,
    resolve,
)
from finiexragengine.core.observability.reports.story_matches_report import format_story_matches_report
from finiexragengine.utils.console_encoding import use_utf8_output


def main() -> None:
    use_utf8_output()
    parser = argparse.ArgumentParser(
        description='Newsletter stories against the fast feeds: matched articles, lead time, the engine')
    parser.add_argument('--since', default=None,
                        help='window: 7d, 14d, or all; omitted, the configured window applies')
    parser.add_argument('--threshold', type=float, default=None,
                        help='similarity at or above which a feed article is the same story')
    parser.add_argument('--json', default=None, metavar='FILE',
                        help='also write the whole report as JSON (every candidate) to FILE')
    args = parser.parse_args()
    database_url = os.environ.get('DATABASE_URL')
    if not database_url:
        parser.error('DATABASE_URL is not set (point it at the pgvector Postgres)')
    manager = AppConfigManager()
    resolved = resolve('story_matches', manager.get_config().reports,
                       {'window': args.since, 'threshold': args.threshold})
    print(format_parameter_line(resolved.applied))
    report = build_report('story_matches', database_url, manager, resolved.params)
    print(format_story_matches_report(report))
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as handle:
            json.dump(asdict(report), handle, indent=1, ensure_ascii=False, default=str)
        print(f'json: {args.json} · {len(report.stories)} stories')


if __name__ == '__main__':
    main()
