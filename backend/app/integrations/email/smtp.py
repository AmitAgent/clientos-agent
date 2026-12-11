"""SMTP adapter (9A): Mailpit in development (127.0.0.1:1025, catches everything), or any SMTP
server (a Google Workspace or Microsoft 365 mailbox) with SMTP_* settings.

SMTP has no provider message id, so the id is our own Message-ID header.
"""

from __future__ import annotations

import asyncio
import smtplib
import ssl

from app.core.config import Settings
from app.integrations.email.base import (
    EmailMessage,
    EmailSendError,
    EmailSendResult,
    register_email_provider,
)


class SmtpProvider:
    name = "smtp"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _send(self, message: EmailMessage) -> None:
        s = self.settings
        smtp: smtplib.SMTP
        if s.smtp_ssl:
            smtp = smtplib.SMTP_SSL(
                s.smtp_host,
                s.smtp_port,
                timeout=s.smtp_timeout_seconds,
                context=ssl.create_default_context(),
            )
        else:
            smtp = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds)
        with smtp:
            if s.smtp_starttls:
                smtp.starttls(context=ssl.create_default_context())
            if s.smtp_username and s.smtp_password:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(message.to_mime())

    async def send(self, message: EmailMessage) -> EmailSendResult:
        message_id = message.headers.get("Message-ID")
        if not message_id:
            raise EmailSendError("The message has no Message-ID.", permanent=True)
        try:
            await asyncio.to_thread(self._send, message)
        except smtplib.SMTPRecipientsRefused as exc:
            raise EmailSendError(f"Recipient refused: {exc.recipients}", permanent=True) from exc
        except smtplib.SMTPResponseException as exc:
            permanent = 500 <= exc.smtp_code < 600
            raise EmailSendError(
                f"SMTP {exc.smtp_code}: {exc.smtp_error!r}", permanent=permanent
            ) from exc
        except (OSError, smtplib.SMTPException) as exc:
            raise EmailSendError(f"SMTP unavailable: {exc}") from exc
        return EmailSendResult(provider=self.name, provider_message_id=message_id)


register_email_provider("smtp", SmtpProvider)
