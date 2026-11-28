"""Paying the day's boundary online with Xendit (TEST MODE ONLY).

1. The driver presses "Pay boundary online"  -> start_checkout()
   The amount comes from the database (never from the browser); an open checkout is reused.
2. The driver pays on Xendit's hosted page (test GCash, Maya, QR Ph or a test card).
3. Xendit sends the driver back to /boundaries/return -> confirm()
   Pasada reads the invoice back from Xendit and only then marks the boundary paid.
   The same confirm() runs for the "Check payment" button and for the optional webhook,
   and a second confirmation of the same payment changes nothing.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone

from . import repository as repo
from .services.payments import PaymentError, map_status


class CheckoutRefused(Exception):
    """The driver cannot pay this boundary online (not theirs, already paid, ...)."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def start_checkout(conn, payments, driver: dict, boundary_id: int, return_url: str) -> dict:
    """Return {"checkout_url", "external_id", "amount", "reused"} for one unpaid boundary."""
    if not payments.enabled:
        raise CheckoutRefused(payments.disabled_reason, 503)
    boundary = repo.get_boundary(conn, boundary_id)
    if boundary["driver_id"] != driver["id"]:
        raise CheckoutRefused("You can only pay your own boundary.", 403)
    if boundary["status"] == "paid":
        raise CheckoutRefused("This boundary is already paid.", 409)

    now = datetime.now(timezone.utc).isoformat()
    existing = repo.open_checkout(conn, boundary_id, boundary["amount"], now)
    if existing:
        return {"checkout_url": existing["checkout_url"], "external_id": existing["external_id"],
                "amount": existing["amount"], "reused": True}

    external_id = f"PS-{boundary_id}-{secrets.token_hex(4)}"
    repo.create_online_payment(conn, boundary_id, driver["id"], external_id, boundary["amount"])
    try:
        invoice = payments.create_invoice(
            external_id=external_id,
            amount=boundary["amount"],
            description=f"Pasada boundary for {boundary['plate_no']} on {boundary['work_date']} (TEST MODE)",
            payer_email=driver["email"],
            success_url=f"{return_url}?ref={external_id}",
            failure_url=f"{return_url}?ref={external_id}&cancelled=1",
        )
    except PaymentError:
        repo.set_online_status(conn, external_id, "expired", "Checkout could not be created")
        raise
    repo.attach_invoice(conn, external_id, invoice["id"], invoice["invoice_url"], invoice["expires_at"])
    return {"checkout_url": invoice["invoice_url"], "external_id": external_id, "amount": boundary["amount"], "reused": False}


def confirm(conn, payments, external_id: str, invoice_id: str | None = None) -> dict:
    """Ask Xendit about one checkout and record the result.

    Returns {"status": "paid" | "pending" | "expired" | "review" | "unknown", "receipt_no", "duplicate"}.
    """
    online = repo.find_online_payment(conn, external_id)
    if online is None:
        return {"status": "unknown", "receipt_no": None, "duplicate": False}
    if online["status"] in ("paid", "review"):
        return {"status": online["status"], "receipt_no": online["receipt_no"], "duplicate": True}
    if invoice_id and online["invoice_id"] and invoice_id != online["invoice_id"]:
        raise CheckoutRefused("Invoice ID does not match this payment.", 400)
    if not online["invoice_id"]:
        return {"status": online["status"], "receipt_no": None, "duplicate": False}

    invoice = payments.get_invoice(online["invoice_id"])  # never trust the redirect or webhook body alone
    if invoice["external_id"] != external_id:
        raise CheckoutRefused("Invoice belongs to a different payment.", 400)
    result = map_status(invoice["status"])
    if result == "expired":
        repo.set_online_status(conn, external_id, "expired")
        return {"status": "expired", "receipt_no": None, "duplicate": False}
    if result != "paid":
        return {"status": "pending", "receipt_no": None, "duplicate": False}
    paid_at = invoice["paid_at"] or datetime.now(timezone.utc).isoformat()
    return repo.complete_online_payment(conn, external_id, invoice["paid_amount"], invoice["channel"], online["invoice_id"], paid_at)
