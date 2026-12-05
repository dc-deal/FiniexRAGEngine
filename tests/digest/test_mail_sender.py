"""Outbound e-mail — the account it resolves, the message it builds, and failures that never carry a secret.

A fake SMTP class stands in for the server: it records what the sender did and can refuse at any step.
"""
import smtplib
from typing import Any, Dict, List, Optional

import pytest

from finiexragengine.core.digest.mail_sender import MailSender, SmtpAccount, build_message, resolve_account
from finiexragengine.types.config_types.app_config_types import MailboxConfig, OutboundMailConfig

_ACCOUNT = SmtpAccount(host='smtp.example.test', port=587, starttls=True, username='bot@example.test',
                       password='app-password', sender='bot@example.test', timeout_seconds=10.0)


class _FakeSmtp:
    calls: List[Any] = []
    fail_at: Optional[str] = None
    refuse: Dict[str, Any] = {}

    def __init__(self, host: str, port: int, timeout: float) -> None:
        _FakeSmtp.calls.append(('connect', host, port, timeout))

    def __enter__(self) -> '_FakeSmtp':
        return self

    def __exit__(self, *exc: Any) -> None:
        _FakeSmtp.calls.append(('quit',))

    def starttls(self) -> None:
        _FakeSmtp.calls.append(('starttls',))

    def login(self, user: str, password: str) -> None:
        if _FakeSmtp.fail_at == 'login':
            raise smtplib.SMTPAuthenticationError(535, b'5.7.8 Username and Password not accepted for bot@example.test')
        _FakeSmtp.calls.append(('login', user, password))

    def send_message(self, message: Any) -> Dict[str, Any]:
        _FakeSmtp.calls.append(('send', message['To'], message['Subject']))
        return dict(_FakeSmtp.refuse)


@pytest.fixture(autouse=True)
def _reset():
    _FakeSmtp.calls, _FakeSmtp.fail_at, _FakeSmtp.refuse = [], None, {}


def test_a_mailbox_lends_its_account_and_app_password_and_explicit_values_win():
    boxes = {'inbox': MailboxConfig(account='bot@example.test', app_password='abcd efgh ijkl mnop')}
    lent = resolve_account(OutboundMailConfig(host='smtp.example.test', from_mailbox='inbox'), boxes)
    assert (lent.username, lent.password, lent.sender) == ('bot@example.test', 'abcdefghijklmnop', 'bot@example.test')
    own = resolve_account(OutboundMailConfig(host='h', username='u@x', password='p', sender='From <f@x>',
                                             from_mailbox='inbox'), boxes)
    assert (own.username, own.password, own.sender) == ('u@x', 'p', 'From <f@x>')


def test_no_host_means_not_configured_and_a_half_configuration_is_refused():
    assert resolve_account(OutboundMailConfig()) is None
    with pytest.raises(ValueError, match='not a key of mail.mailboxes'):
        resolve_account(OutboundMailConfig(host='h', from_mailbox='missing'), {})
    with pytest.raises(ValueError, match='no account to sign in with'):
        resolve_account(OutboundMailConfig(host='h'))


def test_the_message_carries_text_first_and_html_as_the_alternative():
    message = build_message('bot@example.test', ['a@example.test', 'b@example.test'], 'Briefing', 'plain', '<p>html</p>')
    assert message['To'] == 'a@example.test, b@example.test'
    assert message['Message-ID'].endswith('@example.test>')
    assert [part.get_content_type() for part in message.iter_parts()] == ['text/plain', 'text/html']


def test_a_send_goes_through_starttls_and_login_and_counts_the_accepted():
    _FakeSmtp.refuse = {'b@example.test': (550, b'no such user')}
    result = MailSender(_ACCOUNT, smtp_factory=_FakeSmtp).send(['a@example.test', 'b@example.test'], 'S', 'text')
    assert [call[0] for call in _FakeSmtp.calls] == ['connect', 'starttls', 'login', 'send', 'quit']
    assert (result.accepted, result.refused, result.ok) == (1, ['b@example.test'], True)


def test_a_failure_is_named_by_class_and_code_never_by_its_text():
    _FakeSmtp.fail_at = 'login'
    result = MailSender(_ACCOUNT, smtp_factory=_FakeSmtp).send(['a@example.test'], 'S', 'text')
    assert result.error == 'SMTPAuthenticationError 535'
    assert 'bot@example.test' not in result.error and not result.ok


def test_no_recipients_sends_nothing():
    result = MailSender(_ACCOUNT, smtp_factory=_FakeSmtp).send([], 'S', 'text')
    assert (result.error, _FakeSmtp.calls) == ('no recipients', [])


def test_a_sender_with_a_display_name_gives_the_message_id_its_bare_domain():
    message = build_message('Daily Letter <bot@mail.example.test>', ['reader@example.test'], 'subject', 'text')
    assert message['From'] == 'Daily Letter <bot@mail.example.test>'
    assert message['Message-ID'].endswith('@mail.example.test>') and '>>' not in message['Message-ID']
