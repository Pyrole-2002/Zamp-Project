"""Connect claims to bank lines and invoices, and turn them into scoring evidence.

A claim supports a candidate group when it is tied to the group's bank line (same UTR tail,
or same amount around the same date) and/or names the group's invoices (number, PO, or a
description like "July pallet hire invoice for Vapi"). Invoice references are only trusted
within the sender's own invoices: dev shows a customer citing other customers' numbers.
"""

from __future__ import annotations

import bisect
import re
from collections import defaultdict

from .. import config
from ..candidates import InvoiceIndex
from ..models import Candidate, Invoice, ParsedLine
from .schema import Claim

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _description_parts(inv: Invoice) -> tuple[str, str, str]:
    parts = [p.strip() for p in (inv.description or "").split(" - ")]
    service = _norm(parts[0]) if parts else ""
    location = _norm(parts[1]) if len(parts) > 1 else ""
    month = _norm(parts[2])[:3] if len(parts) > 2 else ""
    return service, location, month


class ClaimBook:
    def __init__(self, claims: list[Claim], index: InvoiceIndex, parsed: dict[str, ParsedLine], texts: dict[str, str]):
        self.ix = index
        self.parsed = parsed
        self.claims = claims
        self.texts = {k: _norm(v) for k, v in texts.items()}     # claim source -> normalised text
        self.by_customer: dict[str, list[Claim]] = defaultdict(list)
        self.anonymous: list[Claim] = []
        for c in claims:
            if c.status == "none" and not c.amounts and not c.invoice_numbers:
                continue
            if c.sender_customers:
                for cid in c.sender_customers:
                    self.by_customer[cid].append(c)
            else:
                self.anonymous.append(c)
        self._ref_cache: dict[tuple[int, str], frozenset[str]] = {}
        tail_index: dict[str, list[str]] = defaultdict(list)
        for pl in parsed.values():
            for t in {t[-6:] for t in pl.tokens_digit if len(t) >= 6}:
                tail_index[t].append(pl.line.id)
        self.utr_owner: dict[str, set[str]] = defaultdict(set)    # bank_id -> sender customers via UTR
        for c in claims:
            for u in c.utrs:
                for bid in tail_index.get(u[-6:], ()):
                    self.utr_owner[bid] |= set(c.sender_customers)

        # Indexes so a candidate only looks at the few claims that touch its lines or invoices.
        credits = sorted((pl.line.amount, pl.line.id) for pl in parsed.values() if pl.line.amount > 0)
        amounts = [a for a, _ in credits]
        self.line_claims: dict[str, list[Claim]] = defaultdict(list)
        self.inv_claims: dict[str, list[Claim]] = defaultdict(list)
        for c in claims:
            linked = {bid for u in c.utrs for bid in tail_index.get(u[-6:], ())}
            for amt, tol in c.amounts:
                t = max(tol, 100)
                for _, bid in credits[bisect.bisect_left(amounts, amt - t):bisect.bisect_right(amounts, amt + t)]:
                    if self.date_link(c, parsed[bid], 6):
                        linked.add(bid)
            for bid in linked:
                self.line_claims[bid].append(c)
            for cid in c.sender_customers:
                for iid in self.referenced(c, cid):
                    self.inv_claims[iid].append(c)
        self._evidence_cache: dict = {}

    # -- links ---------------------------------------------------------------------
    @staticmethod
    def utr_link(c: Claim, pl: ParsedLine) -> bool:
        tails = {t[-6:] for t in pl.tokens_digit if len(t) >= 6}
        return any(u[-6:] in tails for u in c.utrs)

    @staticmethod
    def amount_link(c: Claim, paid: int) -> tuple[bool, bool]:
        """(matches, exactly)"""
        for amt, tol in c.amounts:
            if abs(paid - amt) <= max(tol, 100):
                return True, tol <= 100
        return False, False

    @staticmethod
    def date_link(c: Claim, pl: ParsedLine, slack: int = 4) -> bool:
        when = c.when
        return bool(when) and -slack <= (pl.line.date - when).days <= slack

    def referenced(self, c: Claim, customer_id: str) -> frozenset[str]:
        key = (id(c), customer_id)
        if key in self._ref_cache:
            return self._ref_cache[key]
        hits = set()
        text = self.texts.get(c.source, "")
        for inv in self.ix.by_customer.get(customer_id, ()):
            if inv.number is not None and inv.number in c.invoice_numbers:
                hits.add(inv.id)
                continue
            po = re.sub(r"[^A-Z0-9]", "", inv.po.upper())
            if len(po) >= 5 and any(po == k or (len(k) >= 8 and po.endswith(k)) for k in c.po_keys):
                hits.add(inv.id)
                continue
            service, location, month = _description_parts(inv)
            if service and location and month:
                months = {month, _MONTHS_FULL.get(month, month)}
                in_text = (service in text and location in text and any(re.search(rf"\b{m}", text) for m in months))
                in_llm = any(d.service and service in _norm(d.service) or (d.service and _norm(d.service) in service)
                             for d in c.descriptions
                             if _norm(d.location) == location and d.month == month)
                if in_text or in_llm:
                    hits.add(inv.id)
        self._ref_cache[key] = frozenset(hits)
        return self._ref_cache[key]

    def claims_for(self, customer_id: str) -> list[Claim]:
        return self.by_customer.get(customer_id, []) + self.anonymous

    # -- deductions for the generator ---------------------------------------------
    def deductions(self) -> dict[str, tuple[int, ...]]:
        out: dict[str, set[int]] = defaultdict(set)
        for bid, cs in self.line_claims.items():
            pl = self.parsed[bid]
            for c in cs:
                if not (c.deductions or c.deduction_rates) or c.status == "promised":
                    continue
                if pl.customers and c.sender_customers and not (set(pl.customers) & set(c.sender_customers)):
                    continue
                out[pl.line.id] |= set(c.deductions)
                for cid in c.sender_customers:
                    for iid in self.referenced(c, cid):
                        amt = self.ix.invoices[iid].amount
                        for r in c.deduction_rates:
                            out[pl.line.id] |= {round(amt * r), round(amt / (1 + config.GST_RATE) * r)}
        return {k: tuple(sorted(v)) for k, v in out.items()}

    # -- scoring hook -----------------------------------------------------------------
    def evidence(self, cand: Candidate) -> list[tuple[float, str]]:
        key = (cand.bank_ids, cand.invoice_ids, cand.customer_id)
        if key not in self._evidence_cache:
            self._evidence_cache[key] = self._evidence(cand)
        return self._evidence_cache[key]

    def _relevant(self, cand: Candidate) -> list[Claim]:
        seen: dict[int, Claim] = {}
        for b in cand.bank_ids:
            for c in self.line_claims.get(b, ()):
                seen[id(c)] = c
        for i in cand.invoice_ids:
            for c in self.inv_claims.get(i, ()):
                seen[id(c)] = c
        return [c for c in seen.values() if not c.sender_customers or cand.customer_id in c.sender_customers]

    def _evidence(self, cand: Candidate) -> list[tuple[float, str]]:
        group = set(cand.invoice_ids)
        lines = [self.parsed[b] for b in cand.bank_ids]
        total_paid = sum(p.line.amount for p in lines)
        best, why, support = 0.0, "", 0
        for c in self._relevant(cand):
            refs = self.referenced(c, cand.customer_id)
            hit = refs & group
            pts, notes = 0.0, []
            linked = False
            for pl in lines:
                if self.utr_link(c, pl):
                    pts, linked = max(pts, 2.5), True
                    notes.append("same UTR")
                else:
                    ok, exact = self.amount_link(c, pl.line.amount)
                    if not ok and len(lines) == 1:
                        ok, exact = self.amount_link(c, total_paid)
                    if ok and self.date_link(c, pl):
                        pts, linked = max(pts, 1.5 if exact else 1.0), True
                        notes.append("same amount and date")
            if hit == group:
                pts += 1.5
                notes.append("names these invoices")
            elif hit:
                pts += 0.8
                notes.append("names some of these invoices")
            elif linked and refs:
                pts -= 1.0
                notes.append("names other invoices")
            if not linked and hit and any(self.date_link(c, pl, 10) for pl in lines):
                pts += 0.3
            if pts > 0 and len(lines) > 1 and c.part:
                pts += 1.0
                notes.append("says it is a part payment")
            if c.status == "promised":
                pts *= 0.3
                notes.append("only a promise")
            if pts > 0.5:
                support += 1
            if pts > best:
                best, why = pts, f"email {c.source}: " + ", ".join(dict.fromkeys(notes))
        out = []
        if best > 0:
            out.append((min(best + 0.3 * max(0, support - 1), 5.0), why))
        for b in cand.bank_ids:
            owners = self.utr_owner.get(b)
            if owners and cand.customer_id not in owners:
                out.append((-2.0, "an email with this UTR came from another customer"))
        return out


_MONTHS_FULL = {m[:3]: m for m in ("january", "february", "march", "april", "may", "june", "july", "august",
                                   "september", "october", "november", "december")}
