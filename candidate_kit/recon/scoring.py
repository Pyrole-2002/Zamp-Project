"""Turn the evidence behind a candidate group into a log-odds score.

The weights live in config.py. Every point added is also written to `candidate.reasons`,
so a person can see why the engine believed a match.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from typing import Callable

from . import config
from .bank_parser import BankParser
from .candidates import InvoiceIndex
from .models import Candidate, ParsedLine


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-50.0, min(50.0, x))))


def date_points(lag: int) -> float:
    lo, hi = config.USUAL_LAG
    if lo <= lag <= hi:
        return config.W_DATE_USUAL
    if lo - 4 <= lag < lo or hi < lag <= hi + 10:
        return config.W_DATE_NEAR
    if lag < lo:
        return max(config.W_DATE_FLOOR, (lo - lag) * config.W_DATE_EARLY_PER_DAY)
    return max(config.W_DATE_FLOOR, (lag - hi) * config.W_DATE_LATE_PER_DAY)


# Extra evidence sources (email claims, ...) plug in here: fn(candidate) -> [(points, reason)].
EvidenceHook = Callable[[Candidate], list[tuple[float, str]]]


class Scorer:
    def __init__(self, index: InvoiceIndex, parsed: dict[str, ParsedLine], hooks: list[EvidenceHook] | None = None):
        self.ix = index
        self.parsed = parsed
        self.hooks = hooks or []
        self.lag_profile: dict[str, tuple[float, int]] = {}   # customer -> (median lag, n)

    # -- learning from confident matches ------------------------------------------
    def learn_lags(self, accepted: list[Candidate]) -> None:
        lags = defaultdict(list)
        for c in accepted:
            if len(c.invoice_ids) == 1 and len(c.bank_ids) == 1 and max(c.probability, sigmoid(c.score)) >= config.LAG_PROFILE_MIN_CONFIDENCE:
                inv = self.ix.invoices[c.invoice_ids[0]]
                lags[inv.customer_id].append((self.parsed[c.bank_ids[0]].line.date - inv.due_date).days)
        # Only customers who pay like clockwork (e.g. fixed-fee retainers) get a profile;
        # for everyone else the lag varies too much to be evidence.
        self.lag_profile = {cid: (statistics.median(v), len(v)) for cid, v in lags.items()
                            if len(v) >= config.LAG_PROFILE_MIN_POINTS
                            and max(v) - min(v) <= config.LAG_PROFILE_MAX_SPREAD}

    # -- scoring -------------------------------------------------------------------
    def _identity(self, pl: ParsedLine, c: Candidate) -> list[tuple[float, str]]:
        out = []
        group = set(c.invoice_ids)
        cited = self.ix.referenced(pl) | self.ix.po_matches(pl)
        if cited:
            hit = cited & group
            if hit == group:
                out.append((config.W_REF_ALL, "bank text cites every invoice"))
            elif hit:
                out.append((config.W_REF_SOME, "bank text cites some invoices"))
            else:
                owners = {self.ix.invoices[i].customer_id for i in cited}
                if c.customer_id in owners:
                    out.append((config.W_REF_OTHER_SAME_CUSTOMER, "bank text cites another invoice"))
                else:
                    out.append((config.W_REF_OTHER_CUSTOMER, "bank text cites another customer's invoice"))
        if pl.customers:
            if c.customer_id in pl.customers:
                s = pl.customers[c.customer_id]
                out.append((config.W_NAME * s, f"payer name matches customer (strength {s:.2f})"))
            else:
                out.append((config.W_NAME_CONFLICT, "payer name is a different customer"))
        elif BankParser.has_unknown_party(pl):
            out.append((config.W_UNKNOWN_PARTY, f"payer '{pl.name_text}' is not a known customer"))
        if pl.kind == "non_customer":
            out.append((config.W_NON_CUSTOMER, "looks like a non-customer credit"))
        return out

    def _date(self, c: Candidate) -> list[tuple[float, str]]:
        day = max(self.parsed[b].line.date for b in c.bank_ids)
        invs = [self.ix.invoices[i] for i in c.invoice_ids]
        lags = [(day - i.due_date).days for i in invs]
        pts = sum(date_points(l) for l in lags) / len(lags)
        out = [(pts, f"payment lag {lags} days")]
        prof = self.lag_profile.get(c.customer_id)
        if prof and len(invs) == 1:
            dev = abs(lags[0] - prof[0])
            if dev <= 2:
                out.append((1.0, "matches this customer's usual payment lag"))
            elif dev > 5:
                out.append((max(-2.0, -0.1 * (dev - 5)), "unlike this customer's usual payment lag"))
        return out

    def score(self, c: Candidate) -> None:
        n_b, n_i = len(c.bank_ids), len(c.invoice_ids)
        if n_b > 1:
            parts = [(config.PRIOR_SPLIT, "split payment")]
        elif n_i > 1:
            parts = [(config.PRIOR_BATCH + config.PRIOR_BATCH_EXTRA_INVOICE * (n_i - 2), f"batch of {n_i}")]
        else:
            parts = [(config.PRIOR_SINGLE, "single")]
        per_line = [self._identity(self.parsed[b], c) for b in c.bank_ids]
        if n_b == 1:
            parts += per_line[0]
        else:
            totals = [sum(p for p, _ in pl) for pl in per_line]
            best = max(range(n_b), key=lambda k: totals[k])
            worst = min(range(n_b), key=lambda k: totals[k])
            parts += per_line[best]
            if totals[worst] < 0:
                parts += per_line[worst]
            if all(t <= 0 for t in totals):
                parts.append((-1.5, "no line of the split identifies the payer"))
        parts.append((config.W_AMOUNT[c.model], f"amount closes ({c.model})"))
        if c.model == "exact":
            total = sum(self.ix.invoices[i].amount for i in c.invoice_ids)
            if total % config.ROUND_AMOUNT != 0:
                parts.append((config.W_EXACT_DISTINCT, "exact to the paisa on a non-round amount"))
        parts += self._date(c)
        for hook in self.hooks:
            parts += hook(c)
        c.score = sum(p for p, _ in parts)
        c.reasons = [f"{p:+.2f} {r}" for p, r in parts]
