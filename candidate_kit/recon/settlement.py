"""Settlement models: can the gap between what was invoiced and what arrived be explained?

Each model is one small class. A new payment behaviour (TDS withheld, a credit note, ...) is a
new class added to MODELS, with its own test; the matcher does not change.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from . import config
from .models import Invoice


@dataclass(frozen=True)
class SettleContext:
    gateway: bool = False                       # bank line went through a payment gateway
    foreign: bool = False                       # group contains a USD/EUR invoice
    explained_deductions: tuple[int, ...] = ()  # paise deductions stated by the customer


class Exact:
    name = "exact"

    def fits(self, expected: int, paid: int, ctx: SettleContext) -> bool:
        return not ctx.foreign and expected == paid


class BankFee:
    name = "bank_fee"

    def fits(self, expected, paid, ctx):
        return not ctx.foreign and 0 < expected - paid <= config.BANK_FEE_MAX


class Gateway:
    name = "gateway"

    def fits(self, expected, paid, ctx):
        return ctx.gateway and 0 <= expected - paid <= expected * config.GATEWAY_MAX_FRACTION


class FxSpread:
    name = "fx"

    def fits(self, expected, paid, ctx):
        gap = expected - paid
        return ctx.foreign and -100 <= gap <= expected * config.FX_SPREAD_MAX_FRACTION + config.BANK_FEE_MAX


class ExplainedDeduction:
    """The customer told us they deducted something (discount, TDS, credit note)."""
    name = "explained"

    def fits(self, expected, paid, ctx):
        return any(-100 <= expected - d - paid <= config.BANK_FEE_MAX for d in ctx.explained_deductions)


MODELS = (Exact(), BankFee(), FxSpread(), Gateway(), ExplainedDeduction())


class FxTable:
    def __init__(self, rates: dict[tuple[str, date], float]):
        self.rates = rates

    def rate(self, currency: str, day: date) -> float | None:
        if (currency, day) in self.rates:
            return self.rates[(currency, day)]
        for k in range(1, config.FX_NEAREST_RATE_DAYS + 1):
            for d in (day - timedelta(days=k), day + timedelta(days=k)):
                if (currency, d) in self.rates:
                    return self.rates[(currency, d)]
        return None

    def expected_inr(self, invoices: list[Invoice], pay_date: date) -> list[int]:
        """Expected INR paise for the group, one value per allowed FX date offset."""
        inr = sum(i.amount for i in invoices if i.currency == "INR")
        foreign = [i for i in invoices if i.currency != "INR"]
        if not foreign:
            return [inr]
        out = []
        for off in config.FX_DAY_OFFSETS:
            total = inr
            for i in foreign:
                r = self.rate(i.currency, pay_date + timedelta(days=off))
                if r is None:
                    break
                total += round(i.amount * r)
            else:
                out.append(total)
        return out


def best_fit(expected_options: list[int], paid: int, ctx: SettleContext) -> str | None:
    """Name of the strongest model that explains the payment, or None."""
    fitting = [m.name for e in expected_options for m in MODELS if m.fits(e, paid, ctx)]
    return max(fitting, key=lambda n: config.W_AMOUNT[n]) if fitting else None
