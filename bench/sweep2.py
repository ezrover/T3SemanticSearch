"""Second comparison: candidate pools, passage context and more re-rankers, on the tuning set."""
import pickle, sys, time
from lib import *
OUT = Path(sys.argv[1])

def union(ev, n):
    """Best n from the dense and n from the sparse list, interleaved."""
    a, b = pool(ev, n, alpha=1.0, rerank=False), pool(ev, n, alpha=0.0, rerank=False)
    seen = {}
    for i in range(max(len(a), len(b))):
        for p in (b, a):
            if i < len(p): seen.setdefault(p[i].row, p[i])
    return list(seen.values())

def context(ev, hits, chars):
    """Text around each passage from the same file, so a cut-off passage keeps its meaning."""
    _, ix = index(ev)
    out = []
    for h in hits:
        i = h.row
        before = ix.chunks[i - 1].content[-chars:] if i and ix.chunks[i - 1].file_path == ix.chunks[i].file_path else ""
        after = ix.chunks[i + 1].content[:chars] if i + 1 < len(ix.chunks) and ix.chunks[i + 1].file_path == ix.chunks[i].file_path else ""
        out.append((before, after))
    return out

if __name__ == "__main__":
    pools = [union(ev, 60) for ev in data["evals"]]
    ctx = [context(ev, p, 300) for ev, p in zip(data["evals"], pools)]
    report("union 60+60 (no rerank)", pools, f"mean size {np.mean([len(p) for p in pools]):.0f}")
    pickle.dump((pools, ctx), open(OUT / "pools.pkl", "wb"))
    def rel(ev, h): return Path(h.path).name if ev["target"].startswith("text:") else str(Path(h.path).relative_to(CORPORA))
    for folder, file in [("e32", "model.onnx"), ("e150", "model_quint8_avx2.onnx")]:
        run = scorer(folder, file)
        for label, make in {
            "name+text": lambda ev, h, c: f"{Path(h.path).name}\n{h.content}",
            "path+text": lambda ev, h, c: f"{rel(ev, h)}\n{h.content}",
            "path+context": lambda ev, h, c: f"{rel(ev, h)}\n{c[0]}{h.content}{c[1]}",
        }.items():
            if folder == "e150" and label == "path+text": continue
            t0 = time.time()
            S = [run(ev["query"], [make(ev, h, c) for h, c in zip(p, cs)]) for ev, p, cs in zip(data["evals"], pools, ctx)]
            pickle.dump(S, open(OUT / f"{folder}-{label}.pkl", "wb"))
            ranks = report(f"{folder} {label}", [[p[i] for i in np.argsort(-s)] for p, s in zip(pools, S)], f"{(time.time() - t0) / 50:.1f}s/query")
            print("     misses:", [(ev["id"], r) for ev, r in zip(data["evals"], ranks) if r > 5], flush=True)
