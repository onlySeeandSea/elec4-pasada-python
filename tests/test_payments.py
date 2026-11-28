"""Unit tests for the Xendit client (pasada/services/payments.py). No request leaves the machine."""
import unittest

import requests

from pasada.services.payments import PaymentError, XenditClient, key_problem, map_status, verify_callback_token

from .fakes import FakeResponse, FakeXenditSession

TEST_KEY = "xnd_development_abc123"


class TestKeyChecks(unittest.TestCase):
    def test_accepts_only_test_secret_keys(self):
        self.assertIsNone(key_problem(TEST_KEY))
        self.assertIn("empty", key_problem(""))
        self.assertIn("live", key_problem("xnd_production_real"))
        self.assertIn("PUBLIC", key_problem("xnd_public_development_x"))
        self.assertIn("webhook token", key_problem("someRandomToken123"))

    def test_client_is_off_without_a_usable_key_and_never_calls_xendit(self):
        session = FakeXenditSession()
        for key in ("", "xnd_production_real", "xnd_public_development_x"):
            client = XenditClient(key, session=session)
            self.assertFalse(client.enabled)
            self.assertEqual(client.mode, "off")
            with self.assertRaises(PaymentError) as ctx:
                client.create_invoice("x", 1, "d", "e@x.test", "https://a", "https://b")
            self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(session.calls, [])

    def test_spaces_around_the_key_are_ignored(self):
        self.assertTrue(XenditClient(f"  {TEST_KEY}\n").enabled)


class TestXenditClient(unittest.TestCase):
    def test_creates_a_php_invoice_with_basic_auth(self):
        session = FakeXenditSession(post_response=FakeResponse(200, {
            "id": "inv_1", "invoice_url": "https://checkout-staging.xendit.co/web/inv_1", "status": "PENDING", "expiry_date": "2026-12-02T00:00:00Z"}))
        client = XenditClient(TEST_KEY, base_url="https://api.xendit.test", session=session)
        invoice = client.create_invoice("PS-1-ab", 1200.0, "Boundary", "driver01@pasada.test", "https://app/ok", "https://app/no")
        self.assertEqual(invoice["invoice_url"], "https://checkout-staging.xendit.co/web/inv_1")
        call = session.calls[0]
        self.assertEqual(call["url"], "https://api.xendit.test/v2/invoices")
        self.assertEqual(call["auth"], (TEST_KEY, ""))
        self.assertEqual(call["json"]["currency"], "PHP")
        self.assertEqual(call["json"]["amount"], 1200.0)
        self.assertEqual(call["json"]["success_redirect_url"], "https://app/ok")

    def test_reads_an_invoice_back(self):
        session = FakeXenditSession(get_response=FakeResponse(200, {
            "id": "inv_1", "external_id": "PS-1-ab", "status": "PAID", "amount": 1200, "paid_amount": 1200, "payment_channel": "GCASH"}))
        invoice = XenditClient(TEST_KEY, session=session).get_invoice("inv_1")
        self.assertEqual((invoice["status"], invoice["paid_amount"], invoice["channel"]), ("PAID", 1200.0, "GCASH"))

    def test_xendit_error_becomes_payment_error_without_the_key(self):
        session = FakeXenditSession(post_response=FakeResponse(400, {"error_code": "API_VALIDATION_ERROR", "message": "amount is invalid"}))
        with self.assertRaises(PaymentError) as ctx:
            XenditClient(TEST_KEY, session=session).create_invoice("x", -1, "d", "e@x.test", "https://a", "https://b")
        self.assertIn("amount is invalid", str(ctx.exception))
        self.assertNotIn("xnd_", str(ctx.exception))

    def test_network_failure_becomes_payment_error(self):
        session = FakeXenditSession(error=requests.ConnectionError("down"))
        with self.assertRaises(PaymentError) as ctx:
            XenditClient(TEST_KEY, session=session).get_invoice("inv_1")
        self.assertEqual(ctx.exception.status, 502)

    def test_invoice_without_a_link_is_refused(self):
        session = FakeXenditSession(post_response=FakeResponse(200, {"id": "inv_1"}))
        with self.assertRaises(PaymentError):
            XenditClient(TEST_KEY, session=session).create_invoice("x", 1, "d", "e@x.test", "https://a", "https://b")


class TestHelpers(unittest.TestCase):
    def test_callback_token_must_match_exactly(self):
        self.assertTrue(verify_callback_token("tok-123", "tok-123"))
        self.assertFalse(verify_callback_token("tok-124", "tok-123"))
        self.assertFalse(verify_callback_token(None, "tok-123"))
        self.assertFalse(verify_callback_token("anything", ""))

    def test_status_mapping(self):
        self.assertEqual([map_status(s) for s in ("PAID", "SETTLED", "EXPIRED", "PENDING", None)],
                         ["paid", "paid", "expired", "pending", "pending"])


if __name__ == "__main__":
    unittest.main()
