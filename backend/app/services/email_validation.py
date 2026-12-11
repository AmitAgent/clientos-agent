"""Email address validation (9C): syntax, disposable domains, MX records, role mailboxes.

``check_address`` returns a validity (models/organization_contact.EmailValidity):

* ``invalid``: bad syntax, a disposable-mail domain, a domain with no MX record (or a "null MX",
  RFC 7505), or a domain that does not exist. The consent gate (8A) never sends to it.
* ``valid``: the syntax is fine and the domain accepts mail.
* ``unknown``: DNS did not answer in time; it is checked again later.

``role_account`` marks shared mailboxes (info@, office@, admissions@); it does not block, since
for many small organizations it is the only published address.

MX answers are cached per domain for ``EMAIL_MX_CACHE_TTL_SECONDS`` (both found and not found).
The resolver is replaceable (tests never touch the network).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from email_validator import EmailNotValidError, validate_email

from app.core.config import Settings
from app.models.organization_contact import EmailValidity, OrganizationContact

logger = logging.getLogger(__name__)

# Common throwaway-mail domains. Not complete; extend when one shows up in the data.
DISPOSABLE_DOMAINS = frozenset(
    {
        "10minutemail.com",
        "20minutemail.com",
        "discard.email",
        "dispostable.com",
        "emailondeck.com",
        "fakeinbox.com",
        "getairmail.com",
        "getnada.com",
        "guerrillamail.com",
        "guerrillamail.net",
        "guerrillamailblock.com",
        "maildrop.cc",
        "mailinator.com",
        "mailinator.net",
        "mailnesia.com",
        "mintemail.com",
        "mohmal.com",
        "mytemp.email",
        "sharklasers.com",
        "spamgourmet.com",
        "temp-mail.org",
        "tempail.com",
        "tempmail.com",
        "tempmailo.com",
        "throwawaymail.com",
        "trashmail.com",
        "yopmail.com",
        "yopmail.net",
    }
)

ROLE_LOCAL_PARTS = frozenset(
    {
        "accounts",
        "admin",
        "admissions",
        "billing",
        "careers",
        "contact",
        "enquiries",
        "enquiry",
        "feedback",
        "hello",
        "help",
        "hr",
        "info",
        "inquiries",
        "inquiry",
        "jobs",
        "mail",
        "marketing",
        "noreply",
        "no-reply",
        "office",
        "postmaster",
        "reception",
        "sales",
        "support",
        "team",
        "webmaster",
    }
)


class DnsTimeout(Exception):
    """The resolver did not answer; the result is unknown, not invalid."""


# domain -> the MX hosts, or [] when the domain has none or does not exist.
MxLookup = Callable[[str, float], Awaitable[list[str]]]


async def dns_mx(domain: str, timeout: float) -> list[str]:
    import dns.asyncresolver
    import dns.exception
    import dns.resolver

    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = timeout
    try:
        answer = await resolver.resolve(domain, "MX")
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers):
        return []
    except dns.exception.Timeout as exc:
        raise DnsTimeout(str(exc)) from exc
    return [str(r.exchange).rstrip(".") for r in answer]


_lookup: MxLookup = dns_mx
_cache: dict[str, tuple[float, list[str]]] = {}


def set_mx_lookup(lookup: MxLookup | None) -> None:
    """Replace the resolver (tests); None restores DNS. Clears the cache."""
    global _lookup
    _lookup = lookup or dns_mx
    _cache.clear()


async def mx_hosts(domain: str, settings: Settings) -> list[str]:
    now = time.monotonic()
    hit = _cache.get(domain)
    if hit and hit[0] > now:
        return hit[1]
    hosts = await _lookup(domain, settings.email_dns_timeout_seconds)
    _cache[domain] = (now + settings.email_mx_cache_ttl_seconds, hosts)
    return hosts


@dataclass(frozen=True)
class AddressCheck:
    validity: str
    reason: str | None
    role_account: bool
    normalized: str | None


async def check_address(address: str, settings: Settings) -> AddressCheck:
    try:
        parsed = validate_email(address, check_deliverability=False)
    except EmailNotValidError as exc:
        return AddressCheck(EmailValidity.INVALID.value, str(exc), False, None)
    local = parsed.local_part.lower()
    domain = parsed.domain.lower()
    role = local.split("+", 1)[0] in ROLE_LOCAL_PARTS
    normalized = f"{parsed.local_part}@{domain}"
    if domain in DISPOSABLE_DOMAINS or any(domain.endswith("." + d) for d in DISPOSABLE_DOMAINS):
        return AddressCheck(
            EmailValidity.INVALID.value, "Disposable email domain.", role, normalized
        )
    try:
        hosts = await mx_hosts(domain, settings)
    except DnsTimeout:
        return AddressCheck(EmailValidity.UNKNOWN.value, "DNS did not answer.", role, normalized)
    if not hosts or hosts == [""]:
        return AddressCheck(
            EmailValidity.INVALID.value,
            f"{domain} does not accept email (no MX record).",
            role,
            normalized,
        )
    return AddressCheck(EmailValidity.VALID.value, None, role, normalized)


async def validate_contact(contact: OrganizationContact, settings: Settings) -> AddressCheck | None:
    """Check the contact's email and store the result on it (no flush). None without an email."""
    if not contact.email:
        contact.email_validity = EmailValidity.UNKNOWN.value
        contact.email_validity_reason = None
        contact.email_role_account = False
        contact.email_checked_at = None
        return None
    result = await check_address(contact.email, settings)
    contact.email_validity = result.validity
    contact.email_validity_reason = result.reason
    contact.email_role_account = result.role_account
    contact.email_checked_at = datetime.now(UTC)
    logger.info(
        "email validated", extra={"contact_id": str(contact.id), "validity": result.validity}
    )
    return result
