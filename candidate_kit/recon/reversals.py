"""Pair debit lines with the credits they reverse (bounced payments settle nothing)."""

from __future__ import annotations

from . import config
from .models import ParsedLine


def _ref_overlap(a: ParsedLine, b: ParsedLine) -> bool:
    """True if any reference number of one line ends with a 6+ digit tail of the other."""
    tails_a = {t[-6:] for t in a.tokens_digit if len(t) >= 6}
    return any(t[-6:] in tails_a for t in b.tokens_digit if len(t) >= 6)


def pair_reversals(lines: list[ParsedLine]) -> dict[str, str]:
    """Return {credit_id: debit_id} for credits that were reversed."""
    credits = [p for p in lines if p.line.amount > 0]
    debits = sorted((p for p in lines if p.line.amount < 0), key=lambda p: p.line.date)
    used: set[str] = set()
    pairs: dict[str, str] = {}
    for d in debits:
        options = []
        for c in credits:
            if c.line.id in used or c.line.amount != -d.line.amount:
                continue
            gap = (d.line.date - c.line.date).days
            if 0 <= gap <= config.REVERSAL_MAX_DAYS:
                options.append((not _ref_overlap(c, d), gap, c.line.id))
        if options:
            options.sort()
            cid = options[0][2]
            used.add(cid)
            pairs[cid] = d.line.id
    return pairs
