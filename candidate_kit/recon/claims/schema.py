"""The claim record, and the validator every extractor's output must pass."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..money import parse_date, to_minor

STATUSES = ("paid", "promised", "none")


@dataclass
class Description:
    service: str = ""
    location: str = ""
    month: str = ""          # three-letter lower case, e.g. "jul"


@dataclass
class Claim:
    source: str                                   # e.g. "msg_0012" or "msg_0012_advice.jpg"
    email_date: date | None
    sender_customers: dict[str, float] = field(default_factory=dict)
    status: str = "none"
    invoice_numbers: set[int] = field(default_factory=set)
    po_keys: set[str] = field(default_factory=set)            # alnum upper, e.g. "KAVPO26118"
    descriptions: list[Description] = field(default_factory=list)
    amounts: list[tuple[int, int]] = field(default_factory=list)   # (paise, tolerance paise)
    pay_date: date | None = None
    utrs: set[str] = field(default_factory=set)
    deductions: list[int] = field(default_factory=list)       # paise
    deduction_rates: list[float] = field(default_factory=list)  # fractions, e.g. 0.02
    part: tuple[int, int] | None = None                       # (index, total); total 0 = "final part"
    from_llm: bool = False

    @property
    def when(self) -> date | None:
        return self.pay_date or self.email_date

    def merge(self, other: "Claim") -> None:
        """Add facts found by another extractor for the same message."""
        if other.status != "none":
            self.status = other.status
        self.invoice_numbers |= other.invoice_numbers
        self.po_keys |= other.po_keys
        self.descriptions += other.descriptions
        known = {a for a, _ in self.amounts}
        self.amounts += [x for x in other.amounts if x[0] not in known]
        self.pay_date = self.pay_date or other.pay_date
        self.utrs |= other.utrs
        self.deductions += [d for d in other.deductions if d not in self.deductions]
        self.deduction_rates += [r for r in other.deduction_rates if r not in self.deduction_rates]
        self.part = self.part or other.part
        self.from_llm = self.from_llm or other.from_llm


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _num(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(v))
    return float(m.group(0).replace(",", "")) if m else None


def claim_from_llm(source: str, email_date: date | None, data: dict) -> Claim | None:
    """Validate an LLM reply. Unknown keys are ignored; every value is re-checked by type and range."""
    if not isinstance(data, dict):
        return None
    c = Claim(source=source, email_date=email_date, from_llm=True)
    status = str(data.get("status", "none")).lower()
    c.status = status if status in STATUSES else "none"
    for ref in (data.get("invoice_refs") or [])[:20]:
        m = re.search(r"(\d{3,6})\D*$", str(ref))
        if m:
            c.invoice_numbers.add(int(m.group(1)))
    for po in (data.get("po_refs") or [])[:20]:
        key = re.sub(r"[^A-Z0-9]", "", str(po).upper())
        if 4 <= len(key) <= 30:
            c.po_keys.add(key)
    for d in (data.get("descriptions") or [])[:10]:
        if isinstance(d, dict):
            month = str(d.get("month", "")).strip().lower()[:3]
            c.descriptions.append(Description(str(d.get("service", ""))[:60].lower(),
                                              str(d.get("location", ""))[:40].lower(),
                                              month if month in _MONTHS else ""))
    amount = _num(data.get("amount_paid_inr"))
    if amount and 0 < amount < 1e10:
        approx = bool(data.get("amount_is_approx"))
        paise = to_minor(f"{amount:.2f}")
        c.amounts.append((paise, max(paise // 200, 50000) if approx else 100))
    d = parse_date(str(data.get("payment_date") or ""))
    if d and email_date and abs((d - email_date).days) <= 120:
        c.pay_date = d
    utr = re.sub(r"\D", "", str(data.get("utr") or ""))
    if 6 <= len(utr) <= 22:
        c.utrs.add(utr)
    for ded in (data.get("deductions") or [])[:5]:
        if not isinstance(ded, dict):
            continue
        a = _num(ded.get("amount_inr"))
        if a and 0 < a < 1e9:
            c.deductions.append(to_minor(f"{a:.2f}"))
        r = _num(ded.get("percent"))
        if r and 0 < r <= 30:
            c.deduction_rates.append(r / 100)
    part = data.get("part")
    if isinstance(part, dict):
        i, n = _num(part.get("index")), _num(part.get("total"))
        if i and 1 <= i <= 12:
            c.part = (int(i), int(n) if n and 1 <= n <= 12 else 0)
    return c


def resolve_relative_date(word: str, email_date: date) -> date | None:
    w = word.lower()
    if w == "today":
        return email_date
    if w == "yesterday":
        return email_date - timedelta(days=1)
    days = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    if w in days:
        back = (email_date.weekday() - days.index(w)) % 7
        return email_date - timedelta(days=back)
    return None
