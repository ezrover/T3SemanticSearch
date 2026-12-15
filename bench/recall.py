"""How often the right passage survives the first stage, for several retrieval designs. Uses both tuning sets."""
import sys
from collections import Counter
from lib import *
from t3_semantic_search import files as F
from semble.search import _search_semantic, _search_sparse
sys.path.insert(0, str(ROOT / "evals")); import run
sets = [json.loads((ROOT / f"evals/{n}.json").read_text()) for n in sys.argv[1:]]
cache = {}
def load(d, ev):
    key = (id(d), ev["target"])
    if key not in cache:
        t = ev["target"]
        root, ix = eng._targets([] if t.startswith("text:") else [str(CORPORA / t)], d["texts"][t[5:]] if t.startswith("text:") else None, "all")[0]
        kinds = np.array([F.kind(c.file_path) if root else "source" for c in ix.chunks])
        cache[key] = (root, ix, {k: np.flatnonzero(kinds == k) for k in set(kinds)}, {id(c): i for i, c in enumerate(ix.chunks)})
        print(t, {k: len(v) for k, v in cache[key][2].items()}, flush=True)
    return cache[key]
rows = []
for d in sets:
    for ev in d["evals"]:
        root, ix, strata, at = load(d, ev)
        good = {i for i, c in enumerate(ix.chunks) if any((Path(root, c.file_path) == CORPORA.resolve() / a["file"] if root else True) and c.start_line <= a["end"] and c.end_line >= a["start"] for a in ev["answers"])} if not root else None
        if good is None:
            good = set()
            for a in ev["answers"]:
                rel = str((CORPORA / a["file"]).resolve().relative_to(root))
                good |= {i for i in ix._file_mapping.get(rel, []) if ix.chunks[i].start_line <= a["end"] and ix.chunks[i].end_line >= a["start"]}
        ranks = {}
        for k, sel in [("all", None), *strata.items()]:
            for label, f in (("kw", lambda n, s: _search_sparse(ev["query"], ix._sparse_index, ix.chunks, n, s)), ("dense", lambda n, s: _search_semantic(ev["query"], ix.model, ix._semantic_index, ix.chunks, n, s))):
                order = [at[id(r.chunk)] for r in f(1000, sel)]
                ranks[k, label] = next((n for n, i in enumerate(order, 1) if i in good), 9999)
        rows.append((ev, len(good), ranks, len(strata)))
print("evals whose passage is not indexed:", [ev["id"] for ev, g, *_ in rows if not g])
for n in (20, 40, 60, 100, 150):
    flat = sum(min(r["all", "kw"], r["all", "dense"]) <= n for _, _, r, _ in rows)
    split = sum(any(v <= (n if k != "secondary" else n // 3) for (k, _), v in r.items() if k != "all") for _, _, r, _ in rows)
    print(f"top {n:3} per list: whole folder {flat}/{len(rows)}   by kind {split}/{len(rows)}")
for ev, g, r, _ in rows:
    if min(v for (k, _), v in r.items() if k != "all") > 40: print(ev["id"], g, {f"{k}/{l}": v for (k, l), v in r.items()}, ev["query"])
