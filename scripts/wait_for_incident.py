"""Wait until the remediator has fixed an incident whose root cause mentions a service.

Used by CI to prove the full loop: fault -> alert -> automatic fix -> incident report.
  python scripts/wait_for_incident.py payments --timeout 240
"""

import argparse
import sys
import time

import httpx


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("service", help="service the root cause should name, e.g. payments")
    parser.add_argument("--url", default="http://localhost:8004")
    parser.add_argument("--timeout", type=float, default=240)
    args = parser.parse_args()

    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        try:
            incidents = httpx.get(f"{args.url}/incidents", timeout=5).json()
        except httpx.HTTPError:
            incidents = []
        for inc in incidents:
            fixed = inc["status"] in ("mitigated", "resolved")
            if fixed and inc["root_cause"].startswith(f"{args.service}:"):
                print(httpx.get(f"{args.url}/incidents/{inc['id']}", timeout=5).text)
                print(f"Fixed automatically in {inc['time_to_mitigate']} after the alert fired.")
                return
        time.sleep(5)
    print("No automatically fixed incident found. Incidents so far:", incidents)
    sys.exit(1)


if __name__ == "__main__":
    main()
