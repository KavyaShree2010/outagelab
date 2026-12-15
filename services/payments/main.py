"""Payments service: a simulated payment gateway (like a mock Razorpay/UPI).

No real money and no real accounts: it approves most payments,
declines a small share like a real gateway would, and returns a transaction id.
"""

import os
import random
import uuid

from fastapi import HTTPException
from pydantic import BaseModel, Field

from services.common.app import create_service

app, log = create_service("payments")

# Real gateways decline some payments (insufficient funds, wrong PIN...). 2% here.
DECLINE_RATE = float(os.getenv("DECLINE_RATE", "0.02"))


class Charge(BaseModel):
    order_ref: str
    amount: float = Field(gt=0, le=100_000)


@app.post("/charge")
def charge(req: Charge):
    if random.random() < DECLINE_RATE:
        log.info(f"declined {req.order_ref}")
        raise HTTPException(402, "payment declined")
    return {"status": "captured", "order_ref": req.order_ref, "txn_id": uuid.uuid4().hex[:16]}
