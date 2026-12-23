"""Load test for the review desk API: latency percentiles and throughput under concurrent reviewers.

    python scripts/load_test.py --base http://127.0.0.1:8000 --requests 2000 --concurrency 20

Sends a weighted mix of the read endpoints a reviewer uses (the summary, the worklist in its different sorts and
pages, prescriber search, a prescriber's page with its peer distribution and drug list) from N concurrent clients,
picking real prescriber ids from the API itself. Reports p50, p95 and p99 latency per endpoint and overall, throughput, and any
non-200 responses. Exits non-zero if any request failed or the overall p95 is above --max-p95-ms, so it can gate CI.
"""

from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import sys
import time
from collections import defaultdict

import httpx

FEATURES = [
    "cost_per_beneficiary",
    "brand_share",
    "opioid_share",
    "opioid_la_share",
    "day_supply_per_claim",
    "payments_usd",
]


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(p / 100 * (len(ordered) - 1))))
    return ordered[k]


async def discover(client: httpx.AsyncClient) -> list[str]:
    page = (await client.get("/api/worklist", params={"page_size": 100})).json()
    ids = sorted({x["prescriber_id"] for x in page["items"]})
    if not ids:
        raise SystemExit("the worklist is empty")
    return ids


def plan(ids: list[str], n: int, seed: int) -> list[tuple[str, str]]:
    """(label, path) pairs: a fixed, seeded mix so runs are comparable."""
    rng = random.Random(seed)
    sorts = ["risk", "cost", "opioid", "payments", "far_above"]
    mix = [
        ("summary", lambda: "/api/summary", 1),
        ("worklist", lambda: f"/api/worklist?sort={rng.choice(sorts)}&page={rng.randint(1, 20)}", 3),
        ("search", lambda: f"/api/search?q={rng.choice(ids)[3:8]}", 1),
        ("prescriber", lambda: f"/api/prescribers/{rng.choice(ids)}", 2),
        (
            "distribution",
            lambda: f"/api/prescribers/{rng.choice(ids)}/distribution?feature={rng.choice(FEATURES)}",
            1,
        ),
        ("drugs", lambda: f"/api/prescribers/{rng.choice(ids)}/drugs", 1),
    ]
    weights = [w for _, _, w in mix]
    out = []
    for _ in range(n):
        label, path, _ = rng.choices(mix, weights=weights)[0]
        out.append((label, path()))
    return out


async def run(base: str, n: int, concurrency: int, seed: int) -> dict:
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(base_url=base, timeout=30, limits=limits) as client:
        ids = await discover(client)
        work = plan(ids, n, seed)
        for _ in range(min(20, n)):  # warm the caches and connections; not measured
            await client.get("/api/summary")

        queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        for item in work:
            queue.put_nowait(item)
        latencies: dict[str, list[float]] = defaultdict(list)
        failures: dict[str, int] = defaultdict(int)

        async def worker() -> None:
            while True:
                try:
                    label, path = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                t0 = time.perf_counter()
                try:
                    r = await client.get(path)
                    ok = r.status_code == 200
                except httpx.HTTPError:
                    ok = False
                ms = (time.perf_counter() - t0) * 1000
                latencies[label].append(ms)
                if not ok:
                    failures[label] += 1

        start = time.perf_counter()
        await asyncio.gather(*(worker() for _ in range(concurrency)))
        elapsed = time.perf_counter() - start
    return {"latencies": latencies, "failures": failures, "elapsed": elapsed, "n": n}


def report(result: dict, concurrency: int) -> tuple[float, int]:
    lat, fail = result["latencies"], result["failures"]
    every = [v for vs in lat.values() for v in vs]
    print(
        f"{result['n']} requests, {concurrency} concurrent clients, {result['elapsed']:.1f} s, "
        f"{result['n'] / result['elapsed']:.0f} requests/s"
    )
    print(f"{'endpoint':<16}{'count':>7}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}{'errors':>8}")
    for label in sorted(lat):
        vs = lat[label]
        print(
            f"{label:<16}{len(vs):>7}{statistics.median(vs):>9.1f}{pct(vs, 95):>9.1f}{pct(vs, 99):>9.1f}"
            f"{fail.get(label, 0):>8}"
        )
    p95 = pct(every, 95)
    errors = sum(fail.values())
    print(f"{'all':<16}{len(every):>7}{statistics.median(every):>9.1f}{p95:>9.1f}{pct(every, 99):>9.1f}{errors:>8}")
    return p95, errors


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--requests", type=int, default=2000)
    ap.add_argument("--concurrency", type=int, default=20)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--max-p95-ms", type=float, default=None, help="fail if the overall p95 is above this")
    args = ap.parse_args()
    result = asyncio.run(run(args.base, args.requests, args.concurrency, args.seed))
    p95, errors = report(result, args.concurrency)
    if errors:
        sys.exit(f"{errors} request(s) failed")
    if args.max_p95_ms is not None and p95 > args.max_p95_ms:
        sys.exit(f"p95 {p95:.1f} ms is above the {args.max_p95_ms:.0f} ms budget")


if __name__ == "__main__":
    main()
