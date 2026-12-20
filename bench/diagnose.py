"""For each miss, show where the right passage was lost: not indexed, not retrieved, or ranked low."""
import json
import sys
from pathlib import Path
from t3_semantic_search import engine as E
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))
import run  # noqa: E402
name, misses = sys.argv[1], {r["id"]: r for r in json.loads(Path(sys.argv[2]).read_text()) if not r["rank"] or r["rank"] > 5}
eng = E.Engine()
data = json.loads((ROOT / f"evals/{name}.json").read_text())
for ev in data["evals"]:
    if ev["id"] not in misses:
        continue
    target = ev["target"]
    pasted = target.startswith("text:")
    (root, ix), = eng._targets([] if pasted else [str(run.CORPORA / target)],
                              data["texts"][target[5:]] if pasted else None, "all")
    good = [i for i, c in enumerate(ix.chunks) if run.is_correct(ev, E.Hit(str(Path(root) / c.file_path) if root else c.file_path, c.start_line, c.end_line, 0, ""))]
    rows = {id(c): i for i, c in enumerate(ix.chunks)}
    at = {}
    for label, alpha in (("keyword", 0.0), ("dense", 1.0)):
        order = [rows[id(r.chunk)] for r in ix.search(ev["query"], top_k=2000, alpha=alpha, rerank=False)]
        at[label] = next((n for n, i in enumerate(order, 1) if i in good), None)
    print(f"\n## {ev['id']} chunks={len(ix.chunks)} right passages indexed={len(good)} ranks={at} final={misses[ev['id']]['rank']}\nQ: {ev['query']}\nwhy: {ev['why']}")
    print("answers:", [(a["file"], a["start"], a["end"]) for a in ev["answers"]])
    print("got:", *misses[ev["id"]]["top"], sep="\n   ")
