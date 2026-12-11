"""Email providers (9A, 9B). See base.py for the contract. Importing this package registers the
real adapters (smtp, ses); the fake one is registered by tests."""

from app.integrations.email import ses, smtp  # noqa: F401  registers the providers
from app.integrations.email.base import (
    DeliveryEvent,
    EmailMessage,
    EmailProvider,
    EmailSendError,
    EmailSendResult,
    email_provider_names,
    get_email_provider,
    register_email_provider,
)

__all__ = [
    "DeliveryEvent",
    "EmailMessage",
    "EmailProvider",
    "EmailSendError",
    "EmailSendResult",
    "email_provider_names",
    "get_email_provider",
    "register_email_provider",
]
