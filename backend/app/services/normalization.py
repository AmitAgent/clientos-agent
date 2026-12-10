"""Normalization helpers (2B). Each raises ValueError with a user-facing message."""

import ipaddress
import re
import unicodedata
from urllib.parse import urlsplit

import phonenumbers

_HOST_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_name(raw: str) -> str:
    """Lowercase, strip punctuation and collapse spaces. Used for search and (later) duplicates."""
    text = unicodedata.normalize("NFKC", raw).casefold()
    text = re.sub(r"[^\w]+", " ", text)
    result = " ".join(text.split())
    if not result:
        raise ValueError("Name must contain letters or digits.")
    return result


def normalize_website(raw: str) -> tuple[str, str]:
    """Return (website with scheme, normalized domain without www)."""
    message = "Website is not a valid URL."
    value = raw.strip()
    if not value or any(ch.isspace() for ch in value):
        raise ValueError(message)
    if "://" not in value:
        value = f"https://{value}"
    try:
        parts = urlsplit(value)
        host = parts.hostname
        _ = parts.port
    except ValueError as exc:
        raise ValueError(message) from exc
    if parts.scheme not in {"http", "https"} or not host or parts.username or parts.password:
        raise ValueError(message)
    try:
        host = host.lower().rstrip(".").encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError(message) from exc
    if host.startswith("www."):
        host = host[4:]
    labels = host.split(".")
    if (
        len(labels) < 2
        or len(host) > 253
        or labels[-1].isdigit()
        or not all(_HOST_LABEL.match(label) for label in labels)
    ):
        raise ValueError(message)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return value, host
    raise ValueError(message)


def normalize_phone(raw: str, default_region: str) -> str:
    """Return the number in E.164 form. Numbers without a + use default_region."""
    message = "Phone number is not valid."
    try:
        number = phonenumbers.parse(raw.strip(), default_region)
    except phonenumbers.NumberParseException as exc:
        raise ValueError(message) from exc
    if not phonenumbers.is_valid_number(number):
        raise ValueError(message)
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def normalize_email(raw: str) -> str:
    value = raw.strip().lower()
    if len(value) > 320 or not _EMAIL.match(value):
        raise ValueError("Email address is not valid.")
    return value
