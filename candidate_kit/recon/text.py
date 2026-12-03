"""Text normalisation helpers."""

from __future__ import annotations

import re

LEGAL_SUFFIXES = {"PVT", "PRIVATE", "LTD", "LIMITED", "LLP", "LLC", "SAS", "CORP", "CORPORATION",
                  "INC", "CO", "COMPANY", "GMBH", "PLC", "AG", "SA", "BV", "THE"}


def words(text: str) -> list[str]:
    """Upper-case alphanumeric words."""
    return re.findall(r"[A-Z0-9]+", (text or "").upper())


def squash(text: str) -> str:
    """Letters and digits only, upper case: 'Kaveri Pharma LLP' -> 'KAVERIPHARMALLP'."""
    return "".join(words(text))


def core_name(name: str) -> str:
    """Legal name without legal-form words: 'Kaveri Pharma LLP' -> 'KAVERIPHARMA'."""
    ws = [w for w in words(name) if w not in LEGAL_SUFFIXES]
    return "".join(ws) or squash(name)


def common_prefix_len(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def trailing_number(text: str) -> int | None:
    m = re.search(r"(\d+)\D*$", text or "")
    return int(m.group(1)) if m else None
