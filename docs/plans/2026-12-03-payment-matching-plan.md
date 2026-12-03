# Payment matching implementation plan

> Executed natively in one session (user approved the design and asked to proceed; 3-hour limit).

**Goal:** `candidate_kit/solve.py` returns price-aware matches/reviews for dev and hidden data.
**Architecture:** deterministic evidence engine in `candidate_kit/recon/`, LLM only as an email/scan reader.
**Tech stack:** Python 3.11 standard library only (`py -3.11`), `unittest`.
**Spec:** `docs/design/2026-12-03-payment-matching-design.md`

## Global constraints
- Standard library only; `requirements.txt` empty.
- No dev ids, names or amounts as literals in `recon/`.
- Money in integer minor units (paise/cents).
- `solve()` must always return a valid dict, within 240 s, with LLM spend under our soft cap.

## Review focus
1. Named non-customer sender with an exact invoice amount → must not be a confident match.
2. Similar customer names with a truncated bank fragment → ambiguous, not a guess.
3. Repeated invoice amounts (retainers) → nearest due date wins, after elimination.
4. Debit reversing a credit → neither settles anything.
5. Malformed rows / missing files → skipped, run continues.

## Phases and tasks
**Phase 1: foundations.** `config.py`, `models.py`, `money.py`, `text.py`, `loaders.py`.
Tests: amount parsing (Indian grouping, lakh), CSV loading of dev, malformed-row skip.

**Phase 2: deterministic core.** `customers.py` (name resolver), `bank_parser.py`, `reversals.py`,
`settlement.py`, `candidates.py` (single + batch + split), `scoring.py`, `assign.py`, `policy.py`,
`engine.py`, `solve.py`.
Tests: resolver ambiguity, ref/PO extraction, reversal pairing, settlement models, policy thresholds for three
price sheets, output validity. Verify: `py -3.11 run.py --misses` with zero LLM spend.

**Phase 3: email claims.** `claims/` regex extractor, safe attachments, claim linking, explained deductions.
**Phase 4: LLM layer.** governed runner, prompts, vision, model benchmark.
**Phase 5: hardening.** synthetic scale test, price-sheet sweep, failure injection, packaging.
