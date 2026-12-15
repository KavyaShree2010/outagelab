"""Shop service: the front door. Simulated shoppers place orders here.

Placing an order is a small chain of calls between services:
  1. ask inventory to reserve the stock (and get the price)
  2. ask payments to charge the customer
  3. if the payment fails, ask inventory to release the stock again
  4. save the order with its final status

When payments or inventory break, this chain is where the failure shows up.
"""

import os
import uuid
from datetime import UTC, datetime

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, MetaData, Numeric, String, Table, func, select

from services.common.app import create_service
from services.common.db import db_health, engine

INVENTORY_URL = os.getenv("INVENTORY_URL", "http://localhost:8002")
PAYMENTS_URL = os.getenv("PAYMENTS_URL", "http://localhost:8003")
# Never wait forever on another service: a short timeout keeps one slow service
# from freezing the whole shop.
TIMEOUT = httpx.Timeout(float(os.getenv("DOWNSTREAM_TIMEOUT_S", "2.0")))

metadata = MetaData()
orders = Table(
    "orders",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("sku", String(32), nullable=False),
    Column("qty", Integer, nullable=False),
    Column("amount", Numeric(10, 2), nullable=False),
    Column("status", String(20), nullable=False),  # paid | payment_declined | failed
    Column("created_at", DateTime(timezone=True), nullable=False),
)


def setup_tables():
    metadata.create_all(engine)


app, log = create_service("shop", health_check=db_health, on_startup=setup_tables)


class OrderRequest(BaseModel):
    sku: str
    qty: int = Field(1, gt=0, le=10)


def _save(order_id, req, amount, status):
    with engine.begin() as conn:
        conn.execute(
            orders.insert().values(
                id=order_id,
                sku=req.sku,
                qty=req.qty,
                amount=amount,
                status=status,
                created_at=datetime.now(UTC),
            )
        )


@app.post("/orders", status_code=201)
def place_order(req: OrderRequest):
    order_id = uuid.uuid4().hex[:12]
    with httpx.Client(timeout=TIMEOUT) as client:
        # 1. Reserve stock
        try:
            r = client.post(f"{INVENTORY_URL}/reserve", json=req.model_dump())
        except httpx.HTTPError as e:
            log.warning(f"inventory unreachable: {type(e).__name__}")
            raise HTTPException(503, "inventory unavailable") from None
        if r.status_code == 404:
            raise HTTPException(404, "unknown product")
        if r.status_code != 200:
            raise HTTPException(502, f"inventory error {r.status_code}")
        amount = r.json()["unit_price"] * req.qty

        # 2. Charge the customer
        try:
            p = client.post(
                f"{PAYMENTS_URL}/charge", json={"order_ref": order_id, "amount": amount}
            )
            paid, declined = p.status_code == 200, p.status_code == 402
        except httpx.HTTPError as e:
            log.warning(f"payments unreachable: {type(e).__name__}")
            paid, declined = False, False

        # 3. Undo the reservation if we didn't get paid
        if not paid:
            try:
                client.post(f"{INVENTORY_URL}/release", json=req.model_dump())
            except httpx.HTTPError:
                log.error(f"could not release stock for order {order_id}")

    # 4. Record the outcome
    status = "paid" if paid else ("payment_declined" if declined else "failed")
    _save(order_id, req, amount, status)
    if declined:
        raise HTTPException(402, "payment declined")
    if not paid:
        raise HTTPException(503, "payments unavailable")
    return {"order_id": order_id, "status": status, "amount": amount}


@app.get("/orders/stats")
def order_stats():
    """Order counts by status: a quick view of how the store is doing."""
    with engine.connect() as conn:
        rows = conn.execute(select(orders.c.status, func.count()).group_by(orders.c.status)).all()
    return {status: count for status, count in rows}
