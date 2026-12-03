"""Plain data records shared by every stage."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class Customer:
    id: str
    legal_name: str
    aliases: tuple[str, ...]
    notes: str


@dataclass(frozen=True)
class Invoice:
    id: str
    customer_id: str
    invoice_no: str
    number: int | None          # trailing number of invoice_no, e.g. 412 for "KS/26-27/0412"
    po: str
    description: str
    amount: int                 # minor units of `currency`
    currency: str
    invoice_date: date
    due_date: date


@dataclass(frozen=True)
class BankLine:
    id: str
    date: date
    description: str
    amount: int                 # paise; credits positive, debits negative


@dataclass
class Dataset:
    customers: dict[str, Customer]
    invoices: dict[str, Invoice]
    bank: dict[str, BankLine]
    fx: dict[tuple[str, date], float]
    remittance_dir: str
    warnings: list[str] = field(default_factory=list)


@dataclass
class ParsedLine:
    """What the bank parser could read out of one bank line."""
    line: BankLine
    kind: str                                   # credit | debit | non_customer
    gateway: str | None = None
    tokens_digit: tuple[str, ...] = ()
    tokens_alnum: tuple[str, ...] = ()
    invoice_numbers: tuple[int, ...] = ()
    name_text: str = ""                         # letters left after removing banking words
    customers: dict[str, float] = field(default_factory=dict)   # customer_id -> strength 0..1


@dataclass
class Candidate:
    """A possible group: these bank lines settle these invoices."""
    bank_ids: tuple[str, ...]
    invoice_ids: tuple[str, ...]
    customer_id: str
    model: str
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    probability: float = 0.0

    @property
    def key(self):
        return (frozenset(self.bank_ids), frozenset(self.invoice_ids))
