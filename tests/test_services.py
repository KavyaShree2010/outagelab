import httpx
import pytest
from fastapi.testclient import TestClient

from services.common import chaos
from services.inventory import main as inventory
from services.payments import main as payments
from services.shop import main as shop

TOKEN = {"X-Chaos-Token": chaos.CHAOS_TOKEN}


@pytest.fixture(autouse=True)
def reset_chaos():
    for svc in (inventory, payments, shop):
        chaos.install(svc.app)
    yield


@pytest.fixture
def inv():
    with TestClient(inventory.app) as c:
        yield c


@pytest.fixture
def pay():
    with TestClient(payments.app) as c:
        yield c


@pytest.fixture
def wired_shop(inv, pay, monkeypatch):
    """The shop with its calls to inventory and payments routed to the test apps."""

    def route(request: httpx.Request):
        target = inv if request.url.port == 8002 else pay
        r = target.request(
            request.method,
            request.url.path,
            content=request.content,
            headers={"content-type": "application/json"},
        )
        return httpx.Response(r.status_code, content=r.content, headers=r.headers)

    real_client = httpx.Client
    monkeypatch.setattr(
        shop.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(route), **kw)
    )
    with TestClient(shop.app) as c:
        yield c


# --- health and metrics ---------------------------------------------------------


def test_health_endpoints(inv, pay, wired_shop):
    for client in (inv, pay, wired_shop):
        assert client.get("/health").json()["status"] == "ok"


def test_metrics_exposed(inv):
    inv.get("/products")
    body = inv.get("/metrics").text
    assert "outagelab_requests_total" in body
    assert "outagelab_request_duration_seconds" in body


# --- inventory ---------------------------------------------------------------------


def test_reserve_reduces_stock_and_release_restores(inv):
    before = {p["sku"]: p["stock"] for p in inv.get("/products").json()}["MUG-02"]
    assert inv.post("/reserve", json={"sku": "MUG-02", "qty": 3}).json()["unit_price"] == 299
    assert {p["sku"]: p["stock"] for p in inv.get("/products").json()}["MUG-02"] == before - 3
    inv.post("/release", json={"sku": "MUG-02", "qty": 3})
    assert {p["sku"]: p["stock"] for p in inv.get("/products").json()}["MUG-02"] == before


def test_unknown_product(inv):
    assert inv.post("/reserve", json={"sku": "NOPE", "qty": 1}).status_code == 404


# --- payments ------------------------------------------------------------------------


def test_payment_captured(pay, monkeypatch):
    monkeypatch.setattr(payments, "DECLINE_RATE", 0.0)
    r = pay.post("/charge", json={"order_ref": "o1", "amount": 100})
    assert r.status_code == 200 and r.json()["status"] == "captured"


def test_payment_declined(pay, monkeypatch):
    monkeypatch.setattr(payments, "DECLINE_RATE", 1.0)
    assert pay.post("/charge", json={"order_ref": "o1", "amount": 100}).status_code == 402


# --- shop: the full order flow -------------------------------------------------------


def test_order_paid(wired_shop, monkeypatch):
    monkeypatch.setattr(payments, "DECLINE_RATE", 0.0)
    r = wired_shop.post("/orders", json={"sku": "TEA-01", "qty": 2})
    assert r.status_code == 201
    assert r.json()["amount"] == 298
    assert wired_shop.get("/orders/stats").json()["paid"] >= 1


def test_declined_payment_releases_stock(wired_shop, inv, monkeypatch):
    monkeypatch.setattr(payments, "DECLINE_RATE", 1.0)
    stock = lambda: {p["sku"]: p["stock"] for p in inv.get("/products").json()}["BAG-03"]  # noqa: E731
    before = stock()
    assert wired_shop.post("/orders", json={"sku": "BAG-03", "qty": 1}).status_code == 402
    assert stock() == before  # reservation was undone


# --- chaos switches -------------------------------------------------------------------


def test_chaos_requires_token(pay):
    assert pay.post("/chaos", json={"error_rate": 1}).status_code == 403


def test_injected_errors(pay, monkeypatch):
    monkeypatch.setattr(payments, "DECLINE_RATE", 0.0)
    pay.post("/chaos", json={"error_rate": 1.0}, headers=TOKEN)
    assert pay.post("/charge", json={"order_ref": "o", "amount": 1}).status_code == 500
    # health checks are never affected by chaos, so the platform can still see the service
    assert pay.get("/health").status_code == 200
    pay.delete("/chaos", headers=TOKEN)
    assert pay.post("/charge", json={"order_ref": "o", "amount": 1}).status_code == 200


def test_memory_leak_grows(pay):
    pay.post("/chaos", json={"leak_kb_per_req": 1024}, headers=TOKEN)
    for _ in range(3):
        pay.post("/charge", json={"order_ref": "o", "amount": 1})
    assert pay.get("/chaos", headers=TOKEN).json()["leaked_mb"] >= 3


def test_shop_survives_flaky_payments(wired_shop, pay):
    pay.post("/chaos", json={"error_rate": 1.0}, headers=TOKEN)
    r = wired_shop.post("/orders", json={"sku": "TEA-01", "qty": 1})
    assert r.status_code == 503  # a clear error, not a crash or a hang


# --- health checks and releases --------------------------------------------------------


def test_liveness_ignores_chaos_and_database(pay):
    pay.post("/chaos", json={"error_rate": 1.0}, headers=TOKEN)
    r = pay.get("/health/live")
    assert r.status_code == 200 and "version" in r.json()


def test_faulty_release_refuses_to_start(monkeypatch):
    from services.common.app import create_service

    monkeypatch.setenv("FAULTY_RELEASE", "1")
    app, _ = create_service("broken")
    with pytest.raises(RuntimeError, match="faulty release"):
        with TestClient(app):
            pass
