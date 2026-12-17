"""Remediator: an automated on-call engineer.

Alertmanager sends it every alert. For each one it:
  1. opens an incident,
  2. diagnoses the cause from Prometheus metrics (which instance has a fault switched on?),
  3. runs the playbook for that alert (turn the fault off, restart a leaking process...),
  4. writes an incident report, and closes it when the alert resolves.

Set AUTO_REMEDIATE=false to make it only record incidents, so you can fix things by hand.
"""

import os
import threading
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi import BackgroundTasks, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from services.common.app import create_service
from services.common.chaos import CHAOS_TOKEN

app, log = create_service("remediator")

PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
AUTO_REMEDIATE = os.getenv("AUTO_REMEDIATE", "true").lower() == "true"
INCIDENT_DIR = Path(os.getenv("INCIDENT_DIR", "incidents"))
HEADERS = {"X-Chaos-Token": CHAOS_TOKEN}


# ---------- What Alertmanager sends us ----------
class Alert(BaseModel):
    status: str  # "firing" or "resolved"
    labels: dict[str, str]
    annotations: dict[str, str] = {}
    startsAt: str
    endsAt: str | None = None
    fingerprint: str


class AlertBatch(BaseModel):
    alerts: list[Alert]


# ---------- Incidents ----------
class Incident(BaseModel):
    id: str
    alert: str
    service: str
    severity: str
    summary: str
    status: str = "open"  # open -> mitigated -> resolved (or open -> resolved)
    started: datetime
    mitigated: datetime | None = None
    resolved: datetime | None = None
    root_cause: str = "Unknown. Needs a human to investigate."
    timeline: list[tuple[datetime, str]] = []

    def note(self, text: str) -> None:
        self.timeline.append((now(), text))
        log.info(f"{self.id}: {text}")


INCIDENTS: dict[str, Incident] = {}  # id -> incident
OPEN: dict[str, str] = {}  # alert fingerprint -> id of its open incident
_lock = threading.Lock()


def now() -> datetime:
    return datetime.now(UTC)


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


# ---------- Talking to Prometheus and the services ----------
def prom_query(query: str) -> list[dict]:
    """Run a PromQL query and return the matching series ([{metric: {...}, value: [ts, v]}])."""
    r = httpx.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": query}, timeout=5)
    r.raise_for_status()
    return r.json()["data"]["result"]


def faulty_instances() -> list[dict]:
    """Every instance with a chaos switch on, with its exact settings.
    The instance label is the address Prometheus scrapes (a container or a single pod),
    so we fix exactly the copy that is broken, even when a service has several."""
    found = {}
    for series in prom_query("outagelab_chaos_active == 1"):
        m = series["metric"]
        found.setdefault(m["instance"], m.get("service", "?"))
    result = []
    for instance, service in found.items():
        try:
            settings = httpx.get(f"http://{instance}/chaos", headers=HEADERS, timeout=3).json()
        except httpx.HTTPError:
            settings = {}
        result.append({"instance": instance, "service": service, "settings": settings})
    return result


def describe(settings: dict) -> str:
    parts = []
    if settings.get("error_rate"):
        parts.append(f"{settings['error_rate']:.0%} of requests forced to fail")
    if settings.get("latency_ms"):
        parts.append(f"{settings['latency_ms']} ms added to every request")
    if settings.get("leak_kb_per_req"):
        parts.append(f"memory leak of {settings['leak_kb_per_req']} KB per request")
    return ", ".join(parts) or "fault switch on"


def turn_off_faults(inc: Incident, instances: list[dict]) -> None:
    for f in instances:
        httpx.delete(f"http://{f['instance']}/chaos", headers=HEADERS, timeout=3)
        inc.note(f"Action: turned off the fault on {f['service']} ({f['instance']})")


def restart(inc: Incident, instance: str) -> None:
    """Make the process exit; Docker / Kubernetes starts a fresh one with clean memory."""
    try:
        httpx.post(f"http://{instance}/chaos/crash", headers=HEADERS, timeout=3)
    except httpx.HTTPError:
        pass  # the process exits before it can answer, which is the point
    inc.note(f"Action: restarted {instance} to free its memory")


