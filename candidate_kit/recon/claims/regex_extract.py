"""Free, instant claim extraction with regular expressions.

It handles the common shapes; anything it cannot read confidently is flagged for the LLM.
"""

from __future__ import annotations

import re
from datetime import date

from ..customers import NameResolver
from ..money import parse_amounts, to_minor
from ..text import squash
from .emails import Email
from .schema import Claim, resolve_relative_date

_REF_PATTERNS = (
    re.compile(r"\b[A-Z]{1,6}/\d{2}-\d{2}/(\d{3,6})\b", re.I),           # KS/26-27/0412
    re.compile(r"\b(?!PO-)[A-Z]{1,6}-(\d{3,6})\b"),                      # KS-0412 (not PO-7094)
    re.compile(r"\b(?:inv(?:oice)?|bill)\s*(?:no\.?|number|num)?\s*[:#]?\s*(\d{3,6})\b", re.I),
    re.compile(r"#\s*(\d{3,6})\b"),
)
_PO_TOKEN = re.compile(r"[A-Z0-9][A-Z0-9/\-]{3,}[A-Z0-9]")
_UTR = re.compile(r"\b(\d{12,22})\b")
_PART = re.compile(r"part\s*(\d{1,2})\s*(?:of|/)\s*(\d{1,2})", re.I)
_FINAL = re.compile(r"\b(final|last|balance)\s+(part|instal?ment|payment)\b|\bfully settled\b", re.I)
_PROMISE = re.compile(r"will be (released|paid|transferred|processed|made)|in the coming days|"
                      r"has been approved|is approved|shall (pay|release)|will (pay|transfer|release)", re.I)
_PAID = re.compile(r"\b(paid|transferred|credited|processed|remitted|made the payment|payment (?:has been|was) made|"
                   r"payment done|transfer done|kar diya|completed the payment)\b", re.I)
_DEDUCTION = re.compile(r"(discount|deduct\w*|tds|withh[eo]ld\w*|short[- ]?paid|credit note|less(?:ed)?|adjust\w*)"
                        r"[^.\n]{0,80}?(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d{1,2})?)", re.I)
_DEDUCTION_RATE = re.compile(r"(\d{1,2}(?:\.\d+)?)\s*%\s*(?:early[- ]payment\s+)?(discount|tds|deduction|rebate)", re.I)
_DATE_DMY = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b")
_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_DMON = re.compile(r"\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b(?:\s+(\d{4}))?", re.I)
_REL = re.compile(r"\b(today|yesterday|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def sender_customers(email: Email, resolver: NameResolver) -> dict[str, float]:
    """Who sent it: a signature line naming one customer beats the e-mail domain."""
    lines = [l.strip() for l in email.body.splitlines() if l.strip()]
    for line in reversed(lines[-8:]):
        if len(line) > 120:
            continue
        found = resolver.resolve(line)
        if len(found) == 1:
            return found
    m = re.search(r"@([A-Za-z0-9\-]+)\.", email.sender or "")
    return resolver.resolve(m.group(1)) if m else {}


def _dates(text: str, email_date: date | None) -> list[date]:
    out = []
    for d, m, y in _DATE_DMY.findall(text):
        try:
            out.append(date(int(y), int(m), int(d)))
        except ValueError:
            pass
    for y, m, d in _DATE_ISO.findall(text):
        try:
            out.append(date(int(y), int(m), int(d)))
        except ValueError:
            pass
    if email_date:
        for d, mon, y in _DATE_DMON.findall(text):
            try:
                out.append(date(int(y) if y else email_date.year, _MONTHS.index(mon.lower()[:3]) + 1, int(d)))
            except ValueError:
                pass
        for w in _REL.findall(text):
            r = resolve_relative_date(w, email_date)
            if r:
                out.append(r)
    if email_date:
        out = [d for d in out if abs((d - email_date).days) <= 60]
    return out


def extract(email: Email, text: str | None = None, source: str | None = None) -> Claim:
    body = email.body if text is None else text
    c = Claim(source=source or email.id, email_date=email.date)
    for pat in _REF_PATTERNS:
        c.invoice_numbers |= {int(n) for n in pat.findall(body)}
    c.po_keys = {re.sub(r"[^A-Z0-9]", "", t) for t in _PO_TOKEN.findall(body.upper())}
    c.po_keys = {k for k in c.po_keys if 5 <= len(k) <= 30}
    c.amounts = parse_amounts(body)
    c.utrs = set(_UTR.findall(body))
    if m := _PART.search(body):
        c.part = (int(m.group(1)), int(m.group(2)))
    elif _FINAL.search(body):
        c.part = (2, 0)
    for _, amt in _DEDUCTION.findall(body):
        v = to_minor(amt)
        if v:
            c.deductions.append(v)
    c.deduction_rates = [float(r) / 100 for r, _ in _DEDUCTION_RATE.findall(body) if 0 < float(r) <= 30]
    dates = _dates(body, email.date)
    c.pay_date = dates[0] if dates else None
    if _PROMISE.search(body) and not re.search(r"has been (made|paid|transferred)|was paid|already", body, re.I):
        c.status = "promised"
    elif _PAID.search(body) or c.amounts or c.utrs:
        c.status = "paid"
    return c


def needs_llm(email: Email, c: Claim) -> bool:
    """Send to the LLM only what the regex pass cannot settle on its own."""
    if email.attachment:
        return True
    if c.status == "none" and not c.amounts:
        return False                                  # chit-chat, requests, address changes
    exact_amount = any(tol == 0 for _, tol in c.amounts)
    has_ref = bool(c.invoice_numbers or c.utrs)
    tricky = re.search(r"discount|deduct|tds|withh|credit note|adjust|short|part|balance|instal|behalf|"
                       r"on account|advance|excess|over ?paid|refund|revised|ignore|correction", email.body, re.I)
    return not (exact_amount and has_ref) or bool(tricky)
