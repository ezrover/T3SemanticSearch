#!/usr/bin/env python3
"""Score the search on an eval set. Correct means an accepted passage is among the top 5 results."""
import argparse, json, math, os, statistics, sys, time
from pathlib import Path

from t3_semantic_search.engine import CACHE, Engine

HERE = Path(__file__).resolve().parent
CORPORA = Path(os.environ.get("T3_SEMANTIC_SEARCH_EVALS", CACHE / "evals")).resolve()


def is_correct(eval_, hit):
    pasted = eval_["target"].startswith("text:")
    return any(hit.path == ("text" if pasted else str(CORPORA / answer["file"]))
               and hit.start_line <= answer["end"] and hit.end_line >= answer["start"] for answer in eval_["answers"])


def interval(passed, total, z=1.96):
    """95% Wilson interval."""
    p, d = passed / total, 1 + z * z / total
    mid, half = (p + z * z / (2 * total)) / d, z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / d
    return f"{mid - half:.0%}-{mid + half:.0%}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sets", nargs="*", default=["holdout"], help="eval set names in this folder (default: holdout)")
    parser.add_argument("--min", type=float, default=0.98, help="fail below this top-5 accuracy (default 0.98)")
    parser.add_argument("--no-wordings", action="store_true", help="search with the question alone")
    parser.add_argument("--out", help="write each result to this JSON file")
    args = parser.parse_args()
    engine, failed, rows = Engine(), False, []
    for name in args.sets:
        data = json.loads((HERE / f"{name}.json").read_text())
        ranks, times, longest = [], [], 0
        for eval_ in data["evals"]:
            pasted = eval_["target"].startswith("text:")
            paths = None if pasted else [str(CORPORA / eval_["target"])]
            started = time.time()
            hits = engine.search(eval_["query"], paths, data["texts"][eval_["target"][5:]] if pasted else None, top_k=10,
                                 wordings=None if args.no_wordings else eval_.get("wordings"))
            times.append(time.time() - started)
            rank = next((i for i, hit in enumerate(hits, 1) if is_correct(eval_, hit)), None)
            longest = max([longest, *(h.end_line - h.start_line + 1 for h in hits)])
            ranks.append(rank)
            rows.append({"set": name, "id": eval_["id"], "rank": rank, "query": eval_["query"],
                         "top": [f"{h.path}:{h.start_line}-{h.end_line}" for h in hits[:5]]})
            print(f"{'ok  ' if rank and rank <= 5 else 'MISS'} {eval_['id']:12} rank {rank or '>10'}", flush=True)
        total = len(ranks)
        count = {k: sum(1 for r in ranks if r and r <= k) for k in (1, 3, 5, 10)}
        print(f"\n{name}: " + ", ".join(f"top-{k} {n}/{total} ({n / total:.0%})" for k, n in count.items())
              + f"\n  top-5 95% interval {interval(count[5], total)}; median search {statistics.median(times):.1f}s;"
              f" longest passage {longest} lines\n")
        failed |= count[5] / total < args.min
    if args.out:
        Path(args.out).write_text(json.dumps(rows, indent=1))
    sys.exit(failed)


if __name__ == "__main__":
    main()
