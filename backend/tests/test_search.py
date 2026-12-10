"""Search tool (4B): provider contract, fake, Tavily adapter (mocked HTTP) and find_org_pages."""

import json
import uuid

import httpx
import pytest
from pydantic import SecretStr

from app.integrations.search import (
    SearchCapReached,
    SearchError,
    SearchHit,
    SearchQuery,
    SearchRun,
    UnknownSearchProviderError,
    available_search_providers,
    get_configured_search_provider,
    get_search_provider,
)
from app.integrations.search.fake import FakeSearchProvider
from app.integrations.search.tavily import SEARCH_URL, TavilySearchProvider, build_body
from app.models.organization import Organization
from app.services.org_search import (
    OrgSearchTarget,
    build_queries,
    canonical_url,
    domain_matches_name,
    find_org_pages,
    registrable_domain,
)

KEY = "tvly-test-key-123"


def hit(url: str, rank: int = 1, title: str = "t") -> SearchHit:
    return SearchHit(url=url, title=title, snippet="s", rank=rank)


async def no_sleep(_: float) -> None:
    return None


# --- Registry and fake provider -------------------------------------------------------------


def test_registry_lists_builtin_providers(settings):
    assert {"fake", "tavily"} <= set(available_search_providers())
    assert get_configured_search_provider(settings).name == "fake"


def test_unknown_provider_has_readable_error(settings):
    with pytest.raises(UnknownSearchProviderError, match="SEARCH_PROVIDER"):
        get_search_provider("nope", settings)


def test_tavily_factory_needs_key(settings):
    with pytest.raises(SearchError, match="TAVILY_API_KEY"):
        get_search_provider("tavily", settings)
    settings.tavily_api_key = SecretStr("   ")
    with pytest.raises(SearchError, match="TAVILY_API_KEY"):
        get_search_provider("tavily", settings)
    settings.tavily_api_key = SecretStr(KEY)
    assert get_search_provider("tavily", settings).name == "tavily"


async def test_fake_returns_fixed_urls():
    provider = FakeSearchProvider()
    query = SearchQuery('"Sunrise Public School" Patna')
    first = await provider.search(query)
    second = await provider.search(query)
    urls = [h.url for h in first.hits]
    assert urls == [
        "https://sunrise-public-school.example/",
        "https://sunrise-public-school.example/about",
        "https://sunrise-public-school.example/contact",
        "https://directory.example/listing/sunrise-public-school",
    ]
    assert urls == [h.url for h in second.hits]
    assert [h.rank for h in first.hits] == [1, 2, 3, 4]
    assert first.calls_made == 1 and first.estimated_cost_usd == 0


async def test_fake_honors_include_domains_and_max_results():
    provider = FakeSearchProvider()
    restricted = await provider.search(
        SearchQuery("Sunrise", include_domains=("sunrise.example",), max_results=2)
    )
    assert [h.url for h in restricted.hits] == [
        "https://sunrise.example/",
        "https://sunrise.example/about",
    ]


async def test_fake_scripted_responses():
    provider = FakeSearchProvider({"q": [hit("https://a.in/x"), hit("https://b.com/y", 2)]})
    assert [h.url for h in (await provider.search(SearchQuery("q"))).hits] == [
        "https://a.in/x",
        "https://b.com/y",
    ]
    assert (await provider.search(SearchQuery("other"))).hits == []


def test_query_validation():
    with pytest.raises(ValueError):
        SearchQuery("  ")
    with pytest.raises(ValueError):
        SearchQuery("x", max_results=0)


# --- SearchRun call counter -----------------------------------------------------------------


class CostlyFake(FakeSearchProvider):
    async def search(self, query):
        response = await super().search(query)
        response.estimated_cost_usd = 0.008
        return response


class FailingProvider:
    name = "failing"

    async def search(self, query):
        raise SearchError("boom")


async def test_search_run_counts_calls_and_cost_and_enforces_cap():
    run = SearchRun(CostlyFake(), max_calls=2)
    await run.search(SearchQuery("a"))
    await run.search(SearchQuery("b"))
    assert run.calls_made == 2
    assert run.estimated_cost_usd == pytest.approx(0.016)
    assert run.queries == ["a", "b"]
    with pytest.raises(SearchCapReached, match="SEARCH_MAX_CALLS_PER_RUN"):
        await run.search(SearchQuery("c"))
    assert run.calls_made == 2 and run.queries == ["a", "b"]


async def test_search_run_counts_failed_calls():
    run = SearchRun(FailingProvider(), max_calls=3)
    with pytest.raises(SearchError):
        await run.search(SearchQuery("a"))
    assert run.calls_made == 1


# --- Tavily adapter -------------------------------------------------------------------------


