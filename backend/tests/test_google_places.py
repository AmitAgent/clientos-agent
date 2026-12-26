"""Google Places provider (2I) against a mocked HTTP transport. No network, no cost."""

import json

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import get_settings
from app.integrations.discovery import DiscoveryError, get_provider
from app.integrations.discovery.geo import bounding_box, distance_km
from app.integrations.discovery.google_places import (
    ATTRIBUTION,
    SEARCH_FIELD_MASK,
    GooglePlacesProvider,
    build_query,
    map_place,
)
from app.schemas.discovery import DiscoveryCriteria, SearchArea

KEY = "test-key-123"
CRITERIA = DiscoveryCriteria(
    industry="Education",
    location="Patna, Bihar, India",
    target_type="private school",
    keywords=["CBSE"],
    quantity=5,
)


def place(i: int, **extra):
    data = {
        "id": f"ChIJplace{i}",
        "displayName": {"text": f"School {i}", "languageCode": "en"},
        "formattedAddress": f"{i} Boring Road, Patna, Bihar 800001, India",
        "addressComponents": [
            {"longText": "Patna", "shortText": "Patna", "types": ["locality", "political"]},
            {"longText": "Bihar", "shortText": "BR", "types": ["administrative_area_level_1"]},
            {"longText": "India", "shortText": "IN", "types": ["country", "political"]},
        ],
        "internationalPhoneNumber": f"+91 612 222 {1000 + i}",
        "websiteUri": f"https://school{i}.in/",
        "primaryType": "school",
        "primaryTypeDisplayName": {"text": "School", "languageCode": "en"},
        "businessStatus": "OPERATIONAL",
    }
    data.update(extra)
    return data


