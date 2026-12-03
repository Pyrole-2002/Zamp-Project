"""Every tunable number of the engine, in one place, each with its reason.

Amounts are in minor units (paise for INR, cents for USD/EUR) unless a name says otherwise.
"""

import os

# --- Settlement tolerances (README "How payments behave") -------------------------------
BANK_FEE_MAX = 50_00                 # a bank transfer may arrive up to INR 50 short
GATEWAY_MAX_FRACTION = 0.025         # payment gateways keep up to 2.5%
FX_SPREAD_MAX_FRACTION = 0.005       # the bank keeps up to 0.5% on foreign currency
FX_DAY_OFFSETS = (0, -1, 1)          # converted at the rate for the payment date +-1 day
FX_NEAREST_RATE_DAYS = 3             # if a rate date is missing, use the nearest within this many days

# Words in a bank description that mark a payment gateway settlement.
GATEWAY_MARKERS = ("PAYU", "RAZORPAY", "RZP", "CCAVENUE", "CCAV", "CASHFREE", "PAYTM",
                   "BILLDESK", "JUSPAY", "INSTAMOJO", "PHONEPE", "STRIPE")

GST_RATE = 0.18                      # TDS is usually withheld on the pre-GST base of an invoice

# --- Payment timing --------------------------------------------------------------------
USUAL_LAG = (-3, 15)                 # customers usually pay 3 days before to 15 days after due
SEARCH_BEFORE_INVOICE_DAYS = 30      # never consider an invoice issued more than this after payment
SEARCH_AFTER_DUE_DAYS = 180          # never consider an invoice due more than this before payment
SPLIT_MAX_DAYS = 35                  # split payments arrive within 30 days (small margin)
REVERSAL_MAX_DAYS = 30               # a bounce shows up within this many days of the credit

# --- Search limits (protect the 5-minute budget against combinatorial blow-up) ----------
BATCH_MIN, BATCH_MAX = 2, 4          # batches usually pay 2-4 invoices
BATCH_POOL_MAX = 14                  # invoices per customer considered for one batch line
BATCH_DUE_BEFORE_DAYS = 75           # batch invoices are due at most this long before payment
BATCH_DUE_AFTER_DAYS = 30            # ... and at most this long after it
MAX_CANDIDATES_PER_LINE = 60         # keep the best N candidates per bank line

# --- Name matching ----------------------------------------------------------------------
NAME_MIN_PREFIX = 6                  # a truncated name must keep at least 6 letters
NAME_UNIQUE_MARGIN = 3               # best name must beat the runner-up by 3 letters to be unique

# --- Evidence weights (log-odds points). Positive = more likely the group is right. ------
PRIOR_SINGLE = -1.0                  # a random amount-compatible pair is usually wrong
PRIOR_BATCH = -1.5                   # combinations fit by chance more often
PRIOR_BATCH_EXTRA_INVOICE = -0.5     # each extra invoice in a batch adds chance fits
PRIOR_SPLIT = -2.0                   # two lines summing to an invoice is weaker still

W_REF_ALL = 4.0                      # bank text cites every invoice in the group
W_REF_SOME = 2.5                     # bank text cites some invoices in the group
W_REF_OTHER_SAME_CUSTOMER = -1.0     # cites a different invoice of the same customer
W_REF_OTHER_CUSTOMER = -3.0          # cites an invoice of a different customer
W_PO = 3.5                           # bank text carries the invoice's PO number
W_NAME = 2.5                         # bank name resolves to the invoice's customer (x strength)
W_NAME_CONFLICT = -5.0               # bank name resolves to a different customer
W_UNKNOWN_PARTY = -5.0               # bank text names someone who is not a customer (dev has exact-amount decoys)
W_EXACT_DISTINCT = 1.5               # an exact match on a non-round amount rarely happens by chance
ROUND_AMOUNT = 10_00                 # amounts that are a multiple of INR 10 count as "round"
LAG_PROFILE_MAX_SPREAD = 3           # a customer "pays like clockwork" if its lags vary by <= 3 days
LAG_PROFILE_MIN_POINTS = 3           # ... over at least 3 confident payments (2 can agree by chance)
LAG_PROFILE_MIN_CONFIDENCE = 0.85    # payments used to learn a rhythm must themselves be fairly sure
W_NON_CUSTOMER = -5.0                # insurance, refunds, interest, personal transfers ...

W_AMOUNT = {                         # evidence from how the amount closes
    "exact": 2.0,
    "bank_fee": 1.2,
    "fx": 1.0,
    "gateway": 1.0,
    "explained": 1.5,
}

W_DATE_USUAL = 1.0                   # paid within the usual window
W_DATE_NEAR = 0.2                    # a few days outside it
W_DATE_EARLY_PER_DAY = -0.15         # paying well before due is unusual
W_DATE_LATE_PER_DAY = -0.05          # late payments happen but get rarer
W_DATE_FLOOR = -4.0                  # date alone never outweighs hard evidence

# --- Assignment -------------------------------------------------------------------------
MIN_KEEP_PROBABILITY = 0.10          # below this a group is dropped before policy

# --- Runtime ----------------------------------------------------------------------------
TOTAL_DEADLINE_S = 240               # hard limit is 300 s; keep a safety margin
LLM_DEADLINE_S = 170                 # stop waiting for LLM replies after this; matching needs the rest
LLM_SOFT_CAP_USD = 0.35              # our own cap, below llm.py's hard $0.50 (in-flight calls can overshoot)
LLM_WORKERS = 32                     # concurrent LLM calls: ~400 calls on hidden must finish well inside the deadline
LLM_EMAILS_PER_CALL = 8              # text emails batched into one call to amortise the instructions
# Models can be overridden for benchmarking (dev only) without editing code.
LLM_TEXT_MODEL = os.environ.get("RECON_TEXT_MODEL", "openai/gpt-6-luna")
LLM_VISION_MODEL = os.environ.get("RECON_VISION_MODEL", "openai/gpt-6-luna")

# --- Scoring defaults if a price key is missing (README table) --------------------------
DEFAULT_PRICES = {"correct_match": 500, "wrong_match": -2000, "review": -100,
                  "review_was_right_bonus": 300, "llm_inr_multiplier": 100}
