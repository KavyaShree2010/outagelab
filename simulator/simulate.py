"""Traffic simulator: thousands of fake shoppers, no real users needed.

It sends orders to the shop at a steady rate and prints a live report every few seconds:
how many orders succeeded, how many failed (and why), and how slow the shop was.
It also exposes these numbers on :9100/metrics for Prometheus.

Usage:
  python simulator/simulate.py --rps 20 --duration 300
  python simulator/simulate.py --rps 200 --duration 60     # a traffic spike
"""

import argparse
import asyncio
import os
import random
import statistics
import time
from collections import Counter

import httpx
from prometheus_client import Counter as PromCounter
from prometheus_client import Histogram, start_http_server

SHOP_URL = os.getenv("SHOP_URL", "http://localhost:8001")
SKUS = ["TEA-01", "MUG-02", "BAG-03", "LMP-04", "HDP-05"]

SIM_ORDERS = PromCounter("outagelab_sim_orders_total", "Orders sent by the simulator", ["outcome"])
SIM_LATENCY = Histogram(
    "outagelab_sim_order_seconds",
    "Order latency seen by simulated shoppers",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5),
)


def outcome_for(status: int | None) -> str:
    if status == 201:
        return "ok"
    if status == 402:
        return "declined"  # normal: a real gateway declines some cards
    if status is None:
        return "timeout"
    return f"error_{status}"


async def one_shopper(client: httpx.AsyncClient, stats: dict):
    body = {"sku": random.choice(SKUS), "qty": random.randint(1, 3)}
    start = time.perf_counter()
    try:
        r = await client.post(f"{SHOP_URL}/orders", json=body)
        status = r.status_code
    except httpx.HTTPError:
        status = None
    elapsed = time.perf_counter() - start
    outcome = outcome_for(status)
    SIM_ORDERS.labels(outcome).inc()
    SIM_LATENCY.observe(elapsed)
    # Look the list up when the answer arrives, so slow answers land in the current report window.
    stats["window"].append((outcome, elapsed))


def report(results: list, window_s: float):
    if not results:
        print("  no responses yet")
        return
    counts = Counter(o for o, _ in results)
    lat = sorted(t for _, t in results)
    ok_share = (counts["ok"] + counts["declined"]) / len(results) * 100
    p95 = lat[int(len(lat) * 0.95) - 1] if len(lat) > 1 else lat[0]
    print(
        f"  {len(results) / window_s:6.1f} orders/s | healthy {ok_share:5.1f}% | "
        f"p50 {statistics.median(lat) * 1000:6.0f} ms | p95 {p95 * 1000:6.0f} ms | "
        + ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    )


async def run(rps: float, duration: float, report_every: float) -> float:
    """Returns the overall healthy share (0-100) for the whole run."""
    print(f"Simulating {rps} orders/s against {SHOP_URL} for {duration:.0f}s (Ctrl+C to stop)")
    limits = httpx.Limits(max_connections=500)
    async with httpx.AsyncClient(timeout=5.0, limits=limits) as client:
        end = time.monotonic() + duration
        stats = {"window": [], "all": Counter()}
        last_report = time.monotonic()
        tasks = set()
        while time.monotonic() < end:
            task = asyncio.create_task(one_shopper(client, stats))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            await asyncio.sleep(1 / rps)
            if time.monotonic() - last_report >= report_every:
                report(stats["window"], time.monotonic() - last_report)
                stats["all"].update(o for o, _ in stats["window"])
                stats["window"] = []
                last_report = time.monotonic()
        await asyncio.gather(*tasks, return_exceptions=True)
    stats["all"].update(o for o, _ in stats["window"])
    total = sum(stats["all"].values())
    healthy = (stats["all"]["ok"] + stats["all"]["declined"]) / total * 100 if total else 0.0
    print(f"Overall: {total} orders, {healthy:.1f}% healthy, {dict(stats['all'])}")
    return healthy


def main():
    parser = argparse.ArgumentParser(description="Send simulated shoppers to the OutageLab shop")
    parser.add_argument("--rps", type=float, default=float(os.getenv("SIM_RPS", "10")))
    parser.add_argument("--duration", type=float, default=float(os.getenv("SIM_DURATION", "3600")))
    parser.add_argument("--report-every", type=float, default=5)
    parser.add_argument(
        "--min-healthy",
        type=float,
        help="exit with an error if the healthy share ends below this percent (used by CI)",
    )
    parser.add_argument(
        "--metrics-port", type=int, default=int(os.getenv("SIM_METRICS_PORT", "9100"))
    )
    args = parser.parse_args()

    if args.metrics_port:
        start_http_server(args.metrics_port)
    try:
        healthy = asyncio.run(run(args.rps, args.duration, args.report_every))
    except KeyboardInterrupt:
        print("\nstopped")
        return
    if args.min_healthy is not None and healthy < args.min_healthy:
        raise SystemExit(f"FAIL: {healthy:.1f}% healthy is below the required {args.min_healthy}%")


if __name__ == "__main__":
    main()
