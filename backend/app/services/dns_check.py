"""Sending-domain authentication check (9F): SPF, DKIM, DMARC and the custom MAIL FROM MX for
Amazon SES. It reads DNS and reports; it never changes anything. Setup: docs/EMAIL_SETUP.md.

* SPF: exactly one ``v=spf1`` TXT record, including ``include:amazonses.com``. Checked on the
  custom MAIL FROM domain when one is given (that is the domain SPF is evaluated on), else on the
  sending domain.
* DKIM: for every Easy DKIM token in ``SES_DKIM_TOKENS``, ``<token>._domainkey.<domain>`` is a
  CNAME to ``<token>.dkim.amazonses.com``. Without tokens the result is ``unknown``.
* DMARC: a ``v=DMARC1`` TXT record at ``_dmarc.<domain>``; ``p=none`` passes with a note.
* MAIL FROM MX: ``feedback-smtp.<SES_REGION>.amazonses.com``.

Statuses: ``ok``, ``missing``, ``invalid``, ``unknown`` (DNS did not answer, or nothing to check).
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from app.core.config import Settings


class DnsTimeout(Exception):
    pass


# (name, record type, timeout) -> record texts ([] when there are none)
Lookup = Callable[[str, str, float], Awaitable[list[str]]]


async def dns_lookup(name: str, rdtype: str, timeout: float) -> list[str]:
    import dns.asyncresolver
    import dns.exception
    import dns.resolver

    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = timeout
    try:
        answer = await resolver.resolve(name, rdtype)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers):
        return []
    except dns.exception.Timeout as exc:
        raise DnsTimeout(str(exc)) from exc
    out = []
    for record in answer:
        if rdtype == "TXT":
            out.append(b"".join(record.strings).decode(errors="replace"))
        elif rdtype == "MX":
            out.append(str(record.exchange).rstrip(".").lower())
        else:
            out.append(str(record.target).rstrip(".").lower())
    return out


_lookup: Lookup = dns_lookup


def set_lookup(lookup: Lookup | None) -> None:
    """Replace DNS (tests); None restores it."""
    global _lookup
    _lookup = lookup or dns_lookup


@dataclass
class RecordCheck:
    record: str
    host: str
    status: str
    expected: str
    found: list[str] = field(default_factory=list)
    detail: str | None = None


@dataclass
class DomainReport:
    domain: str
    mail_from: str | None
    ok: bool
    records: list[RecordCheck]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


async def _get(name: str, rdtype: str, settings: Settings) -> list[str] | None:
    try:
        return await _lookup(name, rdtype, settings.email_dns_timeout_seconds)
    except DnsTimeout:
        return None


async def _spf(host: str, settings: Settings) -> RecordCheck:
    expected = "v=spf1 include:amazonses.com ~all"
    found = await _get(host, "TXT", settings)
    if found is None:
        return RecordCheck("spf", host, "unknown", expected, detail="DNS did not answer.")
    spf = [t for t in found if t.lower().startswith("v=spf1")]
    if not spf:
        return RecordCheck("spf", host, "missing", expected)
    if len(spf) > 1:
        return RecordCheck(
            "spf", host, "invalid", expected, spf, "More than one SPF record: merge them into one."
        )
    if "include:amazonses.com" not in spf[0].lower():
        return RecordCheck("spf", host, "invalid", expected, spf, "Add include:amazonses.com.")
    return RecordCheck("spf", host, "ok", expected, spf)


async def _dkim(domain: str, settings: Settings) -> list[RecordCheck]:
    tokens = settings.ses_dkim_token_list
    if not tokens:
        return [
            RecordCheck(
                "dkim",
                f"<token>._domainkey.{domain}",
                "unknown",
                "<token>.dkim.amazonses.com",
                detail="Set SES_DKIM_TOKENS to the three Easy DKIM tokens from the SES console.",
            )
        ]
    checks = []
    for token in tokens:
        host = f"{token}._domainkey.{domain}"
        expected = f"{token}.dkim.amazonses.com"
        found = await _get(host, "CNAME", settings)
        if found is None:
            checks.append(RecordCheck("dkim", host, "unknown", expected, detail="No answer."))
        elif not found:
            checks.append(RecordCheck("dkim", host, "missing", expected))
        elif expected not in found:
            checks.append(RecordCheck("dkim", host, "invalid", expected, found))
        else:
            checks.append(RecordCheck("dkim", host, "ok", expected, found))
    return checks


async def _dmarc(domain: str, settings: Settings) -> RecordCheck:
    host = f"_dmarc.{domain}"
    expected = f"v=DMARC1; p=none; rua=mailto:dmarc@{domain}"
    found = await _get(host, "TXT", settings)
    if found is None:
        return RecordCheck("dmarc", host, "unknown", expected, detail="DNS did not answer.")
    dmarc = [t for t in found if t.replace(" ", "").lower().startswith("v=dmarc1")]
    if not dmarc:
        return RecordCheck("dmarc", host, "missing", expected)
    policy = re.search(r"\bp=(\w+)", dmarc[0], re.IGNORECASE)
    if policy is None:
        return RecordCheck("dmarc", host, "invalid", expected, dmarc, "No p= policy.")
    note = None
    if policy.group(1).lower() == "none":
        note = "Monitoring only (p=none). Move to p=quarantine once reports look clean."
    return RecordCheck("dmarc", host, "ok", expected, dmarc, note)


async def _mail_from_mx(mail_from: str, settings: Settings) -> RecordCheck:
    expected = f"feedback-smtp.{settings.ses_region}.amazonses.com"
    found = await _get(mail_from, "MX", settings)
    if found is None:
        return RecordCheck("mail_from_mx", mail_from, "unknown", expected, detail="No answer.")
    if not found:
        return RecordCheck("mail_from_mx", mail_from, "missing", expected)
    status = "ok" if expected in found else "invalid"
    return RecordCheck("mail_from_mx", mail_from, status, expected, found)


async def check_domain(
    domain: str, settings: Settings, *, mail_from: str | None = None
) -> DomainReport:
    domain = domain.strip().lower().rstrip(".")
    mail_from = mail_from.strip().lower().rstrip(".") if mail_from else None
    records = [
        await _spf(mail_from or domain, settings),
        *await _dkim(domain, settings),
        await _dmarc(domain, settings),
    ]
    if mail_from:
        records.append(await _mail_from_mx(mail_from, settings))
    return DomainReport(
        domain=domain,
        mail_from=mail_from,
        ok=all(r.status == "ok" for r in records),
        records=records,
    )
