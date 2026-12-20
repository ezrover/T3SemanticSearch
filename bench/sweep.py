"""Compare first-stage settings and re-rankers on the tuning set (evals/tune1.json) only."""
import json
import sys
import time
from pathlib import Path

import numpy as np

from lib import data, pool, report, scorer

pools = {}
for label, kw in {"semble default": {}, "no code ranking": {"rerank": False}, "dense only": {"alpha": 1.0, "rerank": False}, "sparse only": {"alpha": 0.0, "rerank": False}}.items():
    pools[label] = [pool(ev, 80, **kw) for ev in data["evals"]]
    report(label, pools[label])
both = []
for a, b in zip(pools["semble default"], pools["no code ranking"]):
    seen = {}
    for pair in zip(a, b):
        for h in pair: seen.setdefault(h.row, h)
    both.append(list(seen.values()))
pools["interleaved"] = both; report("interleaved", both)



saved = {}
for folder, file in [("mm", "model_quint8_avx2.onnx"), ("hs", "model.onnx"), ("e32", "model.onnx"), ("e32", "model_quint8_avx2.onnx"), ("e150", "model_quint8_avx2.onnx")]:
    run = scorer(folder, file); base = pools["interleaved"]; t0 = time.time(); S = []
    for ev, p in zip(data["evals"], base):
        S.append(run(ev["query"], [f"{Path(h.path).name}\n{h.content}" for h in p[:60]]))
    dt = (time.time() - t0) / 50
    saved[f"{folder}/{file}"] = [s.tolist() for s in S]
    for n in (20, 40, 60):
        report(f"{folder}/{file[:-5]} n={n}", [[p[i] for i in np.argsort(-s[:n])] for p, s in zip(base, S)], f"{dt:.1f}s/60")
    for w in (0.3, 0.5, 0.7):
        def fuse(p, s):
            r = np.empty(len(s)); r[np.argsort(-s)] = np.arange(len(s))
            f = w / (10 + r) + (1 - w) / (10 + np.arange(len(s)))
            return [p[i] for i in np.argsort(-f)]
        report(f"   fused w={w} n=60", [fuse(p, s) for p, s in zip(base, S)])
json.dump(saved, open(sys.argv[1], "w"))
