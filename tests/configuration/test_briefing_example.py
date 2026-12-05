"""The public briefing example assembles — the files a newcomer copies from `docs/guides/examples/` and the
example briefing in `configs/briefings/`, put where the quickstart says (the operator's request, 2026-12-05).

Everything the engine checks before a briefing is scheduled, without credentials or a database: the source set
loads and declares the e-mail source, the mailbox block validates and lends its account to outbound mail, the
briefing overlay switches the example on with a recipient, its mail source is an enabled e-mail source, its
instruction template exists, its model is allowed, and every newsletter it names is a sender the mailbox accepts.
So a guide that drifts from the code fails here rather than on a newcomer's first morning.
"""
import json
import shutil
from pathlib import Path

from finiexragengine.configuration.briefing_registry import BriefingRegistry
from finiexragengine.configuration.source_set_registry import SourceSetRegistry
from finiexragengine.core.digest.mail_sender import resolve_account
from finiexragengine.core.digest.story_matcher import split_sources
from finiexragengine.core.llm.prompt_builder import PromptBuilder
from finiexragengine.types.config_types.app_config_types import AppConfig, MailboxConfig, OutboundMailConfig

_ROOT = Path(__file__).resolve().parents[2]
_EXAMPLES = _ROOT / 'docs' / 'guides' / 'examples'


def test_the_quickstart_examples_assemble_into_a_briefing_ready_to_schedule(tmp_path):
    # Step 3: the e-mail source, in a set that is only collected.
    sets_dir = tmp_path / 'source_sets'
    sets_dir.mkdir()
    shutil.copy(_EXAMPLES / 'newsletters.source_set.json', sets_dir / 'newsletters.json')
    registry = SourceSetRegistry(sets_dir)
    registry.load()
    (newsletters,) = registry.list_sets()
    assert newsletters.scope == 'collect'
    mail_ids, _feeds = split_sources(registry.list_sets())
    assert mail_ids == ['my_inbox']

    # Steps 4 and 6: the mailbox block and outbound mail, from the machine's overlay.
    overlay = json.loads((_EXAMPLES / 'app_config.user_configs.json').read_text(encoding='utf-8'))
    box = MailboxConfig(**overlay['mail']['mailboxes']['my_inbox'])
    account = resolve_account(OutboundMailConfig(**overlay['outbound_mail']), {'my_inbox': box})
    assert account is not None and account.username == box.account

    # Step 5: the example briefing, switched on by the machine's half.
    user_dir = tmp_path / 'user_briefings'
    user_dir.mkdir()
    shutil.copy(_EXAMPLES / 'briefing.user_configs.json', user_dir / 'example.json')
    briefings = BriefingRegistry(_ROOT / 'configs' / 'briefings', user_dir)
    briefings.load()
    briefing = briefings.get('example')
    assert briefing.enabled and briefing.recipients == ['you@example.com']
    assert briefing.mail_source in mail_ids
    PromptBuilder([_ROOT / 'prompts']).metadata(briefing.prompt_name, str(briefing.prompt_version))
    allowed = AppConfig(**json.loads((_ROOT / 'configs' / 'app_config.json').read_text(encoding='utf-8'))).llm.allowed_models
    assert not allowed or briefing.model in allowed
    # Every newsletter the briefing names gets past the mailbox's sender gate.
    assert {entry.sender.lower() for entry in briefing.senders} <= {sender.lower() for sender in box.senders}
    assert set(briefing.pipelines) <= {path.stem for path in (_ROOT / 'configs' / 'pipelines').glob('*.json')}
