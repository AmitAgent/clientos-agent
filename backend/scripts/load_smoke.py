"""Load smoke (15I): hit the key read endpoints concurrently and report latency and errors.

    uv run python -m scripts.load_smoke --base http://127.0.0.1:8000 \\
        --email you@example.com --password '...' --seconds 30 --concurrency 10

Signs in once, then for ``--seconds`` keeps ``--concurrency`` callers each requesting the
endpoints below in turn. Prints requests per second and p50 / p95 / p99 latency per endpoint,
and fails (exit 1) when more than 1% of requests error (5xx or network) or overall p95 exceeds
``--p95-ms``. 429s are counted separately: they mean the rate limiter (15D) is doing its job, so
for a pure capacity number run the server with ``RATE_LIMIT_ENABLED=false``.

Read-only: it never writes, sends or runs agents. Point it at staging, not production.
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from collections import defaultdict

import httpx

ENDPOINTS = (
    "/health",
    "/workspaces/current",
    "/overview",
    "/organizations?limit=25",
    "/leads?limit=25",
    "/conversations?limit=25",
    "/interventions?limit=25",
    "/campaigns",
    "/agent-executions?limit=25",
)


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))
    return ordered[index]


async def run(args: argparse.Namespace) -> int:
    async with httpx.AsyncClient(base_url=args.base, timeout=30) as client:
        login = await client.post(
            "/auth/login", json={"email": args.email, "password": args.password}
        )
        login.raise_for_status()
        client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"

        latencies: dict[str, list[float]] = defaultdict(list)
        statuses: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        errors = 0
        deadline = time.monotonic() + args.seconds

        async def caller(offset: int) -> None:
            nonlocal errors
            i = offset
            while time.monotonic() < deadline:
                path = ENDPOINTS[i % len(ENDPOINTS)]
                i += 1
                started = time.perf_counter()
                try:
                    resp = await client.get(path)
                    statuses[path][resp.status_code] += 1
                    if resp.status_code >= 500:
                        errors += 1
                except httpx.HTTPError:
                    statuses[path][0] += 1
                    errors += 1
                latencies[path].append((time.perf_counter() - started) * 1000)

        started = time.monotonic()
        await asyncio.gather(*(caller(n) for n in range(args.concurrency)))
        elapsed = time.monotonic() - started

    total = sum(len(v) for v in latencies.values())
    every = [x for v in latencies.values() for x in v]
    limited = sum(s.get(429, 0) for s in statuses.values())
    print(
        f"{total} requests in {elapsed:.1f}s ({total / elapsed:.1f}/s), "
        f"concurrency {args.concurrency}"
    )
    print(f"{'endpoint':32} {'n':>6} {'p50':>7} {'p95':>7} {'p99':>7}  statuses")
    for path in ENDPOINTS:
        values = latencies.get(path, [])
        codes = " ".join(f"{c}x{n}" for c, n in sorted(statuses[path].items()))
        print(
            f"{path:32} {len(values):6} {percentile(values, 50):7.0f} "
            f"{percentile(values, 95):7.0f} {percentile(values, 99):7.0f}  {codes}"
        )
    p95 = percentile(every, 95)
    print(
        f"overall p50 {statistics.median(every) if every else 0:.0f} ms, p95 {p95:.0f} ms, "
        f"errors {errors}, rate limited {limited}"
    )
    if total == 0 or errors / total > 0.01:
        print("FAIL: error rate above 1%", file=sys.stderr)
        return 1
    if p95 > args.p95_ms:
        print(f"FAIL: p95 above {args.p95_ms} ms", file=sys.stderr)
        return 1
    print("load smoke passed")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--p95-ms", type=float, default=500)
    sys.exit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
