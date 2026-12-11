"""Find an organization's own pages through the search tool (4B).

:func:`find_org_pages` builds a few queries from the organization's name and location, runs them
through a :class:`SearchRun` (so calls and cost are counted and capped), and returns de-duplicated
candidate URLs, each labelled:

* ``own_site`` — on the organization's website domain. When the organization has no website yet,
  the domain is *inferred* from the results (a non-directory domain whose name matches the
  organization's) and reported in ``inferred_domain`` for the owner to confirm; it is never saved.
* ``directory`` — a known directory, social network, map, job or review site. Useful for the owner
  but not the organization's own words, so research (4C/4D) should prefer ``own_site`` pages.
* ``other`` — anything else (news, partner sites, look-alike names).

This module never fetches pages and never writes to the database: crawling and claim extraction
are 4C and 4D.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.integrations.search.base import (
    SearchCapReached,
    SearchError,
    SearchProvider,
    SearchQuery,
    SearchRun,
)
from app.models.organization import Organization
from app.services.normalization import normalize_name, normalize_website

PageKind = Literal["own_site", "directory", "other"]

# Third-party sites that list or mention organizations. Matched on the domain and its subdomains.
DIRECTORY_DOMAINS = frozenset(
    {
        # Directories, listings and maps
        "justdial.com", "sulekha.com", "indiamart.com", "tradeindia.com", "yellowpages.com",
        "yelp.com", "tripadvisor.com", "tripadvisor.in", "google.com", "maps.google.com",
        "goo.gl", "bing.com", "mapquest.com", "foursquare.com", "zomato.com", "magicpin.in",
        # Education and health directories common for the target segments
        "edustoke.com", "uniapply.com", "schoolmykids.com", "shiksha.com", "collegedunia.com",
        "careers360.com", "getmyuni.com", "yellowslate.com", "ezyschooling.com", "practo.com",
        "lybrate.com", "credihealth.com",
        # Company registries and data sites
        "zaubacorp.com", "tofler.in", "thecompanycheck.com", "crunchbase.com", "dnb.com",
        # Social, video, jobs, reviews, encyclopedias, Q&A
        "facebook.com", "instagram.com", "linkedin.com", "twitter.com", "x.com", "youtube.com",
        "pinterest.com", "threads.net", "wikipedia.org", "quora.com", "reddit.com",
        "glassdoor.com", "glassdoor.co.in", "ambitionbox.com", "naukri.com", "indeed.com",
        "apna.co", "trustpilot.com", "mouthshut.com",
        # Test fixtures (fake provider)
        "directory.example",
    }
)  # fmt: skip

# Second-level suffixes under which the registrable domain has three labels (school.edu.in).
_TWO_LEVEL_SUFFIXES = frozenset(
    {
        "co.in", "ac.in", "edu.in", "org.in", "net.in", "gov.in", "nic.in", "res.in", "gen.in",
        "firm.in", "ind.in", "co.uk", "ac.uk", "org.uk", "com.au", "edu.au", "co.nz", "com.sg",
        "edu.sg", "com.my", "co.za", "com.br", "co.jp", "ac.jp",
    }
)  # fmt: skip

# Words too common in organization names to identify a domain on their own.
_GENERIC_WORDS = frozenset(
    {
        "the", "and", "of", "for", "in", "at", "a", "an", "pvt", "ltd", "private", "limited",
        "llp", "inc", "co", "company", "group", "services", "solutions", "india", "school",
        "public", "senior", "secondary", "high", "higher", "primary", "convent", "academy",
        "institute", "college", "university", "international", "global", "national", "clinic",
        "hospital", "centre", "center", "care", "health", "medical", "multispeciality",
        "coaching", "classes", "tuition", "foundation", "trust", "society", "official",
    }
)  # fmt: skip

_TRACKING_PARAMS = re.compile(r"^(utm_\w+|gclid|fbclid|msclkid|ref|ref_src)$", re.IGNORECASE)


@dataclass(frozen=True)
class OrgSearchTarget:
    """What the search needs to know about an organization."""

    name: str
    city: str | None = None
    state: str | None = None
    country: str | None = None
    domain: str | None = None  # normalized website domain without www, when known
    organization_id: uuid.UUID | None = None

    @classmethod
    def from_organization(cls, org: Organization) -> OrgSearchTarget:
        return cls(
            name=org.name,
            city=org.city,
            state=org.state,
            country=org.country,
            domain=org.normalized_domain,
            organization_id=org.id,
        )

    @classmethod
    def from_values(
        cls,
        name: str,
        *,
        city: str | None = None,
        state: str | None = None,
        country: str | None = None,
        website: str | None = None,
    ) -> OrgSearchTarget:
        domain = normalize_website(website)[1] if website else None
        return cls(name=name, city=city, state=state, country=country, domain=domain)


@dataclass
class CandidatePage:
    url: str
    title: str
    snippet: str
    domain: str
    kind: PageKind
    best_rank: int
    queries: list[str] = field(default_factory=list)


@dataclass
class OrgSearchResult:
    organization_id: uuid.UUID | None
    provider: str
    known_domain: str | None
    inferred_domain: str | None
    candidates: list[CandidatePage]
    queries_run: list[str]
    calls_made: int
    max_calls: int
    estimated_cost_usd: float
    truncated: bool  # stopped by the call cap before every planned query ran
    errors: list[str] = field(default_factory=list)

    @property
    def own_site_urls(self) -> list[str]:
        return [c.url for c in self.candidates if c.kind == "own_site"]


# --- URL and domain helpers -------------------------------------------------------------------


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".").removeprefix("www.")


def registrable_domain(host: str) -> str:
    """``admissions.sunrise.edu.in`` -> ``sunrise.edu.in``; ``www.example.com`` -> ``example.com``.

    An approximation without the full public suffix list, good enough for matching sites.
    """
    labels = host.lower().rstrip(".").removeprefix("www.").split(".")
    if len(labels) <= 2:
        return ".".join(labels)
    if ".".join(labels[-2:]) in _TWO_LEVEL_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def on_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def is_directory(host: str) -> bool:
    return any(on_domain(host, d) for d in DIRECTORY_DOMAINS)


def canonical_url(url: str) -> str:
    """Lowercase scheme and host, drop www, fragment, tracking parameters and a trailing slash."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().rstrip(".").removeprefix("www.")
    netloc = f"{host}:{parts.port}" if parts.port and parts.port not in (80, 443) else host
    query = urlencode(
        [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not _TRACKING_PARAMS.match(k)
        ]
    )
    path = parts.path.rstrip("/") or ""
    return urlunsplit((parts.scheme.lower(), netloc, path, query, ""))


