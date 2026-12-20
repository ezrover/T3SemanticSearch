"""Third comparison: which model takes the second look, and at how many passages. Tuning set only."""
import time
from lib import *
eng._reranker = None
small = eng.reranker.score
big = scorer("e150", "model_quint8_avx2.onnx")
rows = []
for ev in data["evals"]:
    root, ix = index(ev)
    found = E.first_stage(ev["query"], root, ix)
    s = small(ev["query"], [f"{Path(c.path).name}\n{c.chunk.content}" for c in found]); o = np.argsort(-s, kind="stable")[:20]
    texts = [found[i].in_context() for i in o]
    c32 = small(ev["query"], texts); t = time.time(); c150 = big(ev["query"], texts[:16]); rows.append((found, s, o, c32, c150, time.time() - t))
hit = lambda f: E.Hit(f.path, f.chunk.start_line, f.chunk.end_line, 0, f.chunk.content)
for k in (8, 12, 16):
    for label, mix in {"e150 ctx": lambda s, a, b: b, "e150+e32 ctx": lambda s, a, b: a + b, "e32 ctx .7": lambda s, a, b: .7 * a + .3 * s}.items():
        report(f"second look k={k} {label}", [[hit(f[i]) for i in list(o[:k][np.argsort(-mix(s[o[:k]], a[:k], b[:k]))]) + list(o[k:])] for f, s, o, a, b, _ in rows])
print("seconds for e150 on 16 passages:", np.median([r[-1] for r in rows]))
