"""Dev tool: run the engine on dev and show why each non-perfect decision was made.

    py -3.11 tools/explain.py            # reviews, wrong groups and misses with reasons
    py -3.11 tools/explain.py B0056      # everything about one bank line
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from recon.engine import Engine  # noqa: E402


def main():
    focus = set(sys.argv[1:])
    answers = json.load(open(os.path.join(HERE, "answers_dev.json"), encoding="utf-8"))
    truth = {(frozenset(g["bank_ids"]), frozenset(g["invoice_ids"])): g["tags"] for g in answers["groups"]}
    truth_by_bank = {b: g for g in answers["groups"] for b in g["bank_ids"]}
    res = Engine(os.path.join(HERE, "data"), None).run()
    seen = set()
    for d in res.decisions:
        k = (frozenset(d["bank_ids"]), frozenset(d["invoice_ids"]))
        ok = k in truth
        seen.add(k)
        if focus and not (focus & set(d["bank_ids"]) | focus & set(d["invoice_ids"])):
            continue
        if focus or not ok or d["action"] != "match":
            want = [truth_by_bank.get(b, {}).get("invoice_ids") for b in d["bank_ids"]]
            print(f"{'OK ' if ok else 'BAD'} {d['action']:6s} p={d['p']:.3f} {d['bank_ids']} -> {d['invoice_ids']}"
                  f"  truth={want}")
            for r in d["reasons"]:
                print("        ", r)
    for k, tags in truth.items():
        if k not in seen and (not focus or focus & (set(k[0]) | set(k[1]))):
            print("MISS", sorted(k[0]), sorted(k[1]), tags)


if __name__ == "__main__":
    main()
