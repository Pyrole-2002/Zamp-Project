"""Read structure out of free-text bank descriptions.

Each piece of knowledge is a small, separate rule so a finance team can add a new bank
format or a new non-customer pattern without touching the matcher.
"""

from __future__ import annotations

import re

from . import config
from .customers import NameResolver
from .models import BankLine, Invoice, ParsedLine
from .text import words

# Banking words that never belong to a payer's name.
BANKING_WORDS = {
    "NEFT", "RTGS", "IMPS", "UPI", "CR", "DR", "BY", "CLG", "INWARD", "OUTWARD", "TRF", "FROM", "TO",
    "PMT", "PAYMENT", "REF", "INV", "INVOICE", "BILL", "NO", "RTN", "RETURN", "RETURNED", "AC", "A",
    "C", "ACCT", "CLOSED", "INVALID", "SETL", "SETTLEMENT", "TXN", "TRANSFER", "CHQ", "CHEQUE", "DEP",
    "MOB", "NET", "BANKING", "IB", "FT", "REV", "REVERSAL", "BOUNCE", "BOUNCED", "UTR", "SWIFT", "TT",
    "FX", "REMIT", "REMITTANCE", "INWARDREMIT", "ECS", "NACH", "ACH",
}

# Credits that are not customer payments. Evidence, not a hard filter.
NON_CUSTOMER_PATTERNS = tuple(re.compile(p) for p in (
    r"\bINSURANCE\b", r"\bREFUND\b", r"\bINT(?:EREST)?\s+CR(?:EDIT)?\b", r"\bPERSONAL\b", r"\bSALARY\b",
    r"\bDEPOSIT\s+RETURN\b", r"\bCASHBACK\b", r"\bDIVIDEND\b", r"\bLOAN\b", r"\bCAPITAL\b",
))

_KEYWORD_REFS = re.compile(r"\b(?:INV|INVOICE|BILL|REF)\b[\s.:#\-]*((?:NO\b[\s.:#\-]*)?(?:\d{3,6}[\s,&/]*)+)")


class BankParser:
    def __init__(self, resolver: NameResolver, invoices: dict[str, Invoice]):
        self.resolver = resolver
        prefixes = {m.group(0).upper() for inv in invoices.values()
                    if (m := re.match(r"[A-Za-z]{1,6}", inv.invoice_no or ""))}
        alt = "|".join(sorted(map(re.escape, prefixes))) or "KS"
        # "KS/26-27/0412", "KS-0412", "KS 0412"
        self._full_ref = re.compile(rf"\b(?:{alt})[/\-\s]*(?:\d{{2}}-\d{{2}}[/\-])?(\d{{3,6}})\b")
        self._prefix_words = prefixes

    def parse(self, line: BankLine) -> ParsedLine:
        desc = (line.description or "").upper()
        pl = ParsedLine(line=line, kind="credit" if line.amount > 0 else "debit")
        pl.tokens_digit = tuple(re.findall(r"\d{4,}", desc))
        pl.tokens_alnum = tuple(t for t in re.findall(r"[A-Z0-9]+", desc) if len(t) >= 6)
        pl.gateway = next((g for g in config.GATEWAY_MARKERS if re.search(rf"\b{g}\b|{g}\*", desc)), None)

        numbers = [int(n) for n in self._full_ref.findall(desc)]
        for m in _KEYWORD_REFS.finditer(desc):
            numbers += [int(n) for n in re.findall(r"\d{3,6}", m.group(1))]
        pl.invoice_numbers = tuple(dict.fromkeys(numbers))

        skip = BANKING_WORDS | self._prefix_words | set(config.GATEWAY_MARKERS)
        name_words = [w for w in words(desc) if not any(ch.isdigit() for ch in w) and w not in skip]
        pl.name_text = " ".join(name_words)
        pl.customers = self.resolver.resolve(pl.name_text) if pl.name_text else {}

        if line.amount > 0 and any(p.search(desc) for p in NON_CUSTOMER_PATTERNS) and not pl.customers:
            pl.kind = "non_customer"
        return pl

    @staticmethod
    def has_unknown_party(pl: ParsedLine) -> bool:
        """The text names someone, but no customer."""
        return bool(pl.name_text) and not pl.customers
