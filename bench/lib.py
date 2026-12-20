"""Shared pieces of the model comparison. Reads the tuning set (evals/tune1.json) only."""
import json, sys, time
from dataclasses import dataclass
from pathlib import Path
import numpy as np, onnxruntime as ort
from tokenizers import Tokenizer
from t3_semantic_search import engine as E

ROOT = Path(__file__).resolve().parent.parent
CORPORA = E.CACHE / "evals"; MODELS = E.CACHE / "models"
data = json.loads((ROOT / "evals/tune1.json").read_text())
eng = E.Engine()

def right(ev, h):
    for a in ev["answers"]:
        name = "text" if ev["target"].startswith("text:") else str(CORPORA / a["file"])
        if h.path == name and h.start_line <= a["end"] and h.end_line >= a["start"]: return True
    return False

def index(ev):
    t = ev["target"]
    if t.startswith("text:"): return "", eng._text(data["texts"][t[5:]])
    p = (CORPORA / t).resolve()
    return (str(p), folders.setdefault(t, None) or folders.__setitem__(t, eng._folder(p, "all")) or folders[t]) if p.is_dir() else ("", eng._file(p))
folders = {}

@dataclass(frozen=True)
class RankedHit(E.Hit):
    row: int


def pool(ev, n, **kw):
    root, ix = index(ev)
    rows = {id(chunk): row for row, chunk in enumerate(ix.chunks)}
    return [RankedHit(str(Path(root) / r.chunk.file_path) if root else r.chunk.file_path,
                      r.chunk.start_line, r.chunk.end_line, r.score, r.chunk.content, rows[id(r.chunk)])
            for r in ix.search(ev["query"], top_k=n, **kw)]

def report(name, ranked, extra=""):
    ranks = [next((i + 1 for i, h in enumerate(r) if right(ev, h)), 999) for ev, r in zip(data["evals"], ranked)]
    print(f"{name:44}", " ".join(f"@{k}={sum(r <= k for r in ranks):2}" for k in (1, 3, 5, 10, 20, 40, 80)), extra, flush=True)
    return ranks

def scorer(folder, file):
    o = ort.SessionOptions(); o.log_severity_level = 3
    s = ort.InferenceSession(str(MODELS / folder / file), o, providers=["CPUExecutionProvider"])
    t = Tokenizer.from_file(str(MODELS / folder / "tokenizer.json")); t.enable_truncation(512); t.enable_padding()
    names = {i.name for i in s.get_inputs()}
    head = None
    if (MODELS / folder / "2_Dense.safetensors").exists():  # CLS pooling, dense + GELU, layer norm, dense
        from safetensors.numpy import load_file
        from scipy.special import erf
        a, n, b = (load_file(str(MODELS / folder / f"{x}.safetensors")) for x in ("2_Dense", "3_LayerNorm", "4_Dense"))
        def head(h):
            x = h[:, 0] @ a["linear.weight"].T + a.get("linear.bias", 0); x = x * 0.5 * (1 + erf(x / 2 ** 0.5))
            x = (x - x.mean(-1, keepdims=True)) / np.sqrt(x.var(-1, keepdims=True) + 1e-5) * n["norm.weight"] + n["norm.bias"]
            return x @ b["linear.weight"].T + b["linear.bias"]
    def run(q, docs):
        out = []
        for i in range(0, len(docs), 16):
            e = t.encode_batch([(q, d) for d in docs[i:i + 16]])
            f = {"input_ids": [x.ids for x in e], "attention_mask": [x.attention_mask for x in e], "token_type_ids": [x.type_ids for x in e]}
            y = s.run(None, {k: np.array(v, dtype=np.int64) for k, v in f.items() if k in names})[0]
            out += list((head(y) if head else y).ravel())
        return np.array(out)
    return run

