"""Unit tests for the deterministic core. Run: py -3.11 -m unittest discover -s tests"""

import os
import sys
import unittest
from datetime import date

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from recon import config  # noqa: E402
from recon.bank_parser import BankParser  # noqa: E402
from recon.customers import NameResolver, build_profiles  # noqa: E402
from recon.engine import validate_output  # noqa: E402
from recon.models import BankLine, Customer, Invoice  # noqa: E402
from recon.money import parse_amounts, to_minor  # noqa: E402
from recon.policy import Policy  # noqa: E402
from recon.reversals import pair_reversals  # noqa: E402
from recon.settlement import SettleContext, best_fit  # noqa: E402

CUSTOMERS = {
    "A": Customer("A", "Kaveri Motors LLP", ("KAVERI MOTORS",), ""),
    "B": Customer("B", "Kaveri Pharma LLP", (), ""),
    "C": Customer("C", "Crestline Software Private Limited", (), ""),
    "D": Customer("D", "Crestline Packaging Pvt Ltd", (), ""),
    "E": Customer("E", "Northwind Motors LLP", (), "Customer trades as 'QuickKart' and settles through a payment gateway."),
}
D = date(2026, 8, 1)
INVOICES = {
    "I1": Invoice("I1", "A", "KS/26-27/0412", 412, "KAV/PO/26/118", "x", 14576894, "INR", D, D),
    "I2": Invoice("I2", "B", "KS/26-27/0440", 440, "4500072392", "x", 5310000, "INR", D, D),
}


def parser():
    return BankParser(NameResolver(build_profiles(CUSTOMERS)), INVOICES)


def line(desc, amount, day=D, bid="B1"):
    return BankLine(bid, day, desc, to_minor(str(amount)))


class MoneyTests(unittest.TestCase):
    def test_indian_grouping(self):
        self.assertEqual(to_minor("1,23,900.50"), 12390050)
        self.assertEqual(to_minor("123900"), 12390000)
        self.assertIsNone(to_minor("abc"))

    def test_lakh_is_approximate(self):
        (amount, tol), = parse_amounts("paid ₹0.52 lakh yesterday")
        self.assertEqual(amount, 5200000)
        self.assertEqual(tol, 50000)   # half of 0.01 lakh = INR 500

    def test_rupee_amount(self):
        self.assertIn((15930000, 0), parse_amounts("amount of Rs.1,59,300.00 was paid"))


class ResolverTests(unittest.TestCase):
    def setUp(self):
        self.r = NameResolver(build_profiles(CUSTOMERS))

    def test_truncated_prefix_disambiguates(self):
        self.assertEqual(self.r.resolve("KAVERIPHAR"), {"B": 1.0})
        self.assertEqual(self.r.resolve("CRESTLINE PA"), {"D": 1.0})

    def test_shared_prefix_is_ambiguous(self):
        self.assertEqual(set(self.r.resolve("KAVERI")), {"A", "B"})

    def test_trading_name_from_notes(self):
        self.assertEqual(self.r.resolve("QUICKKART"), {"E": 1.0})

    def test_person_is_not_a_customer(self):
        self.assertEqual(self.r.resolve("SNEHA RAO"), {})


class BankParserTests(unittest.TestCase):
    def test_invoice_refs_in_many_shapes(self):
        p = parser()
        self.assertEqual(p.parse(line("NEFT CR SAFFRON LLP BILL 0510 0511 0512", 1)).invoice_numbers, (510, 511, 512))
        self.assertEqual(p.parse(line("IMPS-6425-KAVERI PHARMA LLP-KS/26-27/0440", 1)).invoice_numbers, (440,))

    def test_gateway_and_unknown_party(self):
        p = parser()
        g = p.parse(line("RZP/642524004883/QUICKKART", 1))
        self.assertEqual((g.gateway, g.customers), ("RZP", {"E": 1.0}))
        t = p.parse(line("TRF FROM SNEHA RAO", 1))
        self.assertTrue(BankParser.has_unknown_party(t))

    def test_non_customer_credit(self):
        self.assertEqual(parser().parse(line("INSURANCE CLAIM SETTL", 100)).kind, "non_customer")


