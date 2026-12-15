"""Should the re-ranker see the wordings? Scores the pooled passages both ways. Tuning sets only."""
import pickle, sys
from lib import *
from wordings import pool, load, sets, rows, HINTS, OUT
R = eng.reranker; saved = []
for n, ((ev, root, good, lists), d) in enumerate(zip(rows, [d for d in sets for _ in d["evals"]])):
    _, ix, _, _ = load(d, ev["target"])
    p = pool(lists, ("q", "joined"), 100, 150)
    offsets = E.chunk_offsets(ix.chunks)
    c = [E.Candidate.make(root, ix, i, offsets[i]) for i in p]
    plain = [f"{Path(x.path).name}\n{x.chunk.content}" for x in c]
    both = ev["query"] + " (" + ", ".join(HINTS[ev["id"]]) + ")"
    a, b = R.score(ev["query"], plain), R.score(both, plain)
    look = sorted(set(np.argsort(-a)[:25]) | set(np.argsort(-b)[:25]) | set(np.argsort(-(a + b))[:25]))
    ctx = [c[i].in_context() for i in look]
    saved.append((ev["id"], p, good, a, b, look, R.score(ev["query"], ctx), R.score(both, ctx)))
    if n % 10 == 9: print(n + 1, flush=True)
pickle.dump(saved, open(OUT / "rr.pkl", "wb"))
