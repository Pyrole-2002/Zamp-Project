"""Generate possible groups (singles, batches, splits) using indexes, never blind search."""

from __future__ import annotations

import bisect
import itertools
import re
from collections import defaultdict
from datetime import date, timedelta

from . import config
from .models import Candidate, Invoice, ParsedLine
from .settlement import FxTable, SettleContext, best_fit


def _po_key(po: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (po or "").upper())


class InvoiceIndex:
    def __init__(self, invoices: dict[str, Invoice], fx: FxTable):
        self.invoices = invoices
        self.fx = fx
        self.inr = sorted((i.amount, i.id) for i in invoices.values() if i.currency == "INR")
        self.inr_amounts = [a for a, _ in self.inr]
        self.foreign = [i for i in invoices.values() if i.currency != "INR"]
        self.by_customer: dict[str, list[Invoice]] = defaultdict(list)
        self.by_number: dict[int, list[str]] = defaultdict(list)
        self.po_tail: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for i in invoices.values():
            self.by_customer[i.customer_id].append(i)
            if i.number is not None:
                self.by_number[i.number].append(i.id)
            key = _po_key(i.po)
            if len(key) >= 6:
                self.po_tail[key[-6:]].append((key, i.id))
        for lst in self.by_customer.values():
            lst.sort(key=lambda i: i.due_date)

    def po_matches(self, pl: ParsedLine) -> set[str]:
        """Invoices whose PO number appears in the bank text (whole or as a 6+ char tail)."""
        out = set()
        for tok in pl.tokens_alnum:
            for key, iid in self.po_tail.get(tok[-6:], ()):
                if key in tok or (len(tok) >= 6 and key.endswith(tok)):
                    out.add(iid)
        return out

    def referenced(self, pl: ParsedLine) -> set[str]:
        return {iid for n in pl.invoice_numbers for iid in self.by_number.get(n, ())}


def date_ok(inv: Invoice, day: date) -> bool:
    return (inv.invoice_date - timedelta(days=config.SEARCH_BEFORE_INVOICE_DAYS) <= day
            <= inv.due_date + timedelta(days=config.SEARCH_AFTER_DUE_DAYS))


class Generator:
    def __init__(self, index: InvoiceIndex, deductions: dict[str, tuple[int, ...]] | None = None):
        self.ix = index
        self.deductions = deductions or {}     # bank_id -> explained deduction amounts (from claims)

    def _ctx(self, pl: ParsedLine, invs: list[Invoice]) -> SettleContext:
        return SettleContext(gateway=bool(pl.gateway), foreign=any(i.currency != "INR" for i in invs),
                             explained_deductions=self.deductions.get(pl.line.id, ()))

    def _fit(self, pls: list[ParsedLine], invs: list[Invoice]) -> str | None:
        paid = sum(p.line.amount for p in pls)
        last = max(p.line.date for p in pls)
        ctx = self._ctx(pls[0], invs)
        return best_fit(self.ix.fx.expected_inr(invs, last), paid, ctx)

    @staticmethod
    def _customer_of(invs: list[Invoice]) -> str:
        return invs[0].customer_id

    # -- singles ---------------------------------------------------------------------
    def singles(self, pl: ParsedLine, open_ids: set[str]) -> list[Candidate]:
        paid, day = pl.line.amount, pl.line.date
        hi = int(paid / (1 - config.GATEWAY_MAX_FRACTION)) + config.BANK_FEE_MAX + 1
        if self.deductions.get(pl.line.id):
            hi += max(self.deductions[pl.line.id])
        ids = [iid for _, iid in self.ix.inr[bisect.bisect_left(self.ix.inr_amounts, paid - 100):
                                              bisect.bisect_right(self.ix.inr_amounts, hi)]]
        ids += [i.id for i in self.ix.foreign]
        out = []
        for iid in ids:
            if iid not in open_ids:
                continue
            inv = self.ix.invoices[iid]
            if not date_ok(inv, day):
                continue
            model = self._fit([pl], [inv])
            if model:
                out.append(Candidate((pl.line.id,), (iid,), inv.customer_id, model))
        return out

    # -- batches ---------------------------------------------------------------------
    def batches(self, pl: ParsedLine, open_ids: set[str], anonymous: bool) -> list[Candidate]:
        paid, day = pl.line.amount, pl.line.date
        refs = self.ix.referenced(pl) | self.ix.po_matches(pl)
        if pl.customers:
            customers = set(pl.customers)
        elif refs:
            customers = {self.ix.invoices[i].customer_id for i in refs}
        elif anonymous:
            customers = set(self.ix.by_customer)
        else:
            return []
        upper = paid / (1 - config.GATEWAY_MAX_FRACTION) * 1.01 + config.BANK_FEE_MAX
        out = []
        for cid in customers:
            pool = [i for i in self.ix.by_customer.get(cid, ())
                    if i.id in open_ids
                    and day - timedelta(days=config.BATCH_DUE_BEFORE_DAYS) <= i.due_date
                    <= day + timedelta(days=config.BATCH_DUE_AFTER_DAYS)
                    and i.invoice_date <= day + timedelta(days=7)]
            if len(pool) < config.BATCH_MIN:
                continue
            pool.sort(key=lambda i: (i.id not in refs, abs((day - i.due_date).days - 5)))
            pool = pool[:config.BATCH_POOL_MAX]
            approx = {i.id: (i.amount if i.currency == "INR" else self._approx_inr(i, day)) for i in pool}
            for size in range(config.BATCH_MIN, min(config.BATCH_MAX, len(pool)) + 1):
                for combo in itertools.combinations(pool, size):
                    s = sum(approx[i.id] for i in combo)
                    if s < paid - 100 or s > upper:
                        continue
                    model = self._fit([pl], list(combo))
                    if model:
                        out.append(Candidate((pl.line.id,), tuple(i.id for i in combo), cid, model))
        return out

    def _approx_inr(self, inv: Invoice, day: date) -> int:
        r = self.ix.fx.rate(inv.currency, day)
        return round(inv.amount * r) if r else 0

    # -- splits ----------------------------------------------------------------------
    def splits(self, lines: list[ParsedLine], open_ids: set[str]) -> list[Candidate]:
        """Two bank lines that together pay one invoice."""
        out = []
        for iid in open_ids:
            inv = self.ix.invoices[iid]
            exp = inv.amount if inv.currency == "INR" else self._approx_inr(inv, inv.due_date)
            eligible = [p for p in lines
                        if date_ok(inv, p.line.date) and p.line.amount < exp
                        and (not p.customers or inv.customer_id in p.customers)]
            if len(eligible) < 2:
                continue
            eligible.sort(key=lambda p: p.line.amount)
            amounts = [p.line.amount for p in eligible]
            for a_i, a in enumerate(eligible):
                lo = bisect.bisect_left(amounts, exp - a.line.amount - config.BANK_FEE_MAX - 100, a_i + 1)
                hi = bisect.bisect_right(amounts, exp - a.line.amount + 100 + int(exp * 0.006), a_i + 1)
                for b in eligible[lo:hi]:
                    if abs((a.line.date - b.line.date).days) > config.SPLIT_MAX_DAYS:
                        continue
                    pair = sorted((a, b), key=lambda p: p.line.date)
                    model = self._fit(pair, [inv])
                    if model:
                        out.append(Candidate(tuple(p.line.id for p in pair), (iid,), inv.customer_id, model))
        return out