def _name_tokens(name: str) -> tuple[list[str], str]:
    try:
        words = normalize_name(name).split()
    except ValueError:
        return [], ""
    distinctive = [w for w in words if len(w) >= 4 and w not in _GENERIC_WORDS]
    initials = "".join(w[0] for w in words if w not in {"the", "and", "of", "for"})
    return distinctive, initials


def domain_matches_name(domain: str, name: str) -> bool:
    """True when the domain's main label looks like it belongs to an organization with this name."""
    label = re.sub(r"[^a-z0-9]", "", registrable_domain(domain).split(".")[0])
    if not label:
        return False
    distinctive, initials = _name_tokens(name)
    if any(token in label for token in distinctive):
        return True
    if len(initials) >= 3 and label.startswith(initials):
        return True  # "Delhi Public School R K Puram" -> dpsrkp.net
    try:
        joined = normalize_name(name).replace(" ", "")
    except ValueError:
        return False
    return label == joined


# --- Queries ------------------------------------------------------------------------------------


def _location(target: OrgSearchTarget) -> str:
    return target.city or target.state or target.country or ""


def build_queries(target: OrgSearchTarget, max_results: int = 10) -> list[SearchQuery]:
    """Queries in the order they should run, most targeted first.

    * Website known: the organization's own domain first, then the open web for other pages.
    * Website unknown: the quoted name with its location, then an "official website" variant.
    """
    name = " ".join(target.name.split())
    where = _location(target)
    quoted = f'"{name}" {where}'.strip()
    queries: list[SearchQuery] = []
    if target.domain:
        queries.append(SearchQuery(name, max_results=max_results, include_domains=(target.domain,)))
        queries.append(SearchQuery(quoted, max_results=max_results))
    else:
        queries.append(SearchQuery(quoted, max_results=max_results))
        queries.append(SearchQuery(f"{quoted} official website", max_results=max_results))
    return queries


