"""Discovery contract (2H): criteria validation, the registry and the fake provider."""

import pytest
from pydantic import ValidationError

from app.core.config import get_settings
from app.integrations.discovery import (
    DiscoveryError,
    DiscoveryProvider,
    UnknownProviderError,
    available_providers,
    get_configured_provider,
    get_provider,
    register_provider,
)
from app.integrations.discovery.fake import FakeDiscoveryProvider
from app.schemas.discovery import MAX_QUANTITY, DiscoveryCriteria

SCHOOLS = DiscoveryCriteria(
    industry="Education", location="Patna, Bihar, India", target_type="private school", quantity=5
)


async def test_fake_provider_is_deterministic():
    provider = FakeDiscoveryProvider()
    first = await provider.discover(SCHOOLS)
    second = await provider.discover(SCHOOLS)
    assert first == second
    assert [o.name for o in first.organizations] == [o.name for o in second.organizations]


async def test_fake_provider_honours_the_contract():
    result = await FakeDiscoveryProvider().discover(SCHOOLS)
    orgs = result.organizations
    assert len(orgs) == 5
    assert all(o.source == "fake" for o in orgs)
    assert len({o.source_ref for o in orgs}) == 5
    assert len({o.name for o in orgs}) == 5
    assert all(o.city == "Patna" and o.industry == "Education" for o in orgs)
    assert all(o.website and o.website.endswith(".example") for o in orgs)
    assert all("Private School" in o.name for o in orgs)
    assert result.calls_made == 0 and result.estimated_cost_usd == 0 and not result.truncated


async def test_fake_results_ignore_case_and_spacing_but_not_meaning():
    provider = FakeDiscoveryProvider()
    base = await provider.discover(SCHOOLS)
    respelled = await provider.discover(
        SCHOOLS.model_copy(update={"location": "  patna,  bihar, INDIA "})
    )
    assert [o.source_ref for o in base.organizations] == [
        o.source_ref for o in respelled.organizations
    ]
    elsewhere = await provider.discover(SCHOOLS.model_copy(update={"location": "Gaya, Bihar"}))
    assert {o.source_ref for o in base.organizations}.isdisjoint(
        o.source_ref for o in elsewhere.organizations
    )


async def test_fake_provider_scales_to_the_maximum_quantity_with_unique_names():
    criteria = SCHOOLS.model_copy(update={"quantity": MAX_QUANTITY})
    result = await FakeDiscoveryProvider().discover(criteria)
    assert len({o.name for o in result.organizations}) == MAX_QUANTITY


async def test_a_smaller_quantity_is_a_prefix_of_a_larger_one():
    provider = FakeDiscoveryProvider()
    small = await provider.discover(SCHOOLS.model_copy(update={"quantity": 2}))
    large = await provider.discover(SCHOOLS)
    assert small.organizations == large.organizations[:2]


def test_unknown_provider_raises_a_clear_error():
    with pytest.raises(UnknownProviderError) as info:
        get_provider("google_placez", get_settings())
    message = str(info.value)
    assert "google_placez" in message
    assert "fake" in message
    assert "DISCOVERY_PROVIDER" in message
    assert isinstance(info.value, DiscoveryError)


def test_provider_comes_from_config():
    settings = get_settings().model_copy(update={"discovery_provider": "Fake"})
    provider = get_configured_provider(settings)
    assert isinstance(provider, FakeDiscoveryProvider)
    assert isinstance(provider, DiscoveryProvider)
    assert "fake" in available_providers()

    broken = get_settings().model_copy(update={"discovery_provider": "nope"})
    with pytest.raises(UnknownProviderError):
        get_configured_provider(broken)


def test_a_name_cannot_be_registered_twice():
    with pytest.raises(ValueError, match="already registered"):
        register_provider("fake", lambda settings: FakeDiscoveryProvider())


def test_criteria_validation():
    criteria = DiscoveryCriteria(
        industry=" Education ",
        location="Patna",
        target_type="  ",
        keywords=["CBSE", " cbse ", "", "  english   medium "],
    )
    assert criteria.industry == "Education"
    assert criteria.target_type is None
    assert criteria.keywords == ("CBSE", "english medium")
    assert criteria.quantity == 20

    for bad in (
        {"industry": "", "location": "Patna"},
        {"industry": "Education", "location": "   "},
        {"industry": "Education", "location": "Patna", "quantity": 0},
        {"industry": "Education", "location": "Patna", "quantity": MAX_QUANTITY + 1},
        {"industry": "Education", "location": "Patna", "keywords": ["x" * 51]},
        {"industry": "Education", "location": "Patna", "keywords": [f"k{i}" for i in range(11)]},
        {"industry": "Education", "location": "Patna", "radius": 5},
    ):
        with pytest.raises(ValidationError):
            DiscoveryCriteria(**bad)
