"""Online boundary payment through Xendit (Invoices API), TEST MODE ONLY.

Docs: https://docs.xendit.co/apidocs  ·  POST /v2/invoices  ·  GET /v2/invoices/{id}

- The secret key stays on the server; the browser only ever sees Xendit's checkout link.
- `session` is injectable (anything with .post() and .get(), like the requests module),
  so unit tests use a fake and never call Xendit.
- Live keys (xnd_production_...) are refused: this is a class sample and must never move real money.
"""
from __future__ import annotations

import hmac
import logging

import requests

log = logging.getLogger(__name__)

TEST_PREFIX = "xnd_development_"
LIVE_PREFIX = "xnd_production_"


class PaymentError(Exception):
    """Xendit refused the request, could not be reached, or online payment is not set up."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def key_problem(secret_key: str) -> str | None:
    """Why this key cannot be used, or None when it is a test key. Never echoes the key."""
    if not secret_key:
        return "Online payment is not set up yet (XENDIT_SECRET_KEY is empty)."
    if secret_key.startswith(LIVE_PREFIX):
        return "A live Xendit key was given. This sample only accepts test keys (xnd_development_...)."
    if secret_key.startswith("xnd_public_"):
        return "XENDIT_SECRET_KEY holds the PUBLIC key. Use the secret key; it starts with xnd_development_."
    if not secret_key.startswith("xnd_"):
        return "XENDIT_SECRET_KEY does not start with xnd_. It may hold the webhook token instead of the key."
    if not secret_key.startswith(TEST_PREFIX):
        return "XENDIT_SECRET_KEY must be a test key that starts with xnd_development_."
    return None


def verify_callback_token(received: str | None, expected: str) -> bool:
    """Xendit sends the webhook verification token in x-callback-token. Compare in constant time."""
    if not expected or not received:
        return False
    return hmac.compare_digest(received.encode(), expected.encode())


def map_status(xendit_status: str | None) -> str:
    return {"PAID": "paid", "SETTLED": "paid", "EXPIRED": "expired"}.get(xendit_status or "", "pending")


class XenditClient:
    """Creates hosted checkout pages (invoices) and reads them back."""

    def __init__(self, secret_key: str = "", base_url: str = "https://api.xendit.co", session=requests, timeout: float = 10):
        self._secret_key = (secret_key or "").strip()
        self.base_url = base_url.rstrip("/")
        self.session = session
        self.timeout = timeout
        self.disabled_reason = key_problem(self._secret_key)
        if self.disabled_reason and self._secret_key:
            log.warning("Xendit: %s Online payment is turned off.", self.disabled_reason)

    @property
    def enabled(self) -> bool:
        return self.disabled_reason is None

    @property
    def mode(self) -> str:
        return "test" if self.enabled else "off"

    def _call(self, method: str, path: str, payload: dict | None = None) -> dict:
        if not self.enabled:
            raise PaymentError(self.disabled_reason, 503)
        try:
            send = self.session.post if method == "POST" else self.session.get
            kwargs = {"auth": (self._secret_key, ""), "timeout": self.timeout}
            if payload is not None:
                kwargs["json"] = payload
            response = send(f"{self.base_url}{path}", **kwargs)
        except requests.RequestException as exc:
            raise PaymentError(f"Cannot reach Xendit ({exc.__class__.__name__}). Please try again.") from exc
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code >= 400:
            # Xendit errors look like {"error_code": ..., "message": ...}. Never include the key.
            raise PaymentError(f"Xendit refused the request: {data.get('message') or data.get('error_code') or response.status_code}")
        return data

    def create_invoice(self, external_id: str, amount: float, description: str, payer_email: str,
                       success_url: str, failure_url: str, duration_seconds: int = 86400) -> dict:
        data = self._call("POST", "/v2/invoices", {
            "external_id": external_id,
            "amount": amount,
            "currency": "PHP",
            "description": description,
            "payer_email": payer_email,
            "invoice_duration": duration_seconds,
            "success_redirect_url": success_url,
            "failure_redirect_url": failure_url,
        })
        if not data.get("id") or not data.get("invoice_url"):
            raise PaymentError("Xendit returned an invoice without an ID or checkout link")
        return {"id": data["id"], "invoice_url": data["invoice_url"], "status": data.get("status"), "expires_at": data.get("expiry_date")}

    def get_invoice(self, invoice_id: str) -> dict:
        data = self._call("GET", f"/v2/invoices/{invoice_id}")
        return {
            "id": data.get("id"),
            "external_id": data.get("external_id"),
            "status": data.get("status"),
            "amount": float(data.get("amount") or 0),
            "paid_amount": float(data.get("paid_amount") or data.get("amount") or 0),
            "channel": data.get("payment_channel") or data.get("payment_method"),
            "paid_at": data.get("paid_at"),
        }
