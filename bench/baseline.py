"""Plain semble 0.9.1 on the folder evals of the held-out set (it does not take single files or pasted text)."""
import json, os
from pathlib import Path
os.environ["SEMBLE_CACHE_LOCATION"] = str(Path.home() / ".cache/t3-semantic-search/baseline")
from semble import ContentType, SembleIndex
ROOT = Path(__file__).resolve().parent.parent; CORPORA = (Path.home() / ".cache/t3-semantic-search/evals").resolve()
evals = [e for e in json.loads((ROOT / "evals/holdout.json").read_text())["evals"] if (CORPORA / e["target"]).is_dir()]
indexes, ranks = {}, []
for e in evals:
    root = CORPORA / e["target"]
    if root not in indexes: indexes[root] = SembleIndex.from_path(root, content=tuple(ContentType))
    hits = indexes[root].search(e["query"], top_k=10)
    # passages over 100 lines are whole files, not locations, and do not count
    ok = lambda c: c.end_line - c.start_line < 100 and any(str(root / c.file_path) == str(CORPORA / a["file"]) and c.start_line <= a["end"] and c.end_line >= a["start"] for a in e["answers"])
    ranks.append(next((i for i, h in enumerate(hits, 1) if ok(h.chunk)), 99))
print("plain semble, folder evals:", {f"top-{k}": f"{sum(r <= k for r in ranks)}/{len(ranks)}" for k in (1, 3, 5, 10)})
