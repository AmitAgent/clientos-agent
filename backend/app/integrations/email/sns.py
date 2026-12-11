"""Amazon SNS message verification (9E, 9G).

SES posts bounces, complaints, deliveries and inbound mail through SNS. Every SNS message is signed
with an AWS certificate; ``verify`` rebuilds the canonical string, fetches the certificate from
``SigningCertURL`` (only ``https://sns.<region>.amazonaws.com/...pem``) and checks the RSA
signature (SignatureVersion 1: SHA1, 2: SHA256). Certificates are cached per URL.

A valid signature proves AWS sent it, not that it is ours: the webhook also requires the
``TopicArn`` to be one of ``SES_SNS_TOPIC_ARNS``.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlparse

import httpx
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

SNS_HOST = re.compile(r"^sns\.[a-z0-9-]+\.amazonaws\.com(\.cn)?$")

NOTIFICATION_KEYS = ("Message", "MessageId", "Subject", "Timestamp", "TopicArn", "Type")
SUBSCRIPTION_KEYS = (
    "Message",
    "MessageId",
    "SubscribeURL",
    "Timestamp",
    "Token",
    "TopicArn",
    "Type",
)


class SnsVerificationError(Exception):
    pass


CertFetcher = Callable[[str], Awaitable[bytes]]


async def fetch_certificate(url: str) -> bytes:
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.content


_fetch: CertFetcher = fetch_certificate
_certs: dict[str, rsa.RSAPublicKey] = {}


def set_certificate_fetcher(fetcher: CertFetcher | None) -> None:
    """Replace the certificate download (tests); None restores HTTPS. Clears the cache."""
    global _fetch
    _fetch = fetcher or fetch_certificate
    _certs.clear()


def is_aws_url(url: str, *, pem: bool = False) -> bool:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not SNS_HOST.match(parsed.hostname or ""):
        return False
    return parsed.path.endswith(".pem") if pem else True


def string_to_sign(message: dict[str, Any]) -> bytes:
    keys = NOTIFICATION_KEYS if message.get("Type") == "Notification" else SUBSCRIPTION_KEYS
    parts = []
    for key in keys:
        if key in message and message[key] is not None:
            parts.append(f"{key}\n{message[key]}\n")
    return "".join(parts).encode()


async def _public_key(url: str) -> rsa.RSAPublicKey:
    if url not in _certs:
        try:
            cert = x509.load_pem_x509_certificate(await _fetch(url))
        except (httpx.HTTPError, ValueError) as exc:
            raise SnsVerificationError(f"Could not load the signing certificate: {exc}") from exc
        key = cert.public_key()
        if not isinstance(key, rsa.RSAPublicKey):
            raise SnsVerificationError("The signing certificate is not RSA.")
        _certs[url] = key
    return _certs[url]


async def verify(message: dict[str, Any]) -> None:
    """Raise SnsVerificationError unless the message carries a valid AWS SNS signature."""
    url = str(message.get("SigningCertURL") or message.get("SigningCertUrl") or "")
    if not is_aws_url(url, pem=True):
        raise SnsVerificationError("The signing certificate is not on an AWS SNS host.")
    version = str(message.get("SignatureVersion", ""))
    algorithm: hashes.HashAlgorithm
    if version == "1":
        algorithm = hashes.SHA1()  # noqa: S303 - SNS SignatureVersion 1 is defined with SHA1
    elif version == "2":
        algorithm = hashes.SHA256()
    else:
        raise SnsVerificationError(f"Unknown SignatureVersion {version!r}.")
    try:
        signature = base64.b64decode(str(message.get("Signature", "")), validate=True)
    except ValueError as exc:
        raise SnsVerificationError("The signature is not base64.") from exc
    key = await _public_key(url)
    try:
        key.verify(signature, string_to_sign(message), padding.PKCS1v15(), algorithm)
    except InvalidSignature as exc:
        raise SnsVerificationError("The signature does not match.") from exc
