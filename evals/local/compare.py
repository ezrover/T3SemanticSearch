#!/usr/bin/env python3
"""Tabulate benchmark results, or compare two runs question by question.

    python3 evals/local/compare.py                  # every result in evals/local/results
    python3 evals/local/compare.py old.json new.json
"""
import json, math, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def sign_test(a_only, b_only):
    """Two-sided exact McNemar test on the questions that only one of the two runs got right."""
    n = a_only + b_only
    if not n:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(a_only, b_only) + 1)) / 2**n)


def table():
    print("| Computer | Run | Set | Top 1 | Top 3 | Top 5 | Median search s | Re-rank total s | RAM MB |")
    print("|---|---|---|---|---|---|---|---|---|")
    for path in sorted((HERE / "results").glob("*/*.json")):
        r = json.loads(path.read_text())
        print(f"| {path.parent.name} | {r['name']} | {r['set']} | {r['top1']}/{r['n']} | {r['top3']}/{r['n']} "
              f"| {r['top5']}/{r['n']} | {r['median_search_s']} | {r['rerank_total_s']} | {r['peak_ram_mb']} |")


def pair(first, second):
    a, b = (json.loads(Path(p).read_text()) for p in (first, second))
    ranks_a, ranks_b = ({x["id"]: x["rank"] for x in r["rows"]} for r in (a, b))
    if ranks_a.keys() != ranks_b.keys():
        sys.exit("these runs used different questions")
    print(f"A {a['name']} {a['set']}   B {b['name']} {b['set']}")
    for k in (1, 5):
        a_ok = {i for i, r in ranks_a.items() if r and r <= k}
        b_ok = {i for i, r in ranks_b.items() if r and r <= k}
        a_only, b_only = sorted(a_ok - b_ok), sorted(b_ok - a_ok)
        print(f"top-{k}: A {len(a_ok)}  B {len(b_ok)}  only A {a_only}  only B {b_only}  "
              f"p = {sign_test(len(a_only), len(b_only)):.3f}")


if __name__ == "__main__":
    pair(*sys.argv[1:3]) if len(sys.argv) == 3 else table()
