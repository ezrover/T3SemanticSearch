# Model and design comparisons

These are the experiments behind [docs/design.md](../docs/design.md). You do not need them to use the tool or to run the evals. They read only the tuning questions (`tune1`, `tune2`), except `baseline.py`, which scores plain Semble on the held-out set.

```
python3 evals/fetch.py
bash bench/fetch_models.sh
mkdir -p /tmp/bench
```

| Command, from the repo root | Compares |
|-|-|
| `uv run python bench/sweep.py /tmp/bench/scores.json` | First-stage settings and four re-rankers |
| `uv run python bench/sweep2.py /tmp/bench` | Wider candidate pools and passage context |
| `uv run python bench/second_stage.py` | Which model takes the second look |
| `uv run python bench/recall.py tune1 tune2` | Where right passages are lost before re-ranking |
| `uv run python bench/wordings.py /tmp/bench` | What the wordings add to the first stage |
| `uv run python bench/rerank_wordings.py /tmp/bench` | Whether the re-ranker should read the wordings |
| `uv run python bench/baseline.py` | Plain Semble |

The re-ranker runs take from 10 minutes to over an hour on a laptop. The early scripts now run on the fixed index, so their numbers will differ a little from the table in the design notes, which was measured before the fixes.

`results/` holds the per-question results of the saved eval runs. To see where a missed passage was lost, save a run and pass it in:

```
uv run python evals/run.py tune2 --min 0 --out /tmp/bench/tune2.json
uv run python bench/diagnose.py tune2 /tmp/bench/tune2.json
```