class FakeGoogle:
    """Serves queued responses and records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, httpx.Response):
            return item
        return httpx.Response(200, json=item)

    def bodies(self):
        return [json.loads(r.content) for r in self.requests]


def provider(google: FakeGoogle, **overrides) -> GooglePlacesProvider:
    options = {
        "max_cost_usd": 1.0,
        "max_results": 60,
        "search_cost_usd": 0.035,
        "details_cost_usd": 0.02,
        "region_code": "in",
    }
    options.update(overrides)
    sleeps: list[float] = []

    async def no_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    p = GooglePlacesProvider(KEY, transport=httpx.MockTransport(google), sleep=no_sleep, **options)
    p.sleeps = sleeps  # type: ignore[attr-defined]
    return p


def test_query_combines_type_keywords_and_location():
    assert build_query(CRITERIA) == "private school CBSE in Patna, Bihar, India"
    plain = DiscoveryCriteria(industry="Healthcare", location="Gaya")
    assert build_query(plain) == "Healthcare in Gaya"


def test_mapping_to_the_contract():
    org = map_place(place(1), "Education")
    assert org is not None
    assert org.name == "School 1"
    assert org.source == "google_places"
    assert org.source_ref == "ChIJplace1"
    assert org.website == "https://school1.in/"
    assert org.phone == "+91 612 222 1001"
    assert (org.city, org.state, org.country) == ("Patna", "Bihar", "India")
    assert org.address.startswith("1 Boring Road")
    assert org.industry == "Education"
    assert org.provider_category == "School"
    assert org.attribution == ATTRIBUTION


def test_mapping_handles_missing_and_closed_places():
    sparse = map_place({"id": "x", "displayName": {"text": "Only Name"}}, None)
    assert sparse is not None
    assert (sparse.website, sparse.phone, sparse.city) == (None, None, None)
    national = map_place(
        place(2, internationalPhoneNumber=None, nationalPhoneNumber="0612 222 1002"), None
    )
    assert national.phone == "0612 222 1002"
    assert map_place({"displayName": {"text": "No id"}}, None) is None
    assert map_place({"id": "x", "displayName": {"text": "  "}}, None) is None
    assert map_place(place(3, businessStatus="CLOSED_PERMANENTLY"), None) is None
    assert map_place(place(4, businessStatus="CLOSED_TEMPORARILY"), None) is not None


async def test_search_request_is_minimal_and_authenticated():
    google = FakeGoogle({"places": [place(i) for i in range(5)]})
    result = await provider(google).discover(CRITERIA)

    assert len(result.organizations) == 5
    (request,) = google.requests
    assert request.url == "https://places.googleapis.com/v1/places:searchText"
    assert request.headers["X-Goog-Api-Key"] == KEY
    assert request.headers["X-Goog-FieldMask"] == SEARCH_FIELD_MASK
    assert "places.reviews" not in SEARCH_FIELD_MASK and "places.photos" not in SEARCH_FIELD_MASK
    assert KEY not in str(request.url)
    assert google.bodies()[0] == {
        "textQuery": "private school CBSE in Patna, Bihar, India",
        "pageSize": 5,
        "languageCode": "en",
        "regionCode": "IN",
    }
    assert result.calls_made == 1
    assert result.estimated_cost_usd == 0.035
    assert not result.truncated


async def test_pages_until_quantity_and_skips_duplicates_and_closed():
    criteria = CRITERIA.model_copy(update={"quantity": 25})
    google = FakeGoogle(
        {
            "places": [place(i) for i in range(19)]
            + [place(99, businessStatus="CLOSED_PERMANENTLY")],
            "nextPageToken": "page-2",
        },
        {"places": [place(0)] + [place(i) for i in range(19, 40)], "nextPageToken": "page-3"},
    )
    result = await provider(google).discover(criteria)

    refs = [o.source_ref for o in result.organizations]
    assert len(refs) == 25 and len(set(refs)) == 25
    assert "ChIJplace99" not in refs
    first, second = google.bodies()
    assert first["pageSize"] == second["pageSize"] == 20
    assert "pageToken" not in first and second["pageToken"] == "page-2"
    assert second["textQuery"] == first["textQuery"]
    assert result.calls_made == 2  # page 3 is never requested: the quantity is met


async def test_stops_when_google_has_no_more_pages():
    criteria = CRITERIA.model_copy(update={"quantity": 50})
    google = FakeGoogle({"places": [place(i) for i in range(3)]})
    result = await provider(google).discover(criteria)
    assert len(result.organizations) == 3
    assert result.calls_made == 1 and not result.truncated


async def test_max_results_caps_the_quantity():
    criteria = CRITERIA.model_copy(update={"quantity": 100})
    google = FakeGoogle({"places": [place(i) for i in range(20)], "nextPageToken": "next"})
    result = await provider(google, max_results=7).discover(criteria)
    assert len(result.organizations) == 7
    assert google.bodies()[0]["pageSize"] == 7
    assert result.calls_made == 1


async def test_cost_cap_stops_the_run_before_overspending():
    criteria = CRITERIA.model_copy(update={"quantity": 60})
    pages = [
        {"places": [place(p * 20 + i) for i in range(20)], "nextPageToken": f"t{p}"}
        for p in range(3)
    ]
    google = FakeGoogle(*pages)
    # 0.08 allows two calls of 0.035 (0.07) but not a third (0.105).
    result = await provider(google, max_cost_usd=0.08).discover(criteria)

    assert len(google.requests) == 2
    assert len(result.organizations) == 40
    assert result.calls_made == 2
    assert result.estimated_cost_usd == 0.07
    assert result.truncated


async def test_a_cap_below_one_call_sends_nothing():
    google = FakeGoogle()
    result = await provider(google, max_cost_usd=0.01).discover(CRITERIA)
    assert google.requests == []
    assert result.organizations == [] and result.truncated and result.calls_made == 0


async def test_retries_with_backoff_and_counts_every_attempt():
    google = FakeGoogle(
        httpx.Response(429, json={"error": {"message": "Quota"}}),
        httpx.ConnectError("boom"),
        {"places": [place(1)]},
    )
    p = provider(google)
    result = await p.discover(CRITERIA)
    assert [o.source_ref for o in result.organizations] == ["ChIJplace1"]
    assert p.sleeps == [0.5, 1.0]
    assert result.calls_made == 3
    assert result.estimated_cost_usd == 0.105


async def test_retries_also_respect_the_cost_cap():
    google = FakeGoogle(httpx.Response(503), httpx.Response(503), {"places": [place(1)]})
    result = await provider(google, max_cost_usd=0.07).discover(CRITERIA)
    assert len(google.requests) == 2
    assert result.truncated and result.organizations == []


async def test_gives_up_after_the_last_attempt():
    google = FakeGoogle(httpx.Response(500), httpx.Response(502), httpx.Response(503))
    with pytest.raises(DiscoveryError, match="returned 503"):
        await provider(google).discover(CRITERIA)


async def test_auth_errors_are_not_retried_and_never_leak_the_key():
    google = FakeGoogle(
        httpx.Response(
            403, json={"error": {"message": "API key not valid.", "status": "PERMISSION_DENIED"}}
        )
    )
    with pytest.raises(DiscoveryError) as info:
        await provider(google).discover(CRITERIA)
    assert len(google.requests) == 1
    message = str(info.value)
    assert "GOOGLE_PLACES_API_KEY" in message and "API key not valid." in message
    assert KEY not in message


async def test_get_place_fetches_fresh_details_with_one_call():
    google = FakeGoogle(place(7))
    org = await provider(google).get_place("ChIJplace7", "Education")
    (request,) = google.requests
    assert request.method == "GET"
    assert request.url == "https://places.googleapis.com/v1/places/ChIJplace7"
    assert not request.headers["X-Goog-FieldMask"].startswith("places.")
    assert org is not None and org.name == "School 7" and org.industry == "Education"


def test_factory_requires_a_key_and_reads_settings():
    settings = get_settings().model_copy(update={"google_places_api_key": None})
    with pytest.raises(DiscoveryError, match="GOOGLE_PLACES_API_KEY"):
        get_provider("google_places", settings)

    configured = get_settings().model_copy(
        update={
            "google_places_api_key": SecretStr(" abc "),
            "discovery_max_cost_usd": 0.2,
            "discovery_max_results": 15,
        }
    )
    p = get_provider("google_places", configured)
    assert isinstance(p, GooglePlacesProvider)
    assert p._api_key == "abc"
    assert p._max_cost == 0.2 and p._max_results == 15


# --- Area search -------------------------------------------------------------------------------

BIRAUL = SearchArea(latitude=25.95, longitude=86.25, radius_km=10)


def at(i: int, latitude: float, longitude: float):
    return place(i, location={"latitude": latitude, "longitude": longitude})


def test_the_bounding_box_encloses_the_circle():
    box = bounding_box(BIRAUL)
    low, high = box["low"], box["high"]
    for lat, lon in (
        (low["latitude"], BIRAUL.longitude),
        (high["latitude"], BIRAUL.longitude),
        (BIRAUL.latitude, low["longitude"]),
        (BIRAUL.latitude, high["longitude"]),
    ):
        assert 10 <= distance_km(BIRAUL.latitude, BIRAUL.longitude, lat, lon) < 10.3


def test_the_bounding_box_can_cross_the_date_line():
    box = bounding_box(SearchArea(latitude=0, longitude=179.99, radius_km=10))
    assert box["low"]["longitude"] > 0 > box["high"]["longitude"] >= -180


async def test_area_search_restricts_the_request_and_drops_places_outside_the_circle():
    corner = bounding_box(BIRAUL)["high"]  # inside the rectangle, outside the circle
    google = FakeGoogle(
        {
            "places": [
                at(1, 25.96, 86.26),
                at(2, corner["latitude"], corner["longitude"]),
                place(3),  # no coordinates: the distance cannot be checked
            ],
            "nextPageToken": "more",
        },
        {"places": [at(4, 25.9, 86.25)]},
    )
    criteria = CRITERIA.model_copy(update={"area": BIRAUL})
    result = await provider(google).discover(criteria)

    assert [o.source_ref for o in result.organizations] == ["ChIJplace1", "ChIJplace4"]
    first, second = google.bodies()
    assert first["textQuery"] == "private school CBSE"
    assert first["locationRestriction"] == {"rectangle": bounding_box(BIRAUL)}
    assert second == {**first, "pageToken": "more"}
    assert google.requests[0].headers["X-Goog-FieldMask"].endswith(",places.location")


@pytest.mark.parametrize(
    "bad", [{"latitude": 95}, {"longitude": 181}, {"radius_km": 0}, {"radius_km": 51}]
)
def test_impossible_areas_are_refused(bad):
    with pytest.raises(ValidationError):
        SearchArea(**{**BIRAUL.model_dump(), **bad})
