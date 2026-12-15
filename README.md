# OutageLab: a flight simulator for on-call engineers

[![CI](https://github.com/KavyaShree2010/outagelab/actions/workflows/ci.yml/badge.svg)](https://github.com/KavyaShree2010/outagelab/actions/workflows/ci.yml)

OutageLab runs a small mock online store, sends it traffic from simulated shoppers, and **breaks it on purpose**: crashed services, slow dependencies, buggy releases, memory leaks. You watch how the system fails, detects the problem and heals itself. No real users or accounts are involved; everything is simulated.

> Build status: **Day 1 of 3 done.** The store, simulator, chaos engine and Docker setup work. Kubernetes, GitOps, monitoring and auto-remediation come next.

## How it works

```mermaid
flowchart LR
    sim[Traffic simulator<br/>fake shoppers] -- "POST /orders" --> shop
    shop[Shop] -- "1. reserve stock" --> inv[Inventory]
    shop -- "2. charge" --> pay[Payments<br/>mock gateway]
    shop -- "3. release stock<br/>if payment failed" --> inv
    shop --> db[(PostgreSQL)]
    inv --> db
    chaos[Chaos engine] -. "crash / slow down /<br/>inject errors / leak memory" .-> shop & inv & pay
```

Every service has:
- **`/health`**: tells Docker (and later Kubernetes) whether it's alive and can reach its database
- **`/metrics`**: request counts, errors and latency for Prometheus
- **`/chaos`**: switches the chaos engine flips to simulate failures (protected by a token)

## Chaos scenarios

| Scenario | What it simulates | What you should see |
|---|---|---|
| `crash-payments` | The payment service crashes | Orders fail with 503 until Docker restarts payments (a few seconds) |
| `crash-inventory` | The inventory service crashes | Orders fail until it restarts |
| `slow-inventory` | Inventory takes 3 s, longer than the shop's 2 s timeout | The shop gives up quickly with 503 instead of hanging |
| `flaky-payments` | A buggy release: 40% of charges fail | About 40% of orders fail; stock is released for each failed order |
| `memory-leak-shop` | The shop leaks 512 KB per request | Memory climbs until the 256 MB limit kills the shop, then it restarts |

## Run it

You need Docker Desktop and Python 3.12+.

```bash
docker compose up -d --build              # start the store (db, inventory, payments, shop)
pip install httpx prometheus-client       # for the simulator and chaos tools

python simulator/simulate.py --rps 20     # terminal 1: simulated shoppers, live report every 5 s
python chaos/chaos.py list                # terminal 2: see the scenarios
python chaos/chaos.py flaky-payments      # break something...
python chaos/chaos.py reset               # ...and fix it
docker compose ps                         # watch crashed services come back
```

Example simulator output during `flaky-payments`:

```
  14.8 orders/s | healthy  60.0% | p50  22 ms | p95  33 ms | declined=1, error_503=18, ok=26
```

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

CI runs the unit tests and then a **chaos smoke test**: it boots the whole lab with Docker Compose, sends traffic, injects failures and checks that a crashed service is restarted automatically.

## Tech

Python 3.12 · FastAPI · PostgreSQL · SQLAlchemy · httpx · Prometheus client · Docker · Docker Compose · GitHub Actions · pytest · ruff

## Roadmap

- [x] **Day 1:** mock store, traffic simulator, chaos engine, Docker Compose, CI chaos smoke test
- [ ] **Day 2:** Kubernetes (kind) + Helm, chaos as Kubernetes jobs, self-healing with probes and autoscaling, Argo CD with rollback
- [ ] **Day 3:** Prometheus + Grafana, alerts that trigger automatic fixes, auto-generated incident reports, Terraform on Azure
