import pytest

from app.services.normalization import (
    normalize_email,
    normalize_name,
    normalize_phone,
    normalize_website,
)


def test_normalize_name_strips_punctuation_and_case():
    assert normalize_name("  ACME,  Inc.  ") == "acme inc"


def test_normalize_name_rejects_symbols_only():
    with pytest.raises(ValueError):
        normalize_name("!!!")


def test_website_gets_a_scheme_and_a_bare_domain():
    assert normalize_website("Acme.com/about") == ("https://Acme.com/about", "acme.com")
    assert normalize_website("https://www.Acme.com")[1] == "acme.com"
    assert normalize_website("http://sub.acme.co.uk:8080/x")[1] == "sub.acme.co.uk"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "not a url",
        "localhost",
        "acme",
        "ftp://acme.com",
        "http://192.168.1.1",
        "https://user:pw@acme.com",
        "http://-bad.com",
    ],
)
def test_invalid_websites_are_rejected(bad):
    with pytest.raises(ValueError):
        normalize_website(bad)


def test_phone_is_normalized_to_e164():
    assert normalize_phone("650 253 0000", "US") == "+16502530000"
    assert normalize_phone("+1 650 253 0000", "IN") == "+16502530000"


@pytest.mark.parametrize("bad", ["12345", "abc", ""])
def test_invalid_phones_are_rejected(bad):
    with pytest.raises(ValueError):
        normalize_phone(bad, "IN")


def test_email_is_lowercased_and_validated():
    assert normalize_email(" Ann@Acme.COM ") == "ann@acme.com"
    for bad in ("not-an-email", "a@b", "a b@c.com"):
        with pytest.raises(ValueError):
            normalize_email(bad)
