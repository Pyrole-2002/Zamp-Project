"""Wire the stages together. Optional stages fail safe: an error there degrades, never crashes."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field

from . import config
from .assign import resolve
from .bank_parser import BankParser
from .candidates import Generator, InvoiceIndex
from .claims.linking import ClaimBook
from .claims.pipeline import build_claims
from .customers import NameResolver, build_profiles
from .loaders import load_dataset
from .models import Candidate, ParsedLine
from .policy import Policy
from .reversals import pair_reversals
from .scoring import Scorer
from .settlement import FxTable

log = logging.getLogger("recon")


@dataclass
class Result:
    matches: list[dict] = field(default_factory=list)
    needs_review: list[dict] = field(default_factory=list)
    decisions: list[dict] = field(default_factory=list)      # audit trail

    def as_output(self) -> dict:
        return {"matches": self.matches, "needs_review": self.needs_review}


class Engine:
    def __init__(self, data_dir: str, prices: dict | None, llm=None, started: float | None = None):
        self.data_dir = data_dir
        self.policy = Policy(prices)
        self.llm = llm
        self.started = started or time.monotonic()

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def _llm_reader(self, ds):
        """The LLM email/scan reader, or None when there is no usable client."""
        if self.llm is None or not getattr(self.llm, "api_key", None):
            return None
        from .claims.llm_extract import LLMReader
        from .llm_runner import LLMRunner
        budget = config.LLM_SOFT_CAP_USD
        runner = LLMRunner(self.llm, deadline=self.started + config.LLM_DEADLINE_S, soft_cap_usd=budget)
        return LLMReader(runner, ds.remittance_dir)

    def run(self) -> Result:
        ds = load_dataset(self.data_dir)
        for w in ds.warnings:
            log.warning(w)
        profiles = build_profiles(ds.customers)
        resolver = NameResolver(profiles)
        parser = BankParser(resolver, ds.invoices)
        parsed: dict[str, ParsedLine] = {bid: parser.parse(b) for bid, b in ds.bank.items()}

        bounced = pair_reversals(list(parsed.values()))
        excluded = set(bounced) | set(bounced.values())
        credits = [p for p in parsed.values() if p.line.amount > 0 and p.line.id not in excluded]

        index = InvoiceIndex(ds.invoices, FxTable(ds.fx))
        hooks, deductions = [], {}
        try:
            claims, texts = build_claims(ds.remittance_dir, resolver, self._llm_reader(ds))
            book = ClaimBook(claims, index, parsed, texts)
            deductions = book.deductions()
            hooks.append(book.evidence)
        except Exception:
            log.exception("claim stage failed; matching without email evidence")
        gen = Generator(index, deductions)
        scorer = Scorer(index, parsed, hooks)
        open_ids = set(ds.invoices)

        cands: list[Candidate] = []
        for pl in credits:
            line_cands = gen.singles(pl, open_ids) + gen.batches(pl, open_ids, anonymous=not pl.name_text)
            for c in line_cands:
                scorer.score(c)
            line_cands.sort(key=lambda c: -c.score)
            cands += line_cands[:config.MAX_CANDIDATES_PER_LINE]

        def rescore(accepted, alive):
            scorer.learn_lags(accepted)
            for c in alive:
                scorer.score(c)

        accepted = resolve(cands, rescore)

        # Splits: only among lines and invoices nothing else explained.
        used = {"b:" + b for c in accepted for b in c.bank_ids} | {"i:" + i for c in accepted for i in c.invoice_ids}
        if self.elapsed() < config.TOTAL_DEADLINE_S:
            left_lines = [p for p in credits if "b:" + p.line.id not in used]
            left_inv = {i for i in open_ids if "i:" + i not in used}
            split_cands = gen.splits(left_lines, left_inv)
            for c in split_cands:
                scorer.score(c)
            accepted += resolve(split_cands, rescore, taken=used)

        return self._decide(accepted)

    def _decide(self, accepted: list[Candidate]) -> Result:
        res = Result()
        for c in sorted(accepted, key=lambda c: sorted(c.bank_ids)):
            action = self.policy.decide(c.probability)
            group = {"bank_ids": sorted(c.bank_ids), "invoice_ids": sorted(c.invoice_ids)}
            if action == "match":
                res.matches.append(group)
            elif action == "review":
                res.needs_review.append(group)
            res.decisions.append({**group, "action": action, "p": round(c.probability, 4),
                                  "score": round(c.score, 2), "model": c.model, "reasons": c.reasons})
        audit = os.environ.get("RECON_AUDIT")
        if audit:
            with open(audit, "w", encoding="utf-8") as f:
                json.dump(res.decisions, f, indent=1)
        return res


def validate_output(out: dict, bank_ids: set[str] | None = None, invoice_ids: set[str] | None = None) -> dict:
    """Drop any group that would be invalid (unknown id, empty side, or reused id)."""
    seen_b, seen_i, clean = set(), set(), {"matches": [], "needs_review": []}
    for kind in ("matches", "needs_review"):
        for g in out.get(kind, []):
            b = [str(x) for x in g.get("bank_ids", [])]
            i = [str(x) for x in g.get("invoice_ids", [])]
            if not b or not i or seen_b & set(b) or seen_i & set(i):
                continue
            if bank_ids is not None and not set(b) <= bank_ids:
                continue
            if invoice_ids is not None and not set(i) <= invoice_ids:
                continue
            seen_b |= set(b)
            seen_i |= set(i)
            clean[kind].append({"bank_ids": b, "invoice_ids": i})
    return clean
