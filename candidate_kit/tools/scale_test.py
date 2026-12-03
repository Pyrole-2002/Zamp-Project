"""Dev tool: time the engine on a dataset ~19x dev (hidden-data scale).

    py -3.11 tools/scale_test.py <output_dir_outside_the_kit> [copies]

Copies dev `copies` times with fresh ids and dates shifted by up to 9 weeks, so amounts and
names collide far more than in real data: a worst case for candidate search.
"""

import csv
import os
import shutil
import sys
import time
from datetime import date, timedelta

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from recon.engine import Engine  # noqa: E402


class FakeLLM:
    """Stands in for llm.LLM: no network, no spend, configurable latency."""
    api_key = "fake"

    def __init__(self, latency):
        self.latency, self.spent_usd, self.calls = latency, 0.0, 0

    def complete(self, prompt, **kw):
        self.calls += 1
        time.sleep(self.latency)
        return '{"items": []}'


def shift(d, k):
    return (date.fromisoformat(d) + timedelta(days=7 * (k % 10))).isoformat()


def main():
    out, copies = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 19
    if os.path.abspath(out).startswith(HERE):
        sys.exit("write synthetic data outside the kit so pack.py never ships it")
    src = os.path.join(HERE, "data")
    os.makedirs(out, exist_ok=True)

    def rows(name):
        with open(os.path.join(src, name), encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def write(name, rs):
        with open(os.path.join(out, name), "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rs[0]))
            w.writeheader()
            w.writerows(rs)

    cust, inv, bank = [], [], []
    for k in range(copies):
        for r in rows("customers.csv"):
            cust.append({**r, "customer_id": f"{r['customer_id']}_{k}"})
        for r in rows("invoices.csv"):
            inv.append({**r, "invoice_id": f"{r['invoice_id']}_{k}", "customer_id": f"{r['customer_id']}_{k}",
                        "invoice_date": shift(r["invoice_date"], k), "due_date": shift(r["due_date"], k)})
        for r in rows("bank.csv"):
            bank.append({**r, "txn_id": f"{r['txn_id']}_{k}", "date": shift(r["date"], k)})
    write("customers.csv", cust)
    write("invoices.csv", inv)
    write("bank.csv", bank)
    fx = rows("fx_rates.csv")
    last = max(date.fromisoformat(r["date"]) for r in fx)
    extra = [{**r, "date": (date.fromisoformat(r["date"]) + timedelta(days=200)).isoformat()} for r in fx]
    write("fx_rates.csv", fx + [r for r in extra if date.fromisoformat(r["date"]) > last])
    rdir = os.path.join(out, "remittances")
    os.makedirs(rdir, exist_ok=True)
    for k in range(copies):
        for name in os.listdir(os.path.join(src, "remittances")):
            stem, ext = os.path.splitext(name)
            data = open(os.path.join(src, "remittances", name), "rb").read()
            if ext == ".txt":
                data = data.replace(b"_advice.jpg", f"_{k}_advice.jpg".encode())
                new = f"{stem}_{k}{ext}"
            else:
                new = name.replace("_advice", f"_{k}_advice")
            open(os.path.join(rdir, new), "wb").write(data)
    t = time.monotonic()
    res = Engine(out, None, FakeLLM(latency=float(os.environ.get("FAKE_LATENCY", "4")))).run()
    print(f"{len(bank)} bank lines, {len(inv)} invoices: {time.monotonic() - t:.1f}s, "
          f"{len(res.matches)} matches, {len(res.needs_review)} reviews, emails={len(os.listdir(rdir))}")
    shutil.rmtree(out)


if __name__ == "__main__":
    main()
