"""Find one organization's own pages with the search tool (4B) and print the candidates.

    make search q="Delhi Public School R K Puram" c="New Delhi" [w=dpsrkp.net] [p=tavily]

Uses the real settings for the call cap and result count. Needs no database. With p=tavily it
spends Tavily credits (one per request); the fake provider is free and offline.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from app.core.config import get_settings
from app.integrations.search import SearchError, get_search_provider
from app.services.org_search import OrgSearchTarget, find_org_pages


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--city")
    parser.add_argument("--state")
    parser.add_argument("--website", help="known website, to search the organization's own domain")
    parser.add_argument("--provider", help="defaults to SEARCH_PROVIDER")
    args = parser.parse_args()

    settings = get_settings()
    try:
        provider = get_search_provider(args.provider or settings.search_provider, settings)
        target = OrgSearchTarget.from_values(
            args.name, city=args.city, state=args.state, website=args.website
        )
        result = await find_org_pages(
            target,
            provider,
            max_calls=settings.search_max_calls_per_run,
            max_results=settings.search_max_results,
        )
    except (SearchError, ValueError) as exc:
        print(f"Search failed: {exc}", file=sys.stderr)
        return 1

    print(f"Provider:   {result.provider}")
    print(f"Queries:    {' | '.join(result.queries_run)}")
    print(
        f"Calls:      {result.calls_made} of {result.max_calls} allowed, "
        f"~${result.estimated_cost_usd:.4f}{' (truncated by the cap)' if result.truncated else ''}"
    )
    print(
        f"Domain:     {result.known_domain or result.inferred_domain or 'not found'}"
        f"{' (inferred, confirm before saving)' if result.inferred_domain else ''}"
    )
    for error in result.errors:
        print(f"Error:      {error}")
    print("-" * 60)
    for page in result.candidates:
        print(f"[{page.kind:9}] #{page.best_rank:<2} {page.url}\n             {page.title[:90]}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
