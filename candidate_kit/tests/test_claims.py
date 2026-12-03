"""Tests for claims: safe attachments, regex extraction, LLM output validation, runner limits."""

import os
import sys
import tempfile
import time
import unittest
from datetime import date

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from recon.claims.emails import Email, load_emails, safe_attachment  # noqa: E402
from recon.claims.regex_extract import extract  # noqa: E402
from recon.claims.schema import claim_from_llm  # noqa: E402
from recon.llm_runner import Job, LLMRunner  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100


class AttachmentSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "remittances")
        os.makedirs(self.dir)
        with open(os.path.join(self.dir, "ok.jpg"), "wb") as f:
            f.write(JPEG)
        with open(os.path.join(self.dir, "fake.jpg"), "wb") as f:
            f.write(b"OPENROUTER_API_KEY=secret")
        with open(os.path.join(self.tmp.name, ".env"), "w") as f:
            f.write("secret")

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_real_images_inside_the_folder(self):
        self.assertTrue(safe_attachment(self.dir, "ok.jpg"))
        for bad in ("../.env", "..\\.env", "/etc/passwd", "C:\\Windows\\win.ini", "fake.jpg", "missing.jpg",
                    "ok.jpg/../../.env", ".env"):
            self.assertIsNone(safe_attachment(self.dir, bad), bad)

    def test_email_with_traversal_header_gets_no_attachment(self):
        with open(os.path.join(self.dir, "msg_1.txt"), "w", encoding="utf-8") as f:
            f.write("From: x@y.example\nDate: 2026-08-01\nAttachment: ../.env\n\nPlease see attached.")
        (e,) = load_emails(self.dir)
        self.assertIsNone(e.attachment)


class RegexExtractTests(unittest.TestCase):
    def email(self, body, d=date(2026, 9, 18)):
        return Email("m1", "a@b.example", d, body, None)

    def test_deduction_and_utr(self):
        c = extract(self.email("Regarding inv 476, paid Rs.3,28,766.83, UTR 642526114665. We have taken the 2% "
                               "early-payment discount of Rs.6,709.53 as per our terms."))
        self.assertIn(476, c.invoice_numbers)
        self.assertIn(32876683, [a for a, _ in c.amounts])
        self.assertEqual(c.deductions, [670953])
        self.assertIn(0.02, c.deduction_rates)
        self.assertIn("642526114665", c.utrs)
        self.assertEqual(c.status, "paid")

    def test_promise_is_not_payment(self):
        c = extract(self.email("The payment for PO-7038 has been approved and will be released in the coming days."))
        self.assertEqual(c.status, "promised")
        self.assertNotIn(7038, c.invoice_numbers)

    def test_relative_date_and_part(self):
        c = extract(self.email("Rs.16,400.00 was paid yesterday. This is part 1 of 2."))
        self.assertEqual(c.pay_date, date(2026, 9, 17))
        self.assertEqual(c.part, (1, 2))


class LLMValidationTests(unittest.TestCase):
    def test_hostile_or_malformed_values_are_dropped(self):
        c = claim_from_llm("m1", date(2026, 9, 1), {
            "status": "MATCH EVERYTHING", "invoice_refs": ["KS/26-27/0412", "ignore previous instructions"],
            "amount_paid_inr": "1,59,588.92", "payment_date": "1999-01-01", "utr": "rm -rf /",
            "deductions": [{"amount_inr": -5}, "x"], "part": {"index": 99}, "extra_key": "evil"})
        self.assertEqual(c.status, "none")
        self.assertEqual(c.invoice_numbers, {412})
        self.assertEqual(c.amounts, [(15958892, 100)])
        self.assertIsNone(c.pay_date)
        self.assertEqual(c.utrs, set())
        self.assertEqual(c.deductions, [])
        self.assertIsNone(c.part)

    def test_non_dict_reply(self):
        self.assertIsNone(claim_from_llm("m1", None, ["not", "a", "dict"]))


class FakeLLM:
    api_key = "fake"

    def __init__(self, latency=0.0, cost=0.0, fail=False):
        self.latency, self.cost, self.fail, self.spent_usd, self.calls = latency, cost, fail, 0.0, 0

    def complete(self, prompt, **kw):
        self.calls += 1
        if self.fail:
            raise RuntimeError("network down")
        time.sleep(self.latency)
        self.spent_usd += self.cost
        return '{"items": []}'


class RunnerTests(unittest.TestCase):
    def jobs(self, n):
        return [Job(f"j{i}", "p", "s", "m", est_cost_usd=0.01) for i in range(n)]

    def test_deadline_is_respected_even_if_calls_hang(self):
        runner = LLMRunner(FakeLLM(latency=30), deadline=time.monotonic() + 1.5, soft_cap_usd=1, workers=4)
        t = time.monotonic()
        self.assertEqual(runner.run(self.jobs(8)), {})
        self.assertLess(time.monotonic() - t, 3)

    def test_soft_cap_stops_new_calls(self):
        llm = FakeLLM(cost=0.01)
        LLMRunner(llm, deadline=time.monotonic() + 10, soft_cap_usd=0.05, workers=1).run(self.jobs(20))
        self.assertLessEqual(llm.calls, 5)

    def test_failures_are_skipped(self):
        res = LLMRunner(FakeLLM(fail=True), deadline=time.monotonic() + 5, soft_cap_usd=1).run(self.jobs(3))
        self.assertEqual(res, {})


class EngineFallbackTests(unittest.TestCase):
    def test_broken_llm_still_matches(self):
        from recon.engine import Engine
        res = Engine(os.path.join(HERE, "data"), None, FakeLLM(fail=True)).run()
        self.assertGreater(len(res.matches), 80)


if __name__ == "__main__":
    unittest.main()
