"""Save the contact details that research finds as contacts of the organization.

``contacts_step`` runs after validation. It reads email addresses and phone numbers from the run's
``contact`` and ``people`` claims that quote a page of the organization's own site, and stores one
contact per address or number, with the page it came from and a verification status:

* ``found``: printed on the organization's own website, and nothing suggests it is someone else's.
  It counts as publicly listed, so an email may be drafted to it (a person still approves);
* ``needs_check``: found, but doubtful; ``verification_note`` says why. It is not marked as publicly
  listed, so the consent gate keeps outreach away from it until a person verifies it;
* ``verified``: a person checked it.

A contact that exists is never changed. Details that were erased, suppressed, or deleted or
corrected by a person are not saved again. Nothing here records an opt-in: WhatsApp, SMS and calls
still need one.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import phonenumbers
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.organization import Organization
from app.models.organization_contact import ContactVerification, OrganizationContact
from app.models.organization_profile import OrganizationProfile
from app.models.research_claim import ClaimStatus, ResearchClaim
from app.models.suppression_record import IdentifierType, SuppressionRecord
from app.services.email_validation import validate_contact
from app.services.normalization import normalize_email
from app.services.org_search import on_domain
from app.services.research_validation import email_tokens
from app.services.tenancy import scoped_select

if TYPE_CHECKING:
    from app.services.research import StepContext

SOURCE = "research"
CATEGORIES = ("contact", "people")
MAX_PER_RUN = 10
# Mailboxes small institutes really use. Another company's domain is often the web designer's.
FREE_MAIL = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "yahoo.in", "ymail.com",
    "rediffmail.com", "outlook.com", "hotmail.com", "live.com", "icloud.com", "zoho.com",
    "zohomail.in", "proton.me", "protonmail.com",
}  # fmt: skip
_FAX = re.compile(r"\bfax\b[^,;|/\n]*$", re.IGNORECASE)
# Flags of the validation step that mean the claim itself is unusable.
_UNUSABLE = {"excerpt_missing"}
# Flags about the other kind of detail in the same claim.
_NOT_ABOUT = {
    "email": {"conflicting_phone", "differs_from_record", "invalid_phone"},
    "phone": {"invalid_email"},
}


@dataclass
class Found:
    kind: str  # email | phone
    value: str
    source_url: str
    doubt: str | None = None


def fingerprint(value: str) -> str:
    """Remembers a dismissed address without keeping it."""
    return hashlib.sha256(value.encode()).hexdigest()


def phones_in(text: str, region: str) -> list[str]:
    numbers = []
    for match in phonenumbers.PhoneNumberMatcher(text, region):  # valid numbers only
        if not _FAX.search(text[: match.start]):
            numbers.append(
                phonenumbers.format_number(match.number, phonenumbers.PhoneNumberFormat.E164)
            )
    return numbers


def emails_in(text: str) -> list[str]:
    addresses = []
    for token in email_tokens(text):
        try:
            addresses.append(normalize_email(token.removeprefix("mailto:")))
        except ValueError:
            continue
    return addresses


def _doubt(
    claim: ResearchClaim, kind: str, value: str, domain: str | None, inferred: bool
) -> str | None:
    """Why the detail may not be this organization's own, or None."""
    if claim.status == ClaimStatus.CONFIRMED.value:
        return None  # a person already confirmed the statement
    if inferred:
        return "The website was found by search, not confirmed as this organization's."
    if claim.category == "people":
        return "Listed for a named person, not the office."
    if kind == "email":
        host = value.rsplit("@", 1)[1]
        if host not in FREE_MAIL and not (domain and on_domain(host, domain)):
            return "The address is on another domain, so it may belong to another company."
    for flag in claim.flags or []:
        if flag.get("code") not in _NOT_ABOUT[kind]:
            return str(flag.get("message") or "Research flagged this detail.")[:300]
    return None


def find_details(
    claims: list[ResearchClaim], *, domain: str | None, inferred: bool, region: str
) -> list[Found]:
    """Each address and number once, the least doubtful mention first."""
    found: dict[str, Found] = {}
    for claim in claims:
        if (
            claim.category not in CATEGORIES
            or claim.status not in (ClaimStatus.SOURCED.value, ClaimStatus.CONFIRMED.value)
            or not claim.source_url
            or not claim.source_excerpt
            or claim.edited
            or any(f.get("code") in _UNUSABLE for f in claim.flags or [])
        ):
            continue
        # Read from the quoted page text, never from the model's own wording.
        text = claim.source_excerpt
        details = [("email", v) for v in emails_in(text)]
        details += [("phone", v) for v in phones_in(text, region)]
        for kind, value in details:
            doubt = _doubt(claim, kind, value, domain, inferred)
            known = found.get(value)
            if known is None or (known.doubt and not doubt):
                found[value] = Found(kind, value, claim.source_url, doubt)
    return sorted(found.values(), key=lambda f: f.doubt is not None)


async def _blocked(session: AsyncSession, org: Organization, values: list[str]) -> set[str]:
    """Values that a person or a do-not-contact record already ruled out."""
    rows = await session.scalars(
        select(SuppressionRecord.value).where(
            SuppressionRecord.workspace_id == org.workspace_id,
            SuppressionRecord.identifier_type.in_(
                [IdentifierType.EMAIL.value, IdentifierType.PHONE.value]
            ),
            SuppressionRecord.value.in_(values),
            SuppressionRecord.removed_at.is_(None),
        )
    )
    return set(rows)


async def dismiss(session: AsyncSession, org: Organization, *values: str | None) -> None:
    """Remember that a person removed or corrected these, so research does not add them again."""
    profile = await session.scalar(
        scoped_select(OrganizationProfile, org.workspace_id).where(
            OrganizationProfile.organization_id == org.id
        )
    )
    if profile is not None:
        marks = [fingerprint(v) for v in values if v]
        profile.dismissed_contacts = sorted({*(profile.dismissed_contacts or []), *marks})


async def contacts_step(ctx: StepContext) -> None:
    from app.services.research import current_claims

    session, org, settings = ctx.session, ctx.organization, ctx.deps.settings
    claims = await current_claims(session, org.workspace_id, org.id, ctx.research.id)
    found = find_details(
        claims,
        domain=ctx.research.domain,
        inferred=ctx.research.domain_source == "search",
        region=settings.default_phone_region,
    )
    if not found:
        return
    existing = await session.scalars(
        scoped_select(OrganizationContact, org.workspace_id).where(
            OrganizationContact.organization_id == org.id
        )
    )
    known: set[str] = await _blocked(session, org, [f.value for f in found])
    for contact in existing:
        known |= {v for v in ((contact.email or "").lower(), contact.phone) if v}
    dismissed = set(ctx.profile.dismissed_contacts or [])
    new = [f for f in found if f.value not in known and fingerprint(f.value) not in dismissed]
    for item in new[:MAX_PER_RUN]:
        contact = OrganizationContact(
            workspace_id=org.workspace_id,
            organization_id=org.id,
            email=item.value if item.kind == "email" else None,
            phone=item.value if item.kind == "phone" else None,
            source=SOURCE,
            source_url=item.source_url,
            is_publicly_listed=item.doubt is None,
            verification_status=(
                ContactVerification.NEEDS_CHECK if item.doubt else ContactVerification.FOUND
            ).value,
            verification_note=item.doubt,
        )
        if contact.email:
            await validate_contact(contact, settings)
        session.add(contact)
    if len(new) > MAX_PER_RUN:
        ctx.warnings.append(
            f"Research found {len(new)} new contact details and saved the first {MAX_PER_RUN}. "
            "The others are listed under Research."
        )
    await session.flush()
