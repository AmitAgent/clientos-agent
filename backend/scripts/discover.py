"""Run one discovery search and print what came back. Saves nothing.

make discover                                    # fake provider, private schools in Patna
make discover p=google_places                    # real, billed call: docs/DISCOVERY_SETUP.md
make discover p=google_places n=5 t="hospital" l="Gaya, Bihar, India" i=Healthcare
"""

import argparse
import asyncio
import sys

from app.core.config import get_settings
from app.integrations.discovery import DiscoveryError, get_provider
from app.schemas.discovery import DiscoveryCriteria


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    name = args.provider or settings.discovery_provider
    criteria = DiscoveryCriteria(
        industry=args.industry,
        location=args.location,
        target_type=args.target_type or None,
        keywords=tuple(k for k in (args.keywords or "").split(",") if k.strip()),
        quantity=args.quantity,
    )
    try:
        provider = get_provider(name, settings)
        print(
            f"provider={provider.name} cap=${settings.discovery_max_cost_usd:.2f} "
            f"criteria={criteria}"
        )
        result = await provider.discover(criteria)
    except DiscoveryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for number, org in enumerate(result.organizations, start=1):
        where = ", ".join(p for p in (org.city, org.state) if p)
        print(f"{number:>3}. {org.name} | {where} | {org.website or '-'} | {org.phone or '-'}")
        print(f"     {org.source}:{org.source_ref} {org.provider_category or ''}")
    capped = ", stopped at the cost cap" if result.truncated else ""
    print(
        f"{len(result.organizations)} found, {result.calls_made} billable calls, "
        f"~${result.estimated_cost_usd:.4f}{capped}"
    )
    if result.organizations and result.organizations[0].attribution:
        print(result.organizations[0].attribution)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", default="")
    parser.add_argument("--industry", default="Education")
    parser.add_argument("--target-type", default="private school")
    parser.add_argument("--location", default="Patna, Bihar, India")
    parser.add_argument("--keywords", default="")
    parser.add_argument("--quantity", type=int, default=10)
    sys.exit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