class ReversalTests(unittest.TestCase):
    def test_bounce_pairs_with_reference_tail(self):
        p = parser()
        lines = [p.parse(line("NEFT/642523545961/SILVERLINE/", 23600, date(2026, 8, 30), "C1")),
                 p.parse(line("NEFT/642523545000/OTHER/", 23600, date(2026, 9, 3), "C2")),
                 p.parse(line("RETURN NEFT 642523545961 ACCT CLOSED", -23600, date(2026, 9, 4), "D1"))]
        self.assertEqual(pair_reversals(lines), {"C1": "D1"})


class SettlementTests(unittest.TestCase):
    def test_models(self):
        ctx = SettleContext()
        self.assertEqual(best_fit([100000], 100000, ctx), "exact")
        self.assertEqual(best_fit([100000], 100000 - 4720, ctx), "bank_fee")
        self.assertIsNone(best_fit([100000], 100000 - config.BANK_FEE_MAX - 1, ctx))
        self.assertEqual(best_fit([1000000], 980000, SettleContext(gateway=True)), "gateway")
        self.assertEqual(best_fit([1000000], 996000, SettleContext(foreign=True)), "fx")
        self.assertEqual(best_fit([1000000], 980000, SettleContext(explained_deductions=(20000,))), "explained")


class PolicyTests(unittest.TestCase):
    def test_thresholds_follow_prices(self):
        default = Policy(None)
        self.assertEqual(default.decide(0.90), "match")
        self.assertEqual(default.decide(0.60), "review")
        self.assertEqual(default.decide(0.20), "skip")
        harsh = Policy({"wrong_match": -5000, "review": -300})
        self.assertEqual(harsh.decide(0.90), "skip")
        self.assertEqual(harsh.decide(0.92), "match")
        lenient = Policy({"wrong_match": -1000, "review": -50})
        self.assertEqual(lenient.decide(0.80), "match")
        self.assertEqual(lenient.decide(0.20), "review")


class OutputTests(unittest.TestCase):
    def test_duplicates_and_unknown_ids_dropped(self):
        out = {"matches": [{"bank_ids": ["B1"], "invoice_ids": ["I1"]}, {"bank_ids": ["B1"], "invoice_ids": ["I2"]}],
               "needs_review": [{"bank_ids": ["B9"], "invoice_ids": ["I2"]}, {"bank_ids": [], "invoice_ids": ["I2"]}]}
        clean = validate_output(out, {"B1", "B2"}, {"I1", "I2"})
        self.assertEqual(clean, {"matches": [{"bank_ids": ["B1"], "invoice_ids": ["I1"]}], "needs_review": []})


def _load_answers():
    import json
    with open(os.path.join(HERE, "answers_dev.json"), encoding="utf-8") as f:
        return json.load(f)


class EndToEndDevTests(unittest.TestCase):
    def test_dev_has_no_wrong_matches(self):
        import json
        from recon.engine import Engine
        res = Engine(os.path.join(HERE, "data"), None).run()
        truth = {(frozenset(g["bank_ids"]), frozenset(g["invoice_ids"]))
                 for g in _load_answers()["groups"]}
        wrong = [g for g in res.matches if (frozenset(g["bank_ids"]), frozenset(g["invoice_ids"])) not in truth]
        self.assertEqual(wrong, [])

    def test_missing_data_dir_does_not_crash(self):
        from recon.engine import Engine
        res = Engine(os.path.join(HERE, "no-such-dir"), None).run()
        self.assertEqual(res.as_output(), {"matches": [], "needs_review": []})


if __name__ == "__main__":
    unittest.main()