# --- Main entry point ---------------------------------------------------------------------------


def _infer_domain(target: OrgSearchTarget, hosts_in_order: Iterable[str]) -> str | None:
    for host in hosts_in_order:
        if not host or is_directory(host):
            continue
        domain = registrable_domain(host)
        if domain_matches_name(domain, target.name):
            return domain
    return None


async def find_org_pages(
    target: OrgSearchTarget | Organization,
    provider: SearchProvider,
    *,
    max_calls: int = 4,
    max_results: int = 10,
) -> OrgSearchResult:
    """Return candidate URLs for one organization, own pages first.

    Stops early once ``max_results`` own-site pages are found, and never sends more than
    ``max_calls`` requests (``truncated`` tells whether planned queries were skipped by the cap).
    A provider error on one query is recorded in ``errors`` and the other queries still run;
    if every query fails, the first error is raised.
    """
    if isinstance(target, Organization):
        target = OrgSearchTarget.from_organization(target)
    run = SearchRun(provider, max_calls=max_calls)
    seen: dict[str, CandidatePage] = {}
    order: list[str] = []
    errors: list[str] = []
    truncated = False
    first_error: SearchError | None = None

    queries = build_queries(target, max_results)
    for i, query in enumerate(queries):
        try:
            response = await run.search(query)
        except SearchCapReached:
            truncated = True
            break
        except SearchError as exc:
            first_error = first_error or exc
            errors.append(str(exc))
            continue
        for hit in response.hits:
            key = canonical_url(hit.url)
            host = host_of(hit.url)
            if not host:
                continue
            page = seen.get(key)
            if page is None:
                page = CandidatePage(
                    url=hit.url,
                    title=hit.title,
                    snippet=hit.snippet,
                    domain=host,
                    kind="other",
                    best_rank=hit.rank,
                )
                seen[key] = page
                order.append(key)
            page.best_rank = min(page.best_rank, hit.rank)
            if query.text not in page.queries:
                page.queries.append(query.text)
        own_domain = target.domain or _infer_domain(target, (seen[k].domain for k in order))
        own = sum(1 for k in order if own_domain and on_domain(seen[k].domain, own_domain))
        if own >= max_results and i < len(queries) - 1:
            break  # enough of the organization's own pages; save the remaining calls

    if first_error is not None and not seen and len(errors) == len(run.queries):
        raise first_error

    inferred = None if target.domain else _infer_domain(target, (seen[k].domain for k in order))
    own_domain = target.domain or inferred
    for page in seen.values():
        if own_domain and on_domain(page.domain, own_domain):
            page.kind = "own_site"
        elif is_directory(page.domain):
            page.kind = "directory"

    kind_order = {"own_site": 0, "other": 1, "directory": 2}
    candidates = sorted(
        (seen[k] for k in order),
        key=lambda p: (kind_order[p.kind], p.best_rank),
    )
    return OrgSearchResult(
        organization_id=target.organization_id,
        provider=provider.name,
        known_domain=target.domain,
        inferred_domain=inferred,
        candidates=candidates,
        queries_run=list(run.queries),
        calls_made=run.calls_made,
        max_calls=max_calls,
        estimated_cost_usd=round(run.estimated_cost_usd, 4),
        truncated=truncated,
        errors=errors,
    )
