"""SSRF guard of the web fetcher (4A): URL normalization and address checks."""

import pytest

from app.core.config import Settings
from app.integrations.web.safety import UnsafeURL, check_target, is_public_address, parse_url


@pytest.mark.parametrize(
    ("url", "normalized"),
    [
        ("HTTPS://School.Example/About?x=1#team", "https://school.example/About?x=1"),
        ("http://school.example:80", "http://school.example/"),
        ("https://school.example:8443/a", "https://school.example:8443/a"),
        ("http://bücher.example/", "http://xn--bcher-kva.example/"),
        ("  https://school.example./  ", "https://school.example/"),
    ],
)
def test_urls_are_normalized(url, normalized):
    assert parse_url(url).url == normalized


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("file:///etc/passwd", "blocked_scheme"),
        ("ftp://school.example/", "blocked_scheme"),
        ("javascript:alert(1)", "blocked_scheme"),
        ("gopher://127.0.0.1:6379/", "blocked_scheme"),
        ("http://user:pass@school.example/", "invalid_url"),
        ("http:///nohost", "invalid_url"),
        ("http://school.example:99999/", "invalid_url"),
    ],
)
def test_bad_urls_are_rejected(url, code):
    with pytest.raises(UnsafeURL) as info:
        parse_url(url)
    assert info.value.code == code


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.5",
        "192.168.1.1",
        "169.254.169.254",  # cloud metadata
        "100.64.0.1",  # carrier-grade NAT
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fd00::1",
        "fe80::1",
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
    ],
)
def test_private_and_special_addresses_are_not_public(address):
    assert not is_public_address(address)


@pytest.mark.parametrize("address", ["93.184.215.14", "8.8.8.8", "2606:4700:4700::1111"])
def test_public_addresses(address):
    assert is_public_address(address)


async def resolve_to(*addresses):
    async def resolver(host):
        return list(addresses)

    return resolver


@pytest.mark.parametrize(
    ("url", "resolved", "code"),
    [
        ("http://127.0.0.1/", [], "blocked_address"),
        ("http://[::1]/", [], "blocked_address"),
        ("http://localhost/", ["127.0.0.1"], "blocked_address"),
        ("http://metadata.example/", ["169.254.169.254"], "blocked_address"),
        # One private address among public ones is enough to refuse.
        ("http://mixed.example/", ["93.184.215.14", "10.0.0.1"], "blocked_address"),
        ("http://school.example:8080/", ["93.184.215.14"], "blocked_port"),
        ("http://nowhere.example/", [], "dns_error"),
    ],
)
async def test_check_target_blocks(url, resolved, code):
    with pytest.raises(UnsafeURL) as info:
        await check_target(parse_url(url), await resolve_to(*resolved), [80, 443], False)
    assert info.value.code == code


async def test_check_target_returns_the_address_to_pin():
    address = await check_target(
        parse_url("https://school.example/"), await resolve_to("93.184.215.14"), [80, 443], False
    )
    assert address == "93.184.215.14"


def test_private_networks_cannot_be_allowed_in_production():
    with pytest.raises(ValueError, match="WEB_FETCH_ALLOW_PRIVATE_NETWORKS"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            app_env="production",
            jwt_secret="x" * 40,
            database_url="postgresql+asyncpg://u:p@h/d",
            redis_url="redis://h",
            field_encryption_keys="k",  # 15C: also required in production
            web_fetch_allow_private_networks=True,
        )
