"""Load the data folder into typed records. Bad rows are skipped with a warning, never fatal."""

from __future__ import annotations

import csv
import os

from .models import BankLine, Customer, Dataset, Invoice
from .money import parse_date, to_minor
from .text import trailing_number

MAX_CSV_BYTES = 200 * 2**20      # refuse absurdly large inputs instead of exhausting memory


def _rows(path: str, warnings: list[str]) -> list[dict]:
    if not os.path.isfile(path):
        warnings.append(f"missing file: {os.path.basename(path)}")
        return []
    if os.path.getsize(path) > MAX_CSV_BYTES:
        warnings.append(f"file too large, skipped: {os.path.basename(path)}")
        return []
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        return [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(f)]


def load_dataset(data_dir: str) -> Dataset:
    warnings: list[str] = []
    p = lambda name: os.path.join(data_dir, name)  # noqa: E731

    customers = {}
    for r in _rows(p("customers.csv"), warnings):
        cid = r.get("customer_id")
        if not cid:
            continue
        aliases = tuple(a.strip() for a in (r.get("known_aliases") or "").split(";") if a.strip())
        customers[cid] = Customer(cid, r.get("legal_name", ""), aliases, r.get("notes", ""))

    invoices = {}
    for r in _rows(p("invoices.csv"), warnings):
        amount = to_minor(r.get("amount"))
        inv_date, due = parse_date(r.get("invoice_date")), parse_date(r.get("due_date"))
        if not r.get("invoice_id") or amount is None or amount <= 0 or not due:
            warnings.append(f"bad invoice row skipped: {r.get('invoice_id')}")
            continue
        invoices[r["invoice_id"]] = Invoice(
            id=r["invoice_id"], customer_id=r.get("customer_id", ""), invoice_no=r.get("invoice_no", ""),
            number=trailing_number(r.get("invoice_no", "")), po=r.get("po_number", ""),
            description=r.get("description", ""), amount=amount,
            currency=(r.get("currency") or "INR").upper(), invoice_date=inv_date or due, due_date=due)

    bank = {}
    for r in _rows(p("bank.csv"), warnings):
        amount, d = to_minor(r.get("amount_inr")), parse_date(r.get("date"))
        if not r.get("txn_id") or amount is None or not d:
            warnings.append(f"bad bank row skipped: {r.get('txn_id')}")
            continue
        bank[r["txn_id"]] = BankLine(r["txn_id"], d, r.get("description", ""), amount)

    fx = {}
    for r in _rows(p("fx_rates.csv"), warnings):
        d = parse_date(r.get("date"))
        try:
            rate = float(r.get("inr_per_unit", ""))
        except ValueError:
            continue
        if d and rate > 0:
            fx[((r.get("currency") or "").upper(), d)] = rate

    return Dataset(customers, invoices, bank, fx, p("remittances"), warnings)
