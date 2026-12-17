# OutageLab: a flight simulator for on-call engineers

[![CI/CD](https://github.com/KavyaShree2010/outagelab/actions/workflows/ci.yml/badge.svg)](https://github.com/KavyaShree2010/outagelab/actions/workflows/ci.yml)

OutageLab runs a small mock online store, sends it traffic from simulated shoppers, and **breaks it on purpose**: crashed services, slow dependencies, buggy releases, memory leaks. You watch how the system fails, detects the problem and heals itself. No real users or accounts are involved; everything is simulated.

> Build status: **Day 2 of 3 done.** The store runs on Kubernetes with self-healing, safe rollouts, automated pod-killing chaos, a CI/CD pipeline and GitOps with Argo CD. Monitoring and auto-remediation come next.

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
- **`/health/live`** (liveness): is the process answering? If not, Kubernetes restarts it
- **`/health`** (readiness): can it reach its database? If not, Kubernetes stops sending it traffic until it recovers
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
| Pod killer (Kubernetes) | A machine or pod disappears | The other replica keeps serving; Kubernetes starts a replacement |
| Bad deploy (Kubernetes) | A release that crashes on startup | New pods crash-loop, old pods keep serving; roll back to recover |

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

## Run it on Kubernetes (kind)

Needs Docker Desktop plus `winget install Kubernetes.kind Kubernetes.kubectl Helm.Helm`.

```powershell
.\scripts\k8s-up.ps1                                        # cluster + metrics-server + Helm install
kubectl get pods -n outagelab -w                             # watch the pods
python simulator/simulate.py --rps 20                        # traffic (same ports as Compose)

kubectl apply -n outagelab -f deploy/chaos/kill-payments-pod.yaml          # kill a pod
helm upgrade outagelab deploy/helm/outagelab -n outagelab --reuse-values `
  --set services.payments.faultyRelease=true --wait --timeout 60s          # ship a broken release
helm rollback outagelab -n outagelab                                       # undo it
```

What Kubernetes adds over Docker Compose:

| Feature | How OutageLab uses it |
|---|---|
| Replicas | 2 copies of each service, so one can die without an outage |
| Liveness / readiness / startup probes | Restart stuck pods; send traffic only to pods that can reach the database |
| Rolling updates (`maxUnavailable: 0`) | A broken release can never remove working pods |
| HorizontalPodAutoscaler | The shop scales from 2 to 5 pods when CPU passes 60% |
| StatefulSet + volume | PostgreSQL keeps its data across restarts |
| Secrets | Database URL and chaos token live in a Kubernetes Secret |
| RBAC | The pod killer may only list and delete pods in its namespace |
| CronJob | Optional chaos monkey kills a random pod every 5 minutes (`chaosMonkey.enabled=true`) |

## GitOps with Argo CD

```powershell
.\scripts\argocd-up.ps1     # installs Argo CD and points it at this repo
```

Argo CD keeps the cluster matching `deploy/helm/outagelab` in Git. After every green pipeline on `main`, CI pushes the image to GitHub Container Registry and commits the new image tag to `values-gitops.yaml`; Argo CD sees the commit and rolls it out. Rolling back is a `git revert` of that commit.

## CI/CD pipeline

| Job | What it proves |
|---|---|
| Lint & unit tests | Code style and 14 unit tests |
| Docker Compose chaos | The lab builds and starts; flaky payments drops health below 90% and recovers; a crashed service restarts |
| Kubernetes (kind) | Helm chart installs; killing a payments pod keeps traffic over 90% healthy; a broken release never replaces working pods; `helm rollback` recovers |
| Publish | Pushes the image to `ghcr.io` and updates the GitOps tag (main branch only) |

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```


## Tech

Python 3.12 · FastAPI · PostgreSQL · SQLAlchemy · httpx · Prometheus client · Docker · Docker Compose · Kubernetes (kind) · Helm · Argo CD · GitHub Actions · GitHub Container Registry · pytest · ruff

## Roadmap

- [x] **Day 1:** mock store, traffic simulator, chaos engine, Docker Compose, CI chaos smoke test
- [x] **Day 2:** Kubernetes (kind) + Helm, chaos as Kubernetes jobs, self-healing with probes and autoscaling, CI/CD to GHCR, Argo CD
- [ ] **Day 3:** Prometheus + Grafana, alerts that trigger automatic fixes, auto-generated incident reports, Terraform on Azure
