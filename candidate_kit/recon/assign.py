"""Choose a consistent set of groups: every bank line and invoice used at most once.

1. Anchors: groups whose evidence is overwhelming and that beat every rival are locked
   first; the scorer then learns from them (e.g. a retainer customer's payment rhythm) and
   re-scores the rest.
2. The remaining groups are taken greedily by evidence score.
3. Each chosen group's probability is then judged only against rivals that could really
   replace it: a rival whose other bank lines/invoices are used by other chosen groups is not
   a live alternative. This is how an anonymous payment becomes clear once explicitly
   referenced payments of the same amount are placed, without being punished for them.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Callable

from . import config
from .models import Candidate
from .scoring import sigmoid

ANCHOR_PROBABILITY = 0.97


def _elements(c: Candidate) -> frozenset[str]:
    return frozenset({"b:" + b for b in c.bank_ids} | {"i:" + i for i in c.invoice_ids})


def _greedy(alive: list[Candidate], taken: set[str], min_score: float) -> list[Candidate]:
    out = []
    for c in sorted(alive, key=lambda c: (-c.score, sorted(c.bank_ids), sorted(c.invoice_ids))):
        if c.score < min_score:
            break
        els = _elements(c)
        if els & taken:
            continue
        out.append(c)
        taken |= els
    return out


def _is_top(c: Candidate, by_elem: dict[str, list[Candidate]]) -> bool:
    return all(k is c or k.score < c.score for e in _elements(c) for k in by_elem[e])


def resolve(candidates: list[Candidate], rescore: Callable[[list[Candidate], list[Candidate]], None] | None = None,
            taken: set[str] | None = None) -> list[Candidate]:
    taken = set(taken or ())
    outside = set(taken)
    alive = [c for c in candidates if not (_elements(c) & taken)]
    accepted: list[Candidate] = []
    anchor_score = math.log(ANCHOR_PROBABILITY / (1 - ANCHOR_PROBABILITY))
    min_score = math.log(config.MIN_KEEP_PROBABILITY / (1 - config.MIN_KEEP_PROBABILITY))

    # 1. anchors, re-scoring after each wave
    while True:
        by_elem: dict[str, list[Candidate]] = defaultdict(list)
        for c in alive:
            for e in _elements(c):
                by_elem[e].append(c)
        wave = [c for c in alive if c.score >= anchor_score and _is_top(c, by_elem)]
        wave = _greedy(wave, taken, anchor_score)
        if not wave:
            break
        accepted += wave
        alive = [c for c in alive if not (_elements(c) & taken)]
        if rescore:
            rescore(accepted, alive)

    # 2. greedy by score; then learn from everything placed, re-score, and place the rest again
    anchored, anchor_taken = list(accepted), set(taken)
    first = _greedy(alive, set(taken), min_score)
    if rescore:
        rescore(anchored + first, alive)
        first = _greedy(alive, set(anchor_taken), min_score)
    accepted = anchored + first

    # 3. contextual probabilities, with every candidate scored on the final learned evidence
    if rescore:
        rescore(accepted, candidates)
    owner: dict[str, Candidate] = {e: c for c in accepted for e in _elements(c)}
    pool = defaultdict(list)
    for c in candidates:
        for e in _elements(c):
            pool[e].append(c)
    for c in accepted:
        mine = _elements(c)
        rivals = {id(k): k for e in mine for k in pool[e] if k is not c}
        live = []
        for k in rivals.values():
            others = _elements(k) - mine
            if any(e in outside or (e in owner and owner[e] is not c) for e in others):
                continue
            live.append(k)
        w = math.exp(min(50.0, c.score))
        share = w / (w + sum(math.exp(min(50.0, k.score)) for k in live))
        c.probability = sigmoid(c.score) * share
    return accepted
