---
name: eval-and-bench
description: >-
  Use when running tests, retrieval evaluations, or re-ranker benchmarks in
  T3SemanticSearch, or before modifying chunking, retrieval, ranking, or the
  pinned `semble` version.
---

# Tests, Evals, and Benchmarks

Follow this procedure before and after any change to search, chunking, ranking,
or operations.

## 1. Fast checks (no models required)

```sh
python3 tests/test_ops.py
node --test tests/privacy.test.mjs
node scripts/privacy/privacy-gate.mjs --repo
```

`tests/test_ops.py` also enforces P5 (light start): `doctor`, `hook`, `setup`,
`history`, `stats`, and `purge` must not import `semble`, `numpy`,
`onnxruntime`, `scipy`, or `tokenizers`.

## 2. Engine and MCP tests

```sh
uv run python tests/test_search.py
uv run python tests/test_mcp_ops.py
```

`tests/test_search.py` checks lossless chunking (no dropped or duplicated text
in AsciiDoc, YAML, non-ASCII code, or long lines) and index freshness.

## 3. Retrieval evaluation hygiene

- **Tune only on `tune1` and `tune2`:**
  ```sh
  python3 evals/fetch.py             # one-time download (~245 MB) to ~/.cache
  uv run python evals/run.py tune1 tune2
  uv run python evals/run.py tune1 tune2 --no-wordings
  ```
- **Never tune on `evals/holdout.json`.** Run the held-out set only after the
  design is frozen:
  ```sh
  uv run python evals/run.py         # 50 held-out questions; fails below 98%
  ```
- Do not change the `semble==0.9.1` pin in `pyproject.toml` without re-running
  both `tests/test_search.py` and the full evals.
