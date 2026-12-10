"""Fetch one public page with the web fetch tool (4A) and print what was extracted.

    make fetch u=https://example.com/ [force=1]

Uses the real settings: robots.txt, the SSRF guard, limits, and the fetched_pages cache (needs the
database from make infra-up and make db-migrate).
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from app.integrations.web import FetchError, get_web_fetcher


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--force", action="store_true", help="ignore the cache")
    parser.add_argument("--chars", type=int, default=1500, help="how much text to print")
    args = parser.parse_args()
    try:
        page = await get_web_fetcher().fetch_page(args.url, force=args.force)
    except FetchError as exc:
        print(f"Not fetched ({exc.code}): {exc.message}", file=sys.stderr)
        return 1
    source = "cache" if page.from_cache else "network"
    print(f"URL:        {page.url}\nFinal URL:  {page.final_url}\nFrom:       {source}")
    print(f"Title:      {page.title}\nType:       {page.content_type}, {page.byte_size} bytes")
    internal = sum(1 for link in page.links if link["internal"])
    print(
        f"Links:      {len(page.links)} ({internal} internal)\nText:       {len(page.text)} chars"
    )
    print("-" * 60)
    print(page.text[: args.chars])
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
