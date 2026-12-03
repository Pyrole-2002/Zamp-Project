"""Entry point: match Kestrel's bank lines to invoices.

The engine lives in the `recon` package; this file only builds it, runs it and guarantees a
valid answer. If anything unexpected fails, it returns an empty (but valid) result rather
than crashing, because a crash scores the same as an empty answer and loses the audit trail.
"""

import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from recon.engine import Engine, validate_output  # noqa: E402

log = logging.getLogger("recon")


def solve(data_dir, prices, llm):
    started = time.monotonic()
    try:
        result = Engine(data_dir, prices, llm, started=started).run()
        return validate_output(result.as_output())
    except Exception:  # last-resort guard; details go to the log, never to stdout
        log.exception("engine failed; returning an empty result")
        return {"matches": [], "needs_review": []}
