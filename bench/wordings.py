"""Effect of the caller's alternative wordings on the first stage and on re-ranking. Tuning sets only."""
import pickle, sys
from lib import *
from t3_semantic_search import files as F
from semble.search import _search_semantic, _search_sparse
OUT = Path(sys.argv[1])
sets = [json.loads((ROOT / f"evals/{n}.json").read_text()) for n in ("tune1", "tune2")]
HINTS = {ev["id"]: ev["wordings"] for d in sets for ev in d["evals"]}
cache = {}
def load(d, t):
    if (id(d), t) not in cache:
        root, ix = eng._targets([] if t.startswith("text:") else [str(CORPORA / t)], d["texts"][t[5:]] if t.startswith("text:") else None, "all")[0]
        kinds = np.array([F.kind(c.file_path) if root else "source" for c in ix.chunks])
        cache[id(d), t] = root, ix, {str(k): np.flatnonzero(kinds == k) for k in set(kinds)}, {id(c): i for i, c in enumerate(ix.chunks)}
    return cache[id(d), t]
rows = []
for d in sets:
    for ev in d["evals"]:
        root, ix, strata, at = load(d, ev["target"])
        good = set()
        for a in ev["answers"]:
            ids = ix._file_mapping.get(str((CORPORA / a["file"]).resolve().relative_to(root)), []) if root else range(len(ix.chunks))
            good |= {i for i in ids if ix.chunks[i].start_line <= a["end"] and ix.chunks[i].end_line >= a["start"]}
        hints = HINTS[ev["id"]]; lists = {}
        for q, text in {"q": ev["query"], "joined": " ".join(hints), **{f"h{i}": h for i, h in enumerate(hints)}}.items():
            for k, sel in strata.items():
                lists[q, k, "kw"] = [at[id(r.chunk)] for r in _search_sparse(text, ix._sparse_index, ix.chunks, 100, sel)]
                lists[q, k, "dense"] = [at[id(r.chunk)] for r in _search_semantic(text, ix.model, ix._semantic_index, ix.chunks, 100, sel)]
        rows.append((ev, root, good, lists))
def pool(lists, use, n, cap):
    """Reciprocal-rank merge of the chosen lists, cut to cap; secondary files get a third of the depth."""
    s = {}
    for (q, k, _), ids in lists.items():
        if q in use or (q[0] == "h" and "each" in use):
            for r, i in enumerate(ids[:n if k != "secondary" else n // 3]): s[i] = s.get(i, 0) + 1 / (20 + r)
    return sorted(s, key=s.get, reverse=True)[:cap]
for use in (("q",), ("q", "joined"), ("q", "each"), ("q", "joined", "each")):
    for n, cap in ((20, 999), (40, 999), (60, 999), (60, 60), (60, 100), (60, 150), (100, 150), (100, 999)):
        p = [pool(l, use, n, cap) for _, _, _, l in rows]
        hit = [bool(good & set(x)) for (_, _, good, _), x in zip(rows, p)]
        print(f"{'+'.join(use):16} depth {n:3} cap {cap:3}: right passage kept {sum(hit)}/100, pool {np.mean([len(x) for x in p]):.0f}", [r[0]["id"] for r, h in zip(rows, hit) if not h] if cap == 150 else "", flush=True)
pickle.dump(rows, open(OUT / "rows.pkl", "wb"))
