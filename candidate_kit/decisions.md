# Decisions

## 1. Plain code decides matches; the LLM only reads emails and scans
Why: Hidden data has ~2,400 lines, so an LLM call per line (5-8s each, plus retries) won't fit the 5-minute cap. Code nails exact paise math, ±1-day FX, and subset sums, and limits prompt injection since an email only adds evidence points and can't force a match. Code alone hit 98.3% on dev; running the LLM on 39 unsettled emails and 11 scans reached 98.8% for $0.003 (~$0.11 projected).
Rejected: LLM-as-matcher (slow, pricey, non-deterministic, injectable) and an ML classifier (105 dev groups is too small). Picked gpt-6-luna over Haiku and GLM: same ~98.8% accuracy, lower cost.

## 2. Decide match, review, or skip by expected value on the live price sheet
Why: Wrong matches cost 2-10 good ones while skipping costs 0, and break-even thresholds shift a lot across sheets. Computing EV(match), EV(review), and EV(skip) from runtime prices handles this directly: on the harsh sheet (-5,000 / -300), reviewing never pays and matches need p > 0.909; the lenient sheet matches above 0.792 and reviews down to 0.167. Dev hit 0 wrong across all three sheets (98.8% default, 96.0% harsh, 99.5% lenient).
Rejected: Fixed cutoffs (break on other sheets), always matching the top guess like the starter, or never reviewing (gives up +200 to +250 per good review).

## 3. Resolve conflicts by evidence and elimination, not first-come-first-served
Why: 18% GST causes frequent amount collisions (₹88,500 appears 12 times), 23 of 105 dev matches have no payer name, and decoys like "TRF FROM SNEHA RAO" match unpaid invoices exactly. I score candidates in log-odds points, lock clear anchors, place the rest by score, and compute probability only against rivals still free. Dropping taken rivals jumped dev from 86.9% to 91.4% (0 wrong). Rhythm learning requires 3+ payments within 3 days after two chance matches misfired.
Rejected: Greedy first-fit (breaks retainers), Hungarian/ILP (awkward for batches/splits, hard to explain), and learning lags for every customer (too noisy).

## 4. Treat emails as evidence, never ground truth
Why: Emails are often wrong or stale. Jupiter Foods cites invoice number minus one in every mail (often another customer's), promises ("will be released") never arrive, and bounced payments still have "paid" emails. Pairing bounces first, scoping refs to the sender's invoices (via signature, not shared domains like kaveri.example), and requiring the math to close prevents false matches. Regex covers most emails for free (91.4% to 95.4% on dev); the LLM reads scans and tricky text for discounts and splits.
Rejected: Trusting email refs, ignoring emails (loses discounts, splits, anonymous FX), or sending all ~1,500 hidden emails to the LLM.

## 5. Build a plug-in, data-driven engine using only the standard library
Why: Hidden data brings unseen customers and behaviors, so dev-specific rules won't carry over. Settlement models (exact, bank fee, FX, gateway, explained deductions) are small classes with a fits() check, bank patterns are data tables, invoice prefixes are inferred from data, and tunables live in recon/config.py. Every decision outputs written reasons for reviewers. Staying stdlib-only avoids install or OCR binary issues on the grader since vision handles scans.
Rejected: One big solve() of if/else branches, patches for dev quirks like Jupiter's numbering, and third-party fuzzy-matching or OCR libraries.