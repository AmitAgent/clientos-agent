"""Google Places (New) discovery provider (2I).

One Text Search request returns up to 20 places *with* website and phone, so a run needs one
billable call per page instead of one details call per place. Asking for website or phone puts the
request on the Text Search Enterprise SKU; the field masks below are the minimum for the contract.

Cost control: every request, retries included, is charged against the run's budget *before* it
is sent. When the next request would exceed ``DISCOVERY_MAX_COST_USD`` the run stops and the
result is marked ``truncated``. Results are capped at ``min(quantity, DISCOVERY_MAX_RESULTS)``.

Terms: only ``place_id`` (``source_ref``) may be stored indefinitely. Other Places content has
caching limits; see docs/DISCOVERY_SETUP.md before saving results (2J). This module stores nothing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import Settings
from app.integrations.discovery.base import DiscoveryError, register_provider
from app.integrations.discovery.geo import bounding_box, distance_km
from app.schemas.discovery import (
    DiscoveredOrganization,
    DiscoveryCriteria,
    DiscoveryResult,
    SearchArea,
)

NAME = "google_places"
SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
DETAILS_URL = "https://places.googleapis.com/v1/places/{place_id}"
ATTRIBUTION = "Data from Google Maps"
MAX_PAGE_SIZE = 20

PLACE_FIELDS = (
    "id",
    "displayName",
    "formattedAddress",
    "addressComponents",
    "internationalPhoneNumber",
    "nationalPhoneNumber",
    "websiteUri",
    "primaryType",
    "primaryTypeDisplayName",
    "businessStatus",
)
SEARCH_FIELD_MASK = ",".join(f"places.{f}" for f in PLACE_FIELDS) + ",nextPageToken"
# Coordinates are asked for only to check the distance in an area search, and are never stored.
AREA_FIELD_MASK = SEARCH_FIELD_MASK + ",places.location"
DETAILS_FIELD_MASK = ",".join(PLACE_FIELDS)

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
Sleep = Callable[[float], Awaitable[None]]


class BudgetExhausted(Exception):
    pass


@dataclass
class Budget:
    max_cost_usd: float
    spent_usd: float = 0.0
    calls: int = 0

    def charge(self, cost: float) -> None:
        if self.spent_usd + cost > self.max_cost_usd + 1e-9:
            raise BudgetExhausted
        self.spent_usd += cost
        self.calls += 1


def build_query(criteria: DiscoveryCriteria) -> str:
    """ "private school CBSE in Patna, Bihar, India". An area search names no place: the
    rectangle says where, and a place name would narrow the results to that town."""
    what = " ".join([criteria.target_type or criteria.industry, *criteria.keywords])
    return what if criteria.area else f"{what} in {criteria.location}"


def in_area(place: dict[str, Any], area: SearchArea) -> bool:
    """Google can only restrict a search to a rectangle, so the circle is checked here."""
    point = place.get("location") or {}
    lat, lon = point.get("latitude"), point.get("longitude")
    if lat is None or lon is None:
        return False
    return distance_km(area.latitude, area.longitude, lat, lon) <= area.radius_km


def _component(place: dict[str, Any], *types: str) -> str | None:
    for wanted in types:
        for part in place.get("addressComponents") or []:
            if wanted in (part.get("types") or []):
                text = part.get("longText") or part.get("shortText")
                if text:
                    return str(text)
    return None


def _text(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("text")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def map_place(place: dict[str, Any], industry: str | None) -> DiscoveredOrganization | None:
    """Map one Places (New) place to the contract. Returns None for unusable or closed places."""
    place_id = place.get("id")
    name = _text(place.get("displayName"))
    if not place_id or not name:
        return None
    if place.get("businessStatus") == "CLOSED_PERMANENTLY":
        return None
    return DiscoveredOrganization(
        name=name[:300],
        source=NAME,
        source_ref=str(place_id)[:255],
        industry=industry,
        website=_text(place.get("websiteUri")),
        phone=_text(place.get("internationalPhoneNumber"))
        or _text(place.get("nationalPhoneNumber")),
        address=_text(place.get("formattedAddress")),
        city=_component(place, "locality", "postal_town", "administrative_area_level_3"),
        state=_component(place, "administrative_area_level_1"),
        country=_component(place, "country"),
        attribution=ATTRIBUTION,
        provider_category=_text(place.get("primaryTypeDisplayName"))
        or _text(place.get("primaryType")),
    )


def _error_message(response: httpx.Response) -> str:
    try:
        detail = response.json().get("error", {}).get("message")
    except ValueError:
        detail = None
    if response.status_code in (401, 403):
        hint = "Check GOOGLE_PLACES_API_KEY and that Places API (New) is enabled for it."
    else:
        hint = "The request was rejected."
    text = f"Google Places returned {response.status_code}. {hint}"
    return f"{text} ({detail})" if detail else text


class GooglePlacesProvider:
    name = NAME

    def __init__(
        self,
        api_key: str,
        *,
        max_cost_usd: float,
        max_results: int,
        search_cost_usd: float,
        details_cost_usd: float,
        region_code: str | None = None,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
        max_attempts: int = 3,
        base_delay_seconds: float = 0.5,
    ) -> None:
        if not api_key:
            raise DiscoveryError("Google Places discovery needs GOOGLE_PLACES_API_KEY.")
        self._api_key = api_key
        self._max_cost = max_cost_usd
        self._max_results = max_results
        self._search_cost = search_cost_usd
        self._details_cost = details_cost_usd
        self._region = region_code
        self._timeout = timeout_seconds
        self._transport = transport
        self._sleep = sleep
        self._max_attempts = max_attempts
        self._base_delay = base_delay_seconds

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self._transport, timeout=self._timeout)

    async def _request(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        field_mask: str,
        cost: float,
        budget: Budget,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {"X-Goog-Api-Key": self._api_key, "X-Goog-FieldMask": field_mask}
        for attempt in range(self._max_attempts):
            budget.charge(cost)  # raises BudgetExhausted before anything is sent
            last = attempt == self._max_attempts - 1
            try:
                response = await client.request(method, url, headers=headers, json=body)
            except httpx.TransportError as exc:
                if last:
                    raise DiscoveryError(
                        f"Cannot reach Google Places ({type(exc).__name__})."
                    ) from exc
            else:
                if response.status_code < 400:
                    data = response.json()
                    return data if isinstance(data, dict) else {}
                if response.status_code not in RETRY_STATUSES or last:
                    raise DiscoveryError(_error_message(response))
            await self._sleep(self._base_delay * 2**attempt)
        raise AssertionError("unreachable")

    async def discover(self, criteria: DiscoveryCriteria) -> DiscoveryResult:
        limit = min(criteria.quantity, self._max_results)
        budget = Budget(self._max_cost)
        body: dict[str, Any] = {
            "textQuery": build_query(criteria),
            "pageSize": min(MAX_PAGE_SIZE, limit),
            "languageCode": "en",
        }
        if self._region:
            body["regionCode"] = self._region.upper()
        area = criteria.area
        if area:
            body["locationRestriction"] = {"rectangle": bounding_box(area)}
            body["pageSize"] = MAX_PAGE_SIZE  # some results will fall outside the circle

        found: list[DiscoveredOrganization] = []
        seen: set[str] = set()
        truncated = False
        async with self._client() as client:
            while len(found) < limit:
                try:
                    data = await self._request(
                        client,
                        "POST",
                        SEARCH_URL,
                        AREA_FIELD_MASK if area else SEARCH_FIELD_MASK,
                        self._search_cost,
                        budget,
                        body,
                    )
                except BudgetExhausted:
                    truncated = True
                    break
                for place in data.get("places") or []:
                    if area and not in_area(place, area):
                        continue
                    org = map_place(place, criteria.industry)
                    if org is None or org.source_ref in seen:
                        continue
                    seen.add(org.source_ref)
                    found.append(org)
                    if len(found) == limit:
                        break
                token = data.get("nextPageToken")
                if not token:
                    break
                body = {**body, "pageToken": token}
        return DiscoveryResult(
            organizations=found,
            calls_made=budget.calls,
            estimated_cost_usd=round(budget.spent_usd, 4),
            truncated=truncated,
        )

    async def get_place(
        self, place_id: str, industry: str | None = None
    ) -> DiscoveredOrganization | None:
        """Fresh details for one stored place id, for example when the owner opens it (2J).

        One billable call, capped by the same per-run budget. Returns None for a closed place.
        """
        budget = Budget(self._max_cost)
        async with self._client() as client:
            try:
                data = await self._request(
                    client,
                    "GET",
                    DETAILS_URL.format(place_id=place_id),
                    DETAILS_FIELD_MASK,
                    self._details_cost,
                    budget,
                )
            except BudgetExhausted as exc:
                raise DiscoveryError(
                    "The discovery cost cap is lower than one details call."
                ) from exc
        return map_place(data, industry)


def _factory(settings: Settings) -> GooglePlacesProvider:
    key = settings.google_places_api_key
    if key is None or not key.get_secret_value().strip():
        raise DiscoveryError(
            "Google Places discovery needs GOOGLE_PLACES_API_KEY in backend/.env. "
            "See docs/DISCOVERY_SETUP.md."
        )
    return GooglePlacesProvider(
        key.get_secret_value().strip(),
        max_cost_usd=settings.discovery_max_cost_usd,
        max_results=settings.discovery_max_results,
        search_cost_usd=settings.google_places_search_cost_usd,
        details_cost_usd=settings.google_places_details_cost_usd,
        region_code=settings.default_phone_region,
        timeout_seconds=settings.google_places_timeout_seconds,
    )


register_provider(NAME, _factory)
