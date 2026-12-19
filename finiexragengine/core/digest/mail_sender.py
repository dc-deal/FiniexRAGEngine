"""Outbound e-mail over SMTP — the briefing's delivery, usable by any part of the engine.

Standard library only (`smtplib`, `email.message`): a multipart message with a plain-text part and an HTML part,
sent through STARTTLS on the submission port. The credentials come from `outbound_mail`, or from one mail source's
mailbox when `from_mailbox` names it — a provider's app password usually signs both reading and sending.

**Every recipient gets a copy of their own**, addressed to them alone, so a list stays private as it grows. The
caller depends only on `MailDelivery.send`; a sending service for a list larger than a mailbox may send (Gmail
allows about 500 recipients a day) would be a second implementation of that one method.

**Nothing secret leaves this unit.** A failure is reported by its exception class and the SMTP code, never by
its text: an authentication error's text can echo the account, and a connection error's can carry the host
string an operator pasted with credentials in it — the same rule the Telegram client follows.
"""
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Callable, Dict, List, Optional, Protocol, Sequence

from finiexragengine.types.config_types.app_config_types import MailboxConfig, OutboundMailConfig
from finiexragengine.types.digest_types import InlineImage

SmtpFactory = Callable[..., smtplib.SMTP]


@dataclass
class SendResult:
    """What one send did: how many recipients the server accepted, which it refused, why it failed, and how many
    recipients a failure left unreached."""
    accepted: int = 0
    refused: List[str] = field(default_factory=list)
    error: Optional[str] = None
    unsent: int = 0

    @property
    def ok(self) -> bool:
        return self.error is None and self.accepted > 0


class MailDelivery(Protocol):
    """What a caller needs from outbound mail: one issue to a list of recipients, and a result that never raises."""

    def send(self, recipients: Sequence[str], subject: str, text: str, html: Optional[str] = None,
             related: Sequence[InlineImage] = ()) -> SendResult: ...


@dataclass(frozen=True)
class SmtpAccount:
    """The resolved sign-in: server, port, account, password, From address."""
    host: str
    port: int
    starttls: bool
    username: str
    password: str
    sender: str
    timeout_seconds: float


def resolve_account(config: OutboundMailConfig,
                    mailboxes: Optional[Dict[str, MailboxConfig]] = None) -> Optional[SmtpAccount]:
    """The account to send with, or None when outbound mail is not configured on this machine.

    Explicit `username`/`password` win; otherwise `from_mailbox` lends its account and app password. The From
    address defaults to the account that signs in.
    """
    if not config.host:
        return None
    username, password = config.username, config.password
    if config.from_mailbox and not (username and password):
        box = (mailboxes or {}).get(config.from_mailbox)
        if box is None:
            raise ValueError(f'outbound_mail.from_mailbox names {config.from_mailbox!r}, '
                             'which is not a key of mail.mailboxes')
        username = username or box.account
        password = password or box.app_password
    if not username or not password:
        raise ValueError('outbound_mail has a host but no account to sign in with '
                         '(username/password, or from_mailbox)')
    return SmtpAccount(host=config.host, port=config.port, starttls=config.starttls, username=username,
                       password=password.replace(' ', ''), sender=config.sender or username,
                       timeout_seconds=config.timeout_seconds)


def build_message(sender: str, recipients: Sequence[str], subject: str, text: str,
                  html: Optional[str] = None, related: Sequence[InlineImage] = ()) -> EmailMessage:
    """A multipart message: the plain text first, the HTML as its alternative (what most clients show), and the
    HTML's images inside it (`multipart/related`), which the HTML refers to as `cid:<cid>` — carried in the mail,
    so no client blocks them as remote content."""
    message = EmailMessage()
    message['From'] = sender
    message['To'] = ', '.join(recipients)
    message['Subject'] = subject
    message['Date'] = formatdate(localtime=False)
    # The domain of the address itself: a From with a display name ('Name <a@b>') must not lend its '>'.
    message['Message-ID'] = make_msgid(domain=parseaddr(sender)[1].rpartition('@')[2] or None)
    message.set_content(text)
    if html is not None:
        message.add_alternative(html, subtype='html')
        html_part = message.get_payload()[1]
        # Inline and without a file name: a part with a name, or marked `attachment`, is listed as an attachment
        # (Thunderbird did, 2026-12-16), though the HTML shows it in place.
        for image in related:
            html_part.add_related(image.data, maintype='image', subtype=image.subtype, cid=f'<{image.cid}>',
                                  disposition='inline')
    return message


class MailSender:
    """Sends one message to a list of recipients over SMTP."""

    def __init__(self, account: SmtpAccount, smtp_factory: SmtpFactory = smtplib.SMTP) -> None:
        self._account = account
        self._smtp_factory = smtp_factory

    def send(self, recipients: Sequence[str], subject: str, text: str, html: Optional[str] = None,
             related: Sequence[InlineImage] = ()) -> SendResult:
        """One message per recipient, in one session: each copy is addressed to its reader alone, with its own
        Message-ID. A recipient the server refuses is named in `refused` and the others still get theirs; a failure
        of the session itself (the connection, the login, a sending quota) stops there, and the recipients not
        reached are counted in `unsent`. Never raises: the failure is named by class and code only."""
        if not recipients:
            return SendResult(error='no recipients')
        account = self._account
        result = SendResult()
        try:
            with self._smtp_factory(account.host, account.port, timeout=account.timeout_seconds) as smtp:
                if account.starttls:
                    smtp.starttls()
                smtp.login(account.username, account.password)
                for recipient in recipients:
                    try:
                        refused = smtp.send_message(build_message(account.sender, [recipient], subject, text, html,
                                                                  related))
                    except smtplib.SMTPRecipientsRefused:
                        # This reader's address only: smtplib has reset the transaction, the session goes on.
                        refused = {recipient: None}
                    if refused:
                        result.refused.append(recipient)
                    else:
                        result.accepted += 1
        except smtplib.SMTPResponseException as exc:
            result.error = f'{type(exc).__name__} {exc.smtp_code}'
        except (smtplib.SMTPException, OSError) as exc:
            result.error = type(exc).__name__
        if result.error:
            result.unsent = len(recipients) - result.accepted - len(result.refused)
        return result
