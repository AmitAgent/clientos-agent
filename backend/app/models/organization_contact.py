import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class EmailValidity(StrEnum):
    UNKNOWN = "unknown"
    VALID = "valid"
    INVALID = "invalid"
    RISKY = "risky"


class ConsentBasis(StrEnum):
    """Why we may contact this person (8A)."""

    UNKNOWN = "unknown"
    CONSENT = "consent"  # they asked or agreed to hear from us
    EXISTING_RELATIONSHIP = "existing_relationship"
    LEGITIMATE_INTEREST = "legitimate_interest"  # a published business contact, B2B


class ContactVerification(StrEnum):
    """Whether the email or phone is really this organization's (services/research_contacts.py)."""

    NOT_CHECKED = "not_checked"  # typed in or imported
    FOUND = "found"  # research read it on the organization's own website
    NEEDS_CHECK = "needs_check"  # research found it, but it may belong to someone else
    VERIFIED = "verified"  # a person checked it


class OrganizationContact(TenantScopedMixin, Model):
    __tablename__ = "organization_contacts"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str | None] = mapped_column(String(200), default=None)
    role: Mapped[str | None] = mapped_column(String(200), default=None)
    email: Mapped[str | None] = mapped_column(String(320), default=None)
    phone: Mapped[str | None] = mapped_column(String(50), default=None)
    source: Mapped[str] = mapped_column(String(50), default="manual")
    # The page research read it on, and why it needs a check.
    source_url: Mapped[str | None] = mapped_column(String(2000), default=None)
    verification_status: Mapped[str] = mapped_column(
        String(20),
        default=ContactVerification.NOT_CHECKED.value,
        server_default=ContactVerification.NOT_CHECKED.value,
    )
    verification_note: Mapped[str | None] = mapped_column(String(300), default=None)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    is_publicly_listed: Mapped[bool] = mapped_column(default=False)
    is_decision_maker: Mapped[bool] = mapped_column(default=False)
    email_validity: Mapped[str] = mapped_column(String(20), default=EmailValidity.UNKNOWN.value)
    # Address validation (9C): why it is not valid, a shared role mailbox (info@, office@), when
    # it was checked.
    email_validity_reason: Mapped[str | None] = mapped_column(String(300), default=None)
    email_role_account: Mapped[bool] = mapped_column(default=False, server_default="false")
    email_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # Consent (8A): the basis, and per channel True (opted in), False (opted out) or None (not
    # asked). An opt-out always wins; services/consent.py decides.
    consent_basis: Mapped[str] = mapped_column(
        String(30), default=ConsentBasis.UNKNOWN.value, server_default=ConsentBasis.UNKNOWN.value
    )
    email_opt_in: Mapped[bool | None] = mapped_column(default=None)
    whatsapp_opt_in: Mapped[bool | None] = mapped_column(default=None)
    sms_opt_in: Mapped[bool | None] = mapped_column(default=None)
    voice_opt_in: Mapped[bool | None] = mapped_column(default=None)
    # DND (16B): the last scrub of the phone number against the national Do Not Call registry:
    # unknown, clear or registered, and when. Promotional calls without explicit consent need a
    # recent "clear".
    # 17C, 17D: where the contact is on LinkedIn, and their Messenger / Instagram ids (page-scoped
    # ids Meta sends with their messages; set when an inbound message is linked to the contact).
    linkedin_url: Mapped[str | None] = mapped_column(String(500), default=None)
    messenger_id: Mapped[str | None] = mapped_column(String(100), default=None, index=True)
    instagram_id: Mapped[str | None] = mapped_column(String(100), default=None, index=True)
    dnd_status: Mapped[str] = mapped_column(String(20), default="unknown", server_default="unknown")
    dnd_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # 15C: set when the contact's personal data was erased; the row stays for references.
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
