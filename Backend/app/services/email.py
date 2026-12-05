"""Outgoing email through SMTP (standard library only). Used for workspace invitations.

If SMTP is not configured `configured` is False and nothing is sent: callers must say so instead of pretending. Message
bodies (which contain the invitation link) are never logged; failures log only the exception type.
"""

import logging
import smtplib
import ssl
from email.message import EmailMessage

from app.core.config import Settings

logger = logging.getLogger(__name__)


class EmailDeliveryError(Exception):
    """The message could not be handed to the SMTP server."""


class EmailSender:
    def __init__(self, settings: Settings) -> None:
        self._host = settings.smtp_host
        self._port = settings.smtp_port
        self._user = settings.smtp_username
        self._password = settings.smtp_password.get_secret_value() if settings.smtp_password else None
        self._from = settings.smtp_from
        self._security = settings.smtp_security
        self._timeout = settings.smtp_timeout_seconds

    @property
    def configured(self) -> bool:
        return bool(self._host and self._from)

    def send(self, to: str, subject: str, body: str) -> None:
        if not self.configured:
            raise EmailDeliveryError("email is not configured")
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = self._from, to, subject
        message.set_content(body)
        try:
            context = ssl.create_default_context()
            if self._security == "ssl":
                server: smtplib.SMTP = smtplib.SMTP_SSL(self._host, self._port, timeout=self._timeout, context=context)
            else:
                server = smtplib.SMTP(self._host, self._port, timeout=self._timeout)
            with server:
                if self._security == "starttls":
                    server.starttls(context=context)
                if self._user and self._password:
                    server.login(self._user, self._password)
                server.send_message(message)
        except (OSError, smtplib.SMTPException) as exc:
            logger.warning("email delivery failed: type=%s", type(exc).__name__)
            raise EmailDeliveryError("the email could not be delivered") from exc