class FakeTavily:
    """Serves queued responses and records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        status, body = item
        return httpx.Response(status, json=body)


def tavily(server: FakeTavily, **kwargs) -> TavilySearchProvider:
    return TavilySearchProvider(
        KEY, transport=httpx.MockTransport(server), sleep=no_sleep, **kwargs
    )


TAVILY_OK = {
    "query": "q",
    "results": [
        {
            "title": " Sunrise  School ",
            "url": "https://sunriseschool.in/",
            "content": "Welcome",
            "score": 0.9,
        },
        {"title": "No url"},
        {"title": "Bad scheme", "url": "javascript:alert(1)", "content": ""},
        {
            "title": "About",
            "url": "https://sunriseschool.in/about",
            "content": "About us",
            "score": 0.7,
        },
    ],
    "response_time": 0.5,
}


async def test_tavily_maps_results_and_sends_key_in_header_only():
    server = FakeTavily((200, TAVILY_OK))
    response = await tavily(server, cost_per_call_usd=0.008).search(
        SearchQuery("Sunrise School Patna", max_results=5, include_domains=("sunriseschool.in",))
    )
    assert [(h.url, h.title, h.rank, h.score) for h in response.hits] == [
        ("https://sunriseschool.in/", "Sunrise School", 1, 0.9),
        ("https://sunriseschool.in/about", "About", 2, 0.7),
    ]
    assert response.calls_made == 1 and response.estimated_cost_usd == 0.008
    request = server.requests[0]
    assert str(request.url) == SEARCH_URL
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert KEY not in str(request.url)
    body = json.loads(request.content)
    assert body["search_depth"] == "basic"
    assert body["include_domains"] == ["sunriseschool.in"]
    assert body["max_results"] == 5
    assert "api_key" not in body


def test_tavily_body_caps_max_results():
    body = build_body(SearchQuery("x", max_results=50))
    assert body["max_results"] == 20
    assert "include_domains" not in body


async def test_tavily_retries_then_succeeds():
    server = FakeTavily(
        (429, {"detail": {"error": "slow down"}}), httpx.ConnectError("x"), (200, TAVILY_OK)
    )
    response = await tavily(server).search(SearchQuery("q"))
    assert len(server.requests) == 3
    assert response.calls_made == 3
    assert len(response.hits) == 2


async def test_tavily_gives_up_after_max_attempts():
    server = FakeTavily((503, {}), (503, {}))
    with pytest.raises(SearchError, match="Tavily returned 503"):
        await tavily(server, max_attempts=2).search(SearchQuery("q"))
    assert len(server.requests) == 2


@pytest.mark.parametrize(
    ("status", "message"),
    [(401, "TAVILY_API_KEY"), (432, "monthly reset"), (400, "rejected")],
)
async def test_tavily_errors_are_readable_and_not_retried(status, message):
    server = FakeTavily((status, {"detail": {"error": f"bad {KEY}"[:3]}}))
    with pytest.raises(SearchError, match=message) as info:
        await tavily(server).search(SearchQuery("q"))
    assert KEY not in str(info.value)
    assert len(server.requests) == 1


async def test_tavily_transport_error_is_readable():
    server = FakeTavily(httpx.ConnectError("x"))
    with pytest.raises(SearchError, match="Cannot reach Tavily"):
        await tavily(server, max_attempts=1).search(SearchQuery("q"))


# --- Helpers --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("www.example.com", "example.com"),
        ("admissions.sunrise.edu.in", "sunrise.edu.in"),
        ("dps.co.in", "dps.co.in"),
        ("a.b.example.org", "example.org"),
    ],
)
def test_registrable_domain(host, expected):
    assert registrable_domain(host) == expected


def test_canonical_url_drops_noise():
    assert (
        canonical_url("HTTPS://WWW.Site.in/About/?utm_source=x&id=2#top")
        == "https://site.in/About?id=2"
    )
    assert canonical_url("https://site.in/") == canonical_url("https://site.in")


@pytest.mark.parametrize(
    ("domain", "name", "expected"),
    [
        ("sunrisepublicschool.in", "Sunrise Public School", True),
        ("lotusclinic.com", "Lotus Family Clinic", True),
        ("dpsrkp.net", "Delhi Public School R K Puram", True),  # "delhi" missing, initials "dpsrkp"
        ("bigschoolportal.com", "Sunrise Public School", False),
        ("publicschool.in", "Public School", True),
    ],
)
def test_domain_matches_name(domain, name, expected):
    assert domain_matches_name(domain, name) is expected


def test_build_queries_with_and_without_domain():
    unknown = build_queries(OrgSearchTarget(name="Sunrise  School", city="Patna"))
    assert [q.text for q in unknown] == [
        '"Sunrise School" Patna',
        '"Sunrise School" Patna official website',
    ]
    assert all(not q.include_domains for q in unknown)

    known = build_queries(
        OrgSearchTarget(name="Sunrise School", state="Bihar", domain="sunrise.in")
    )
    assert known[0].include_domains == ("sunrise.in",)
    assert known[1].text == '"Sunrise School" Bihar'


def test_target_from_values_normalizes_website():
    target = OrgSearchTarget.from_values("X", website="https://www.Sunrise.in/home")
    assert target.domain == "sunrise.in"


# --- find_org_pages -------------------------------------------------------------------------


async def test_find_org_pages_with_fake_provider_defaults():
    result = await find_org_pages(
        OrgSearchTarget(name="Sunrise Public School", city="Patna"), FakeSearchProvider()
    )
    assert result.inferred_domain == "sunrise-public-school.example"
    assert result.own_site_urls == [
        "https://sunrise-public-school.example/",
        "https://sunrise-public-school.example/about",
        "https://sunrise-public-school.example/contact",
    ]
    assert result.candidates[-1].kind == "directory"
    assert result.calls_made == 2 and result.estimated_cost_usd == 0
    assert not result.truncated


async def test_find_org_pages_ranks_own_site_first_and_labels_kinds():
    q1 = '"Sunrise Public School" Patna'
    q2 = '"Sunrise Public School" Patna official website'
    provider = FakeSearchProvider(
        {
            q1: [
                hit("https://www.justdial.com/Patna/Sunrise", 1),
                hit("https://news.example.org/sunrise-wins", 2),
                hit("https://sunrisepublicschool.in/?utm_source=x", 3),
                hit("https://facebook.com/sunrise", 4),
            ],
            q2: [
                hit("https://sunrisepublicschool.in/", 1),  # duplicate after canonicalisation
                hit("https://admissions.sunrisepublicschool.in/apply", 2),
            ],
        }
    )
    result = await find_org_pages(
        OrgSearchTarget(name="Sunrise Public School", city="Patna"), provider
    )
    kinds = [(c.url, c.kind, c.best_rank) for c in result.candidates]
    assert kinds == [
        ("https://sunrisepublicschool.in/?utm_source=x", "own_site", 1),
        ("https://admissions.sunrisepublicschool.in/apply", "own_site", 2),
        ("https://news.example.org/sunrise-wins", "other", 2),
        ("https://www.justdial.com/Patna/Sunrise", "directory", 1),
        ("https://facebook.com/sunrise", "directory", 4),
    ]
    assert result.inferred_domain == "sunrisepublicschool.in"
    assert result.candidates[0].queries == [q1, q2]


async def test_find_org_pages_known_domain_searches_site_first_and_stops_early():
    own = [hit(f"https://lotus.in/p{i}", i) for i in range(1, 4)]
    provider = FakeSearchProvider({"Lotus Family Clinic": own})
    org = Organization(
        id=uuid.uuid4(),
        name="Lotus Family Clinic",
        normalized_name="lotus family clinic",
        normalized_domain="lotus.in",
        city="Pune",
    )
    result = await find_org_pages(org, provider, max_results=3)
    assert provider.queries[0].include_domains == ("lotus.in",)
    assert len(provider.queries) == 1  # three own pages found, second query skipped
    assert result.organization_id == org.id
    assert result.known_domain == "lotus.in" and result.inferred_domain is None
    assert result.own_site_urls == [h.url for h in own]
    assert result.calls_made == 1 and not result.truncated


async def test_find_org_pages_cap_truncates():
    result = await find_org_pages(
        OrgSearchTarget(name="Sunrise"), FakeSearchProvider(), max_calls=1
    )
    assert result.calls_made == 1
    assert result.truncated
    assert len(result.queries_run) == 1


async def test_find_org_pages_no_match_infers_nothing():
    provider = FakeSearchProvider(
        {'"Unique Org"': [hit("https://justdial.com/x"), hit("https://other.com/y", 2)]}
    )
    result = await find_org_pages(OrgSearchTarget(name="Unique Org"), provider)
    assert result.inferred_domain is None
    assert result.own_site_urls == []
    assert {c.kind for c in result.candidates} == {"directory", "other"}


class FlakyProvider(FakeSearchProvider):
    def __init__(self):
        super().__init__()
        self.calls = 0

    async def search(self, query):
        self.calls += 1
        if self.calls == 1:
            raise SearchError("Tavily returned 503.")
        return await super().search(query)


async def test_find_org_pages_keeps_going_after_one_error():
    result = await find_org_pages(OrgSearchTarget(name="Sunrise", city="Patna"), FlakyProvider())
    assert result.errors == ["Tavily returned 503."]
    assert result.calls_made == 2
    assert result.own_site_urls


async def test_find_org_pages_raises_when_every_query_fails():
    with pytest.raises(SearchError, match="boom"):
        await find_org_pages(OrgSearchTarget(name="Sunrise"), FailingProvider())
