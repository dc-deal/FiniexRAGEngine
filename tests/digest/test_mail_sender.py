"""Outbound e-mail — the account it resolves, the message it builds, and failures that never carry a secret.

A fake SMTP class stands in for the server: it records what the sender did and can refuse at any step.
"""
import smtplib
from typing import Any, Dict, List, Optional

import pytest

from finiexragengine.core.digest.mail_sender import MailSender, SmtpAccount, build_message, resolve_account
from finiexragengine.types.config_types.app_config_types import MailboxConfig, OutboundMailConfig
from finiexragengine.types.digest_types import InlineImage

_ACCOUNT = SmtpAccount(host='smtp.example.test', port=587, starttls=True, username='bot@example.test',
                       password='app-password', sender='bot@example.test', timeout_seconds=10.0)


class _FakeSmtp:
    calls: List[Any] = []
    fail_at: Optional[str] = None
    refuse: Dict[str, Any] = {}
    quota_after: Optional[int] = None    # messages accepted before the server ends the session
    messages: List[Any] = []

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
        # The address is answered first (RCPT), the message after it (DATA), as on a real server.
        if message['To'] in _FakeSmtp.refuse:
            # As smtplib does when every recipient of a message is refused.
            raise smtplib.SMTPRecipientsRefused({message['To']: _FakeSmtp.refuse[message['To']]})
        sent = sum(1 for call in _FakeSmtp.calls if call[0] == 'send')
        if _FakeSmtp.quota_after is not None and sent >= _FakeSmtp.quota_after:
            raise smtplib.SMTPDataError(550, b'5.4.5 Daily user sending limit exceeded for bot@example.test')
        _FakeSmtp.calls.append(('send', message['To'], message['Message-ID']))
        _FakeSmtp.messages.append(message)
        return {}


@pytest.fixture(autouse=True)
def _reset():
    _FakeSmtp.calls, _FakeSmtp.fail_at, _FakeSmtp.refuse, _FakeSmtp.quota_after = [], None, {}, None
    _FakeSmtp.messages = []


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
    assert (result.accepted, result.refused, result.ok, result.unsent) == (1, ['b@example.test'], True, 0)


def test_every_recipient_gets_a_copy_of_their_own_in_one_session():
    """A list stays private: each copy names its reader alone, with its own Message-ID, and one login serves all."""
    readers = ['a@example.test', 'b@example.test', 'c@example.test']
    result = MailSender(_ACCOUNT, smtp_factory=_FakeSmtp).send(readers, 'S', 'text', '<p>html</p>')
    sends = [call for call in _FakeSmtp.calls if call[0] == 'send']
    assert [call[1] for call in sends] == readers                       # one To each, never the list
    assert len({call[2] for call in sends}) == 3                        # three Message-IDs
    assert [call[0] for call in _FakeSmtp.calls].count('login') == 1
    assert (result.accepted, result.refused, result.error, result.ok) == (3, [], None, True)


def test_a_session_that_fails_part_way_counts_whom_it_did_not_reach():
    _FakeSmtp.refuse = {'b@example.test': (550, b'no such user')}
    _FakeSmtp.quota_after = 1
    readers = ['a@example.test', 'b@example.test', 'c@example.test', 'd@example.test']
    result = MailSender(_ACCOUNT, smtp_factory=_FakeSmtp).send(readers, 'S', 'text')
    # a reached, b refused (the session goes on), c meets the quota: c and d are not reached.
    assert (result.accepted, result.refused, result.unsent) == (1, ['b@example.test'], 2)
    assert result.error == 'SMTPDataError 550' and 'bot@example.test' not in result.error and not result.ok


def test_a_failure_is_named_by_class_and_code_never_by_its_text():
    _FakeSmtp.fail_at = 'login'
    result = MailSender(_ACCOUNT, smtp_factory=_FakeSmtp).send(['a@example.test'], 'S', 'text')
    assert result.error == 'SMTPAuthenticationError 535' and result.unsent == 1
    assert 'bot@example.test' not in result.error and not result.ok


def test_no_recipients_sends_nothing():
    result = MailSender(_ACCOUNT, smtp_factory=_FakeSmtp).send([], 'S', 'text')
    assert (result.error, _FakeSmtp.calls) == ('no recipients', [])


def test_a_sender_with_a_display_name_gives_the_message_id_its_bare_domain():
    message = build_message('Daily Letter <bot@mail.example.test>', ['reader@example.test'], 'subject', 'text')
    assert message['From'] == 'Daily Letter <bot@mail.example.test>'
    assert message['Message-ID'].endswith('@mail.example.test>') and '>>' not in message['Message-ID']


def test_inline_images_travel_inside_every_copy():
    """The images are carried in the mail (`multipart/related`), so no client blocks them as remote content."""
    tile = InlineImage(cid='tile_Q1_x@briefing', data=b'\x89PNG tile')
    MailSender(_ACCOUNT, smtp_factory=_FakeSmtp).send(['a@example.test', 'b@example.test'], 'S', 'text',
                                                      '<img src="cid:tile_Q1_x@briefing">', [tile])
    for message in _FakeSmtp.messages:
        parts = {part.get_content_type(): part for part in message.walk()}
        assert 'multipart/related' in parts and parts['image/png']['Content-ID'] == '<tile_Q1_x@briefing>'
        assert parts['image/png'].get_payload(decode=True) == b'\x89PNG tile'
        # Shown in place, never listed as an attachment: inline, and no file name (operator, 2026-12-16).
        assert parts['image/png'].get_content_disposition() == 'inline'
        assert parts['image/png'].get_filename() is None
    assert len(_FakeSmtp.messages) == 2
