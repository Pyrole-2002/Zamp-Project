"""Starter: greedy one-to-one matching on amount, no LLM."""

import csv
import os
from datetime import date, timedelta


def read(data_dir, name):
    with open(os.path.join(data_dir, name)) as f:
        return list(csv.DictReader(f))


def solve(data_dir, prices, llm):
    invoices = read(data_dir, "invoices.csv")
    bank = read(data_dir, "bank.csv")
    fx = {(r["currency"], r["date"]): float(r["inr_per_unit"]) for r in read(data_dir, "fx_rates.csv")}

    open_inv = sorted(invoices, key=lambda i: i["due_date"])
    used = set()
    matches = []
    for b in bank:
        amt = float(b["amount_inr"])
        if amt <= 0:
            continue
        d = date.fromisoformat(b["date"])
        best = None
        for inv in open_inv:
            if inv["invoice_id"] in used:
                continue
            due = date.fromisoformat(inv["due_date"])
            if not (due - timedelta(days=3) <= d <= due + timedelta(days=15)):
                continue
            expected = float(inv["amount"])
            if inv["currency"] != "INR":
                expected *= fx[(inv["currency"], d.isoformat())]
            if abs(expected - amt) <= max(50, 0.025 * expected):
                if inv["invoice_no"].split("/")[-1] in b["description"]:
                    best = inv
                    break
                best = best or inv
        if best:
            used.add(best["invoice_id"])
            matches.append({"bank_ids": [b["txn_id"]], "invoice_ids": [best["invoice_id"]]})
    return {"matches": matches, "needs_review": []}
