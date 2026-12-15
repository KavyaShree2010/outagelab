"""Chaos engine (command-line version): breaks the store on purpose.

Each scenario simulates a real-world outage. Run the traffic simulator in
another terminal and watch how the store reacts.

Usage:
  python chaos/chaos.py list
  python chaos/chaos.py crash-payments
  python chaos/chaos.py slow-inventory --duration 60
  python chaos/chaos.py status
  python chaos/chaos.py reset
"""

import argparse
import os
import sys
import time

import httpx

TOKEN = os.getenv("CHAOS_TOKEN", "local-chaos-token")
SERVICES = {
    "shop": os.getenv("SHOP_URL", "http://localhost:8001"),
    "inventory": os.getenv("INVENTORY_URL", "http://localhost:8002"),
    "payments": os.getenv("PAYMENTS_URL", "http://localhost:8003"),
}
HEADERS = {"X-Chaos-Token": TOKEN}

# name -> (target service, chaos settings or "crash", what it simulates)
SCENARIOS = {
    "crash-payments": ("payments", "crash", "The payment service crashes and must be restarted"),
    "crash-inventory": ("inventory", "crash", "The inventory service crashes"),
    "slow-inventory": (
        "inventory",
        {"latency_ms": 3000},
        "Inventory answers in 3 s, slower than the shop's 2 s timeout",
    ),
    "flaky-payments": (
        "payments",
        {"error_rate": 0.4},
        "A buggy payments release: 40% of charges fail",
    ),
    "memory-leak-shop": (
        "shop",
        {"leak_kb_per_req": 512},
        "The shop leaks 512 KB per request until its memory limit kills it",
    ),
}


def call(method: str, service: str, path: str = "", json=None):
    url = f"{SERVICES[service]}/chaos{path}"
    return httpx.request(method, url, headers=HEADERS, json=json, timeout=5)


def run_scenario(name: str, duration: float | None):
    service, action, story = SCENARIOS[name]
    print(f"Scenario: {name}\n  {story}")
    if action == "crash":
        try:
            call("POST", service, "/crash")
        except httpx.HTTPError:
            pass  # the connection drops because the service died: that's the point
        print(f"  {service} crashed. Watch it restart (docker compose ps / kubectl get pods).")
        return
    r = call("POST", service, json=action)
    r.raise_for_status()
    print(f"  {service} chaos on: {r.json()}")
    if duration:
        print(f"  reverting in {duration:.0f}s...")
        time.sleep(duration)
        call("DELETE", service)
        print(f"  {service} chaos off")


def status():
    for service in SERVICES:
        try:
            print(f"  {service:10} {call('GET', service).json()}")
        except httpx.HTTPError as e:
            print(f"  {service:10} unreachable ({type(e).__name__})")


def reset():
    for service in SERVICES:
        try:
            call("DELETE", service)
            print(f"  {service:10} reset")
        except httpx.HTTPError:
            print(f"  {service:10} unreachable")


def main():
    parser = argparse.ArgumentParser(description="Break the OutageLab store on purpose")
    parser.add_argument("scenario", help="a scenario name, or: list | status | reset")
    parser.add_argument("--duration", type=float, help="seconds before chaos turns itself off")
    args = parser.parse_args()

    if args.scenario == "list":
        for name, (service, _, story) in SCENARIOS.items():
            print(f"  {name:18} [{service}] {story}")
    elif args.scenario == "status":
        status()
    elif args.scenario == "reset":
        reset()
    elif args.scenario in SCENARIOS:
        run_scenario(args.scenario, args.duration)
    else:
        sys.exit(f"Unknown scenario '{args.scenario}'. Try: python chaos/chaos.py list")


if __name__ == "__main__":
    main()
