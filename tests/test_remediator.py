"""The remediator, tested against a fake Prometheus and fake services (no network)."""

import httpx
import pytest
from fastapi.testclient import TestClient

from services.remediator import main as rem


class FakeNetwork:
    """Stands in for httpx: answers Prometheus queries and /chaos calls, and records actions."""

    HTTPError = httpx.HTTPError

    def __init__(self, faults: dict[str, dict]):
        self.faults = faults  # instance -> chaos settings, e.g. {"payments:8000": {...}}
        self.actions: list[tuple[str, str]] = []

    def get(self, url, params=None, **_):
        if "/api/v1/query" in url:
            series = [
                {"metric": {"instance": i, "service": i.split(":")[0], "kind": "errors"}}
                for i in self.faults
            ]
            return httpx.Response(
                200, json={"data": {"result": series}}, request=httpx.Request("GET", url)
            )
        instance = url.split("//")[1].split("/")[0]
        return httpx.Response(200, json=self.faults[instance], request=httpx.Request("GET", url))

    def delete(self, url, **_):
        self.actions.append(("reset", url.split("//")[1].split("/")[0]))

    def post(self, url, **_):
        self.actions.append(("restart", url.split("//")[1].split("/")[0]))


def alert(name="HighErrorRate", status="firing", fingerprint="abc", **labels):
    return {
        "status": status,
        "labels": {"alertname": name, "service": "payments", **labels},
        "annotations": {"summary": "payments: 41% of requests are failing"},
        "startsAt": "2026-12-17T10:00:00Z",
        "endsAt": "2026-12-17T10:01:30Z" if status == "resolved" else None,
        "fingerprint": fingerprint,
    }


@pytest.fixture
def client(tmp_path, monkeypatch):
    rem.INCIDENTS.clear()
    rem.OPEN.clear()
    monkeypatch.setattr(rem, "INCIDENT_DIR", tmp_path)
    monkeypatch.setattr(rem, "AUTO_REMEDIATE", True)
    with TestClient(rem.app) as c:
        yield c


def use_network(monkeypatch, faults):
    net = FakeNetwork(faults)
    monkeypatch.setattr(rem, "httpx", net)
    return net


def test_finds_and_fixes_the_broken_instance_then_closes_the_incident(
    client, monkeypatch, tmp_path
):
    net = use_network(monkeypatch, {"payments:8000": {"error_rate": 0.4}})

    client.post("/alerts", json={"alerts": [alert()]})
    [inc] = client.get("/incidents").json()
    assert inc["status"] == "mitigated"
    assert net.actions == [("reset", "payments:8000")]
    assert "40% of requests forced to fail" in inc["root_cause"]

    client.post("/alerts", json={"alerts": [alert(status="resolved")]})
    [inc] = client.get("/incidents").json()
    assert inc["status"] == "resolved"
    assert inc["time_to_resolve"] == "1m 30s"

    report = (tmp_path / "INC-0001.md").read_text()
    assert "Alert HighErrorRate fired" in report and "turned off the fault" in report


def test_repeated_alerts_open_only_one_incident(client, monkeypatch):
    use_network(monkeypatch, {"payments:8000": {"error_rate": 0.4}})
    for _ in range(3):
        client.post("/alerts", json={"alerts": [alert()]})
    assert len(client.get("/incidents").json()) == 1


def test_memory_leak_is_fixed_by_restarting_only_the_leaking_instance(client, monkeypatch):
    net = use_network(
        monkeypatch,
        {"shop-a:8000": {"leak_kb_per_req": 512}, "payments:8000": {"error_rate": 0.4}},
    )
    client.post("/alerts", json={"alerts": [alert("MemoryLeak", instance="shop-a:8000")]})
    assert net.actions == [("reset", "shop-a:8000"), ("restart", "shop-a:8000")]


def test_with_auto_remediation_off_it_only_records(client, monkeypatch):
    net = use_network(monkeypatch, {"payments:8000": {"error_rate": 0.4}})
    monkeypatch.setattr(rem, "AUTO_REMEDIATE", False)
    client.post("/alerts", json={"alerts": [alert()]})
    [inc] = client.get("/incidents").json()
    assert inc["status"] == "open" and net.actions == []


def test_unknown_cause_is_escalated(client, monkeypatch):
    use_network(monkeypatch, {})
    client.post("/alerts", json={"alerts": [alert()]})
    report = client.get("/incidents/INC-0001").text
    assert "Escalating to a human" in report


def test_knock_on_alert_points_to_the_incident_that_was_fixed(client, monkeypatch):
    net = use_network(monkeypatch, {"payments:8000": {"error_rate": 0.4}})
    client.post("/alerts", json={"alerts": [alert()]})
    net.faults.clear()  # the remediator fixed payments; now the shop's alert arrives
    client.post("/alerts", json={"alerts": [alert(fingerprint="shop", service="shop")]})
    shop = client.get("/incidents").json()[1]
    assert shop["root_cause"].startswith("Knock-on effect of INC-0001")
