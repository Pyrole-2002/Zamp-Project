"""Parsing amounts and dates written by banks, ERPs and people."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

_NUM = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?|[-+]?\.\d+")


def to_minor(text: str) -> int | None:
    """'1,23,900.50' -> 12390050. Accepts Indian or Western grouping. None if not a number."""
    if text is None:
        return None
    s = str(text).strip().replace(",", "").replace(" ", "")
    if not s:
        return None
    try:
        return int((Decimal(s) * 100).quantize(Decimal("1")))
    except (InvalidOperation, ValueError):
        return None


_LAKH = re.compile(r"(?:rs\.?|inr|₹)?\s*([\d.,]+)\s*(lakh|lac|lakhs|crore|cr)\b", re.I)
_CURRENCY_AMT = re.compile(r"(?:rs\.?|inr|₹)\s*([\d][\d,]*(?:\.\d{1,2})?)", re.I)


def parse_amounts(text: str) -> list[tuple[int, int]]:
    """Find INR amounts in free text. Returns [(amount_paise, tolerance_paise)].

    '₹0.52 lakh' is approximate: tolerance is half of the last written digit.
    """
    out: list[tuple[int, int]] = []
    for m in _LAKH.finditer(text):
        num, unit = m.group(1).replace(",", ""), m.group(2).lower()
        try:
            value = Decimal(num)
        except InvalidOperation:
            continue
        scale = Decimal(10_000_000) if unit in ("crore", "cr") else Decimal(100_000)
        decimals = len(num.split(".")[1]) if "." in num else 0
        tol = scale / (Decimal(10) ** decimals) / 2
        out.append((int(value * scale * 100), int(tol * 100)))
    for m in _CURRENCY_AMT.finditer(text):
        tail = text[m.end():m.end() + 8].lower()
        if re.match(r"\s*(lakh|lac|crore|cr)\b", tail):
            continue
        v = to_minor(m.group(1))
        if v:
            out.append((v, 0))
    return out


_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y")


def parse_date(text: str) -> date | None:
    s = (text or "").strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None
