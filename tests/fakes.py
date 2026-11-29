"""Fake HTTP sessions so tests never need the internet."""
from __future__ import annotations

import requests


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeSession:
    """Answers every .get() with the same response (or raises an error) and records the calls."""

    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append({"url": url, "params": params, "timeout": timeout})
        if self.error:
            raise self.error
        return self.response


def offline():
    return FakeSession(error=requests.ConnectionError("no internet in tests"))


class FakeXenditSession:
    """Stands in for requests when testing XenditClient: records calls, returns canned responses."""

    def __init__(self, post_response=None, get_response=None, error=None):
        self.post_response = post_response
        self.get_response = get_response
        self.error = error
        self.calls = []

    def post(self, url, json=None, auth=None, timeout=None):
        self.calls.append({"method": "POST", "url": url, "json": json, "auth": auth, "timeout": timeout})
        if self.error:
            raise self.error
        return self.post_response

    def get(self, url, auth=None, timeout=None, params=None):
        self.calls.append({"method": "GET", "url": url, "auth": auth, "timeout": timeout})
        if self.error:
            raise self.error
        return self.get_response


class FakeXendit:
    """Stands in for XenditClient in app tests: invoices live in memory and a test can mark one paid."""

    enabled = True
    mode = "test"
    disabled_reason = None

    def __init__(self):
        self.invoices = {}
        self.created = []

    def create_invoice(self, external_id, amount, description, payer_email, success_url, failure_url, duration_seconds=86400):
        invoice_id = f"inv_test_{len(self.invoices) + 1:04d}"
        self.invoices[invoice_id] = {"id": invoice_id, "external_id": external_id, "status": "PENDING", "amount": amount,
                                     "paid_amount": 0.0, "channel": None, "paid_at": None}
        self.created.append({"external_id": external_id, "amount": amount, "success_url": success_url, "failure_url": failure_url})
        return {"id": invoice_id, "invoice_url": f"https://checkout-staging.xendit.co/web/{invoice_id}", "status": "PENDING",
                "expires_at": "2099-01-01T00:00:00Z"}

    def get_invoice(self, invoice_id):
        return dict(self.invoices[invoice_id])

    def pay(self, invoice_id, amount=None):
        inv = self.invoices[invoice_id]
        inv.update(status="PAID", paid_amount=amount if amount is not None else inv["amount"], channel="GCASH",
                   paid_at="2026-12-01T10:00:00Z")

    def expire(self, invoice_id):
        self.invoices[invoice_id]["status"] = "EXPIRED"


class FakeHttp:
    """Stands in for requests in routing tests: queues of responses for .get and .post, and a call log."""

    def __init__(self, get=None, post=None, error=None):
        self.get_responses = list(get or [])
        self.post_responses = list(post or [])
        self.error = error
        self.calls = []

    def _next(self, queue, method, url, kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        if self.error:
            raise self.error
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, url, **kwargs):
        return self._next(self.get_responses, "GET", url, kwargs)

    def post(self, url, **kwargs):
        return self._next(self.post_responses, "POST", url, kwargs)


class FakeRouting:
    """Routing for app tests: a straight line, no network. Records every route asked for."""

    providers = ["fake"]

    def __init__(self):
        self.calls = []

    def route(self, start, end):
        from pasada.services.routing import RoutingService
        self.calls.append((tuple(start), tuple(end)))
        return {**RoutingService.estimate(start, end), "source": "osrm", "cached": False}
