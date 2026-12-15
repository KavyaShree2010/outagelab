"""Inventory service: owns the product catalogue and stock levels.

The shop calls it to reserve stock before charging the customer,
and to release stock again if the payment fails.
"""

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, Integer, MetaData, Numeric, String, Table, select, update

from services.common.app import create_service
from services.common.db import db_health, engine

metadata = MetaData()
products = Table(
    "products",
    metadata,
    Column("sku", String(32), primary_key=True),
    Column("name", String(100), nullable=False),
    Column("price", Numeric(10, 2), nullable=False),
    Column("stock", Integer, nullable=False),
)

SEED = [
    ("TEA-01", "Masala chai pack", 149, 1000),
    ("MUG-02", "Steel tumbler", 299, 1000),
    ("BAG-03", "Canvas tote bag", 399, 1000),
    ("LMP-04", "Desk lamp", 899, 1000),
    ("HDP-05", "Wired earphones", 499, 1000),
]
RESTOCK_AMOUNT = 1000  # simulated supplier: refills a product when it runs low


def setup_tables():
    metadata.create_all(engine)
    with engine.begin() as conn:
        if conn.execute(select(products.c.sku).limit(1)).first() is None:
            conn.execute(
                products.insert(),
                [{"sku": s, "name": n, "price": p, "stock": st} for s, n, p, st in SEED],
            )
            log.info("seeded product catalogue")


app, log = create_service("inventory", health_check=db_health, on_startup=setup_tables)


class StockRequest(BaseModel):
    sku: str
    qty: int = Field(gt=0, le=10)


@app.get("/products")
def list_products():
    with engine.connect() as conn:
        rows = conn.execute(select(products)).mappings().all()
    return [{**r, "price": float(r["price"])} for r in rows]


@app.post("/reserve")
def reserve(req: StockRequest):
    """Take stock out for an order. Returns the price so the shop knows what to charge."""
    with engine.begin() as conn:
        row = conn.execute(select(products).where(products.c.sku == req.sku)).mappings().first()
        if row is None:
            raise HTTPException(404, "unknown product")
        stock = row["stock"]
        if stock < req.qty:
            stock += RESTOCK_AMOUNT
            log.info(f"restocked {req.sku}")
        conn.execute(
            update(products).where(products.c.sku == req.sku).values(stock=stock - req.qty)
        )
    return {"sku": req.sku, "qty": req.qty, "unit_price": float(row["price"])}


@app.post("/release")
def release(req: StockRequest):
    """Put stock back, e.g. when the payment failed."""
    with engine.begin() as conn:
        result = conn.execute(
            update(products)
            .where(products.c.sku == req.sku)
            .values(stock=products.c.stock + req.qty)
        )
        if result.rowcount == 0:
            raise HTTPException(404, "unknown product")
    return {"released": req.qty, "sku": req.sku}
