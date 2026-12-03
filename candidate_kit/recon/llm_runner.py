"""Run LLM calls concurrently under a deadline and a spend cap.

`llm.complete` may block for minutes (it retries with 60 s timeouts), so calls run in daemon
threads and the caller stops waiting at the deadline; late replies are simply ignored.
Spend is checked against our own soft cap *including* calls still in flight, because
llm.py only checks its hard cap before each call starts.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, field

from . import config

log = logging.getLogger("recon")


@dataclass
class Job:
    id: str
    prompt: str
    system: str
    model: str
    max_tokens: int = 600
    images: list[str] = field(default_factory=list)
    est_cost_usd: float = 0.0005


class LLMRunner:
    def __init__(self, llm, deadline: float, soft_cap_usd: float, workers: int = config.LLM_WORKERS):
        self.llm = llm
        self.deadline = deadline
        self.soft_cap = soft_cap_usd
        self.workers = workers
        self._inflight = 0.0
        self._lock = threading.Lock()

    def _may_start(self, job: Job) -> bool:
        if time.monotonic() > self.deadline - 5:
            return False
        with self._lock:
            if self.llm.spent_usd + self._inflight + job.est_cost_usd > self.soft_cap:
                return False
            self._inflight += job.est_cost_usd
            return True

    def run(self, jobs: list[Job]) -> dict[str, str]:
        """Return {job id: reply text} for the jobs that finished in time. Jobs are run in list order."""
        results: dict[str, str] = {}
        if not jobs:
            return results
        q: queue.Queue[Job] = queue.Queue()
        for j in jobs:
            q.put(j)
        done = threading.Event()
        remaining = [len(jobs)]

        def worker():
            while True:
                try:
                    job = q.get_nowait()
                except queue.Empty:
                    return
                try:
                    if self._may_start(job):
                        try:
                            text = self.llm.complete(job.prompt, model=job.model, max_tokens=job.max_tokens,
                                                     system=job.system, json_mode=True, temperature=0.0,
                                                     images=job.images or None)
                            with self._lock:
                                results[job.id] = text
                        except Exception as e:   # network, budget, provider errors: skip this job
                            log.warning("LLM job %s failed: %s", job.id, type(e).__name__)
                        finally:
                            with self._lock:
                                self._inflight -= job.est_cost_usd
                finally:
                    with self._lock:
                        remaining[0] -= 1
                        if remaining[0] == 0:
                            done.set()

        for _ in range(min(self.workers, len(jobs))):
            threading.Thread(target=worker, daemon=True).start()
        done.wait(timeout=max(0.0, self.deadline - time.monotonic()))
        with self._lock:
            return dict(results)
