# OutageLab: a flight simulator for on-call engineers

[![CI/CD](https://github.com/KavyaShree2010/outagelab/actions/workflows/ci.yml/badge.svg)](https://github.com/KavyaShree2010/outagelab/actions/workflows/ci.yml)

OutageLab runs a small mock online store, sends it traffic from simulated shoppers, and **breaks it on purpose**: crashed services, slow dependencies, buggy releases, memory leaks, killed pods, bad deploys. Then it does what an on-call engineer does: **detects** the problem with metrics and alerts, **fixes** it automatically, and **writes the incident report**. No real users or accounts are involved; everything is simulated, and everything runs free on a laptop.

## How it works

```mermaid
flowchart LR
    sim[Traffic simulator<br/>fake shoppers] -- "POST /orders" --> shop
    shop[Shop] -- "reserve stock" --> inv[Inventory]
    shop -- "charge" --> pay[Payments<br/>mock gateway]
    shop & inv --> db[(PostgreSQL)]
    chaos[Chaos engine] -. "crash / slow down /<br/>inject errors / leak memory" .-> shop & inv & pay

    prom[Prometheus] -. "scrape /metrics<br/>every 5 s" .-> shop & inv & pay
    prom -- "alert fires" --> am[Alertmanager]
    am -- "webhook" --> rem[Remediator]
    rem -- "1. which instance is broken?" --> prom
    rem -- "2. turn fault off / restart" --> pay
    rem -- "3. write" --> rep[Incident report]
    graf[Grafana] --> prom
```

**The loop it proves:** break something → users see errors → Prometheus notices within ~30 s → Alertmanager calls the remediator → the remediator asks Prometheus *which exact container or pod* is broken, fixes only that one, and writes a timestamped incident report with time-to-mitigate and time-to-resolve.

Every service has:
- **`/health/live`** (liveness): is the process answering? If not, it gets restarted
- **`/health`** (readiness): can it reach its database? If not, it gets no traffic until it recovers
- **`/metrics`**: request counts, errors, latency and memory for Prometheus
- **`/chaos`**: switches the chaos engine flips to simulate failures (protected by a token)

## Chaos scenarios and how each one is handled

| Scenario | What it simulates | Detected by | Fixed by |
|---|---|---|---|
| `crash-payments` / `crash-inventory` | A service crashes | `ServiceDown` alert | Docker restart policy / Kubernetes restarts the container |
| `slow-inventory` | Inventory takes 3 s; the shop times out at 2 s | `HighErrorRate` on the shop | Remediator turns the slowness off |
| `flaky-payments` | A buggy release: 40% of charges fail | `HighErrorRate` on payments and shop | Remediator turns the fault off on the broken instance only |
| `memory-leak-shop` | The shop leaks 512 KB per request | `MemoryLeak` (over 160 MB) | Remediator stops the leak and restarts that process |
| Pod killer (Kubernetes) | A pod or machine disappears | — (no user impact) | The second replica keeps serving; Kubernetes replaces the pod |
| Bad deploy (Kubernetes) | A release that crashes on startup | `ServiceDown` on the new pod | Rolling update keeps the old pods serving; `helm rollback` |

A knock-on alert (the shop failing *because* payments failed) is linked to the original incident instead of being reported as a mystery.

## Run it with Docker Compose

You need Docker Desktop and Python 3.12+.

```bash
docker compose up -d --build              # store + simulator + Prometheus + Alertmanager + Grafana + remediator
pip install httpx prometheus-client

python chaos/chaos.py flaky-payments      # break payments...
```

Then watch it heal (about a minute):

| Open | What you see |
|---|---|
| http://localhost:3000 | Grafana: healthy orders drop, error rate climbs, alert fires, fault goes away, recovery |
| http://localhost:9090/alerts | Prometheus: the alert going *pending* → *firing* → resolved |
| http://localhost:8004/incidents | The remediator's incidents (open `/incidents/INC-0001` for the full report) |

Want to fix it yourself instead? Start with `AUTO_REMEDIATE=false docker compose up -d` and the remediator will only record incidents and "page a human".

Example incident report:

```
# INC-0001: HighErrorRate on payments
| Status | resolved |  | Time to mitigate | 2s |  | Time to resolve | 1m 25s |

## Timeline
- 10:00:30  Alert HighErrorRate fired: payments: 41% of requests are failing
- 10:00:32  Diagnosis: payments (payments:8000) has 40% of requests forced to fail
- 10:00:32  Action: turned off the fault on payments (payments:8000)
- 10:01:55  Alert HighErrorRate resolved

## Root cause
payments: 40% of requests forced to fail
```

Other tools: `python simulator/simulate.py --rps 20` (live traffic report in the terminal), `python chaos/chaos.py list | status | reset`.

## Run it on Kubernetes (kind)

Needs Docker Desktop running plus `winget install Kubernetes.kind Kubernetes.kubectl Helm.Helm` (open a new terminal after installing).

```powershell
.\scripts\k8s-up.ps1                       # cluster + metrics-server + everything via Helm (5-10 min first time)
kubectl get pods -n outagelab -w           # watch the pods
python simulator/simulate.py --rps 20      # traffic (same ports as Compose, Grafana on :3000 too)

python chaos/chaos.py flaky-payments                                        # break one payments pod
kubectl apply -n outagelab -f deploy/chaos/kill-payments-pod.yaml           # kill a pod
helm upgrade outagelab deploy/helm/outagelab -n outagelab --reuse-values `
  --set services.payments.faultyRelease=true --wait --timeout 60s           # ship a broken release
helm rollback outagelab -n outagelab                                        # undo it
.\scripts\k8s-down.ps1                                                      # delete the cluster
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
| Service discovery | Prometheus finds every pod by its labels and watches each one separately |
| RBAC | The pod killer may only delete pods; Prometheus may only list them |
| CronJob | Optional chaos monkey kills a random pod every 5 minutes (`chaosMonkey.enabled=true`) |

## GitOps with Argo CD

```powershell
.\scripts\argocd-up.ps1     # installs Argo CD and points it at this repo
```

Argo CD keeps the cluster matching `deploy/helm/outagelab` in Git. After every green pipeline on `main`, CI pushes the image to GitHub Container Registry and commits the new image tag to `values-gitops.yaml`; Argo CD sees the commit and rolls it out. Rolling back is a `git revert` of that commit.

## CI/CD pipeline

Every push runs the whole lab and breaks it on purpose:

| Job | What it proves |
|---|---|
| Lint & unit tests | Code style, 20 unit tests, alert rules and Alertmanager config checked with the official `promtool` / `amtool` |
| Docker Compose | The lab starts; flaky payments drops health below 90% and recovers; a crashed service restarts; **a real alert triggers the remediator, which fixes payments and writes the incident report** |
| Kubernetes (kind) | Helm install; killing a pod keeps traffic over 90% healthy; a broken release never replaces working pods; `helm rollback` recovers; **the remediator fixes only the one broken pod** |
| Publish | Pushes the image to `ghcr.io` and updates the GitOps tag (main branch only) |

## Project layout

```
services/        shop, inventory, payments (the store), remediator (the auto-fixer), common (health, metrics, chaos)
simulator/       fake shoppers, with a live report and a pass/fail threshold for CI
chaos/           chaos CLI and the in-cluster pod killer
deploy/helm/     Helm chart; files/ holds alert rules, Alertmanager routing and the Grafana dashboard
deploy/kind/     local cluster config     deploy/chaos/  chaos Jobs     deploy/argocd/  Argo CD app
scripts/         start/stop scripts (Windows and Linux)
tests/           unit tests
```

## Tech

Python 3.12 · FastAPI · PostgreSQL · SQLAlchemy · httpx · Docker · Docker Compose · Kubernetes (kind) · Helm · Argo CD · Prometheus · Alertmanager · Grafana · GitHub Actions · GitHub Container Registry · pytest · ruff

## What I'd add next

- **Cloud:** run the same Helm chart on a managed cluster (AKS/EKS) provisioned with Terraform. Kept local here so the project costs nothing to run.
- **Logs and traces:** ship the JSON logs to Loki and add OpenTelemetry traces to follow one order across services.
- **Smarter playbooks:** roll back a deployment automatically when its new pods fail, and post incidents to Slack.