# ---------- Playbooks: what to do for each alert ----------
def run_playbook(inc: Incident, labels: dict[str, str]) -> None:
    if inc.alert == "ServiceDown":
        inc.note("Diagnosis: the process is not answering at all")
        inc.root_cause = f"The {inc.service} process stopped (crash, killed pod or failed release)."
        inc.note("Playbook: wait for the platform to restart it (restart policy / Kubernetes)")
        return

    faults = faulty_instances()
    if inc.alert == "MemoryLeak":
        faults = [f for f in faults if f["instance"] == labels.get("instance")] or faults
    if not faults:
        # Often a knock-on effect: payments broke, so the shop's orders failed too.
        related = [
            i
            for i in INCIDENTS.values()
            if i.id != inc.id and i.mitigated and (now() - i.mitigated).total_seconds() < 300
        ]
        if related:
            ids = ", ".join(i.id for i in related)
            inc.note(f"Diagnosis: no fault is on now; this looks like a knock-on effect of {ids}")
            inc.root_cause = f"Knock-on effect of {ids}: " + "; ".join(
                i.root_cause for i in related
            )
            return
        inc.note("Diagnosis: no fault switch is on anywhere. Escalating to a human.")
        return

    for f in faults:
        inc.note(f"Diagnosis: {f['service']} ({f['instance']}) has {describe(f['settings'])}")
    inc.root_cause = "; ".join(f"{f['service']}: {describe(f['settings'])}" for f in faults)

    if not AUTO_REMEDIATE:
        inc.note("Auto-remediation is off. Paging a human instead.")
        return

    turn_off_faults(inc, faults)
    if inc.alert == "MemoryLeak":
        for f in faults:
            restart(inc, f["instance"])
    inc.status = "mitigated"
    inc.mitigated = now()


def handle_firing(alert: Alert) -> None:
    with _lock:
        if alert.fingerprint in OPEN:  # Alertmanager repeats firing alerts; act once
            return
        inc = Incident(
            id=f"INC-{len(INCIDENTS) + 1:04d}",
            alert=alert.labels.get("alertname", "unknown"),
            service=alert.labels.get("service", "unknown"),
            severity=alert.labels.get("severity", "page"),
            summary=alert.annotations.get("summary", ""),
            started=parse_time(alert.startsAt),
        )
        INCIDENTS[inc.id] = inc
        OPEN[alert.fingerprint] = inc.id
    inc.timeline.append((inc.started, f"Alert {inc.alert} fired: {inc.summary}"))
    try:
        run_playbook(inc, alert.labels)
    except httpx.HTTPError as e:
        inc.note(f"Playbook failed ({type(e).__name__}). Escalating to a human.")
    save(inc)


def handle_resolved(alert: Alert) -> None:
    with _lock:
        inc_id = OPEN.pop(alert.fingerprint, None)
    if inc_id is None:
        return
    inc = INCIDENTS[inc_id]
    inc.status = "resolved"
    inc.resolved = parse_time(alert.endsAt) if alert.endsAt else now()
    inc.timeline.append((inc.resolved, f"Alert {inc.alert} resolved"))
    save(inc)


# ---------- Incident reports ----------
def duration(start: datetime, end: datetime | None) -> str:
    if end is None:
        return "-"
    secs = max(0, int((end - start).total_seconds()))
    return f"{secs // 60}m {secs % 60}s" if secs >= 60 else f"{secs}s"


def report(inc: Incident) -> str:
    fmt = "%Y-%m-%d %H:%M:%S UTC"
    rows = [
        ("Status", inc.status),
        ("Alert", inc.alert),
        ("Service", inc.service),
        ("Severity", inc.severity),
        ("Started", inc.started.strftime(fmt)),
        ("Time to mitigate", duration(inc.started, inc.mitigated)),
        ("Time to resolve", duration(inc.started, inc.resolved)),
    ]
    lines = [f"# {inc.id}: {inc.alert} on {inc.service}", "", "| | |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in rows]
    lines += ["", "## Summary", "", inc.summary or "-", "", "## Timeline", ""]
    lines += [f"- {t.strftime('%H:%M:%S')}  {text}" for t, text in sorted(inc.timeline)]
    lines += ["", "## Root cause", "", inc.root_cause, "", "## Follow-ups (fill in)", ""]
    lines += [
        "- [ ] Why did the fault reach production?",
        "- [ ] Would a test, alert or limit have caught it earlier?",
        "- [ ] Does the runbook need a new step?",
        "",
    ]
    return "\n".join(lines)


def save(inc: Incident) -> None:
    try:
        INCIDENT_DIR.mkdir(parents=True, exist_ok=True)
        (INCIDENT_DIR / f"{inc.id}.md").write_text(report(inc), encoding="utf-8")
    except OSError as e:
        log.warning(f"could not write report for {inc.id}: {e}")


# ---------- API ----------
@app.post("/alerts")
def receive_alerts(batch: AlertBatch, background: BackgroundTasks):
    """Alertmanager's webhook. Answer at once; do the work in the background."""
    for alert in batch.alerts:
        if alert.status == "firing":
            background.add_task(handle_firing, alert)
        else:
            background.add_task(handle_resolved, alert)
    return {"received": len(batch.alerts)}


@app.get("/incidents")
def list_incidents():
    return [
        {
            "id": i.id,
            "alert": i.alert,
            "service": i.service,
            "status": i.status,
            "started": i.started,
            "time_to_mitigate": duration(i.started, i.mitigated),
            "time_to_resolve": duration(i.started, i.resolved),
            "root_cause": i.root_cause,
        }
        for i in INCIDENTS.values()
    ]


@app.get("/incidents/{incident_id}", response_class=PlainTextResponse)
def get_incident(incident_id: str):
    if incident_id not in INCIDENTS:
        raise HTTPException(404, "no such incident")
    return report(INCIDENTS[incident_id])
