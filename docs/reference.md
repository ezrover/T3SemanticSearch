# Technical reference

## MCP tool: `semantic_search`

Start the server with `t3-semantic-search --mcp`. It speaks MCP over stdio and offers one tool.

| Input | Type | Default | Meaning |
|---|---|---|---|
| `query` | string | required | The question, in plain words. |
| `wordings` | list of strings | none | 2 to 4 phrases the passage probably uses. |
| `paths` | list of strings | none | Absolute paths of folders or files. Relative paths are refused. |
| `text` | string | none | Text to search, instead of or as well as `paths`. |
| `top_k` | integer, 1 to 20 | 5 | Number of passages. |
| `content` | `all`, `code`, `docs`, `config` | `all` | File types searched inside folders. |

Give at least one of `paths` or `text`. The result is one block per passage: `path:start-end`, a score, then the numbered lines, best first.

After 45 seconds the search continues in the background. Repeat the call with the same arguments to check progress or collect the result. The server keeps an unclaimed result or error for two minutes after completion. It accepts up to 16 pending searches, including unclaimed results. After 10 idle minutes it releases models and indexes at the next minute check.

## Command line

```
t3-semantic-search [options] "question" [folder or file ...]
```

| Option | Meaning |
|---|---|
| `-` (as a path) | Search standard input. Empty input alone returns an error. With other paths, only those paths are searched. |
| `-k`, `--top-k N` | Number of passages (default 5, at least 1). |
| `-w`, `--wording PHRASE` | A likely phrase. Repeat for more. |
| `--content all\|code\|docs\|config` | File types searched inside folders. |
| `--json` | Print `path`, `start_line`, `end_line`, `score` and `content` as JSON. |
| `--mcp` | Run as an MCP server. |

The exit code is 0 on success, 1 when the search cannot run (for example a missing path) and 2 for wrong arguments.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `T3_SEMANTIC_SEARCH_CACHE` | `~/.cache/t3-semantic-search` | Where indexes are stored. |
| `T3_SEMANTIC_SEARCH_ONNX` | chosen from the processor | Re-ranker file in the model repository. The int8 file on AVX-512 VNNI processors, else `onnx/model.onnx`. |
| `T3_SEMANTIC_SEARCH_MAX_FILE_BYTES` | `50000000` | Largest file searched. |
| `T3_SEMANTIC_SEARCH_EVALS` | `<cache>/evals` | Where the eval files are kept. |

## Python

`uv tool install` keeps the package in its own environment. To import it, work in a clone (`uv run python your_script.py`) or add it to your project with `uv add git+https://github.com/ezrover/T3SemanticSearch`.

```python
from t3_semantic_search.engine import Engine

for hit in Engine().search("where is the retry limit", paths=["/path/to/project"], top_k=3):
    print(hit.path, hit.start_line, hit.end_line, hit.score)
```

`Engine.search(query, paths=None, text=None, top_k=5, content="all", wordings=None)` returns `Hit` objects and raises `SearchError` with the reason when it cannot search. Pasted text has the path `text`.

## Source files

| File | Contents |
|---|---|
| `src/t3_semantic_search/engine.py` | Indexing, candidate selection, ranking and settings. |
| `src/t3_semantic_search/chunks.py` | Cutting files into passages. |
| `src/t3_semantic_search/files.py` | Which files are searched and how they are grouped. |
| `src/t3_semantic_search/rerank.py` | The cross-encoder re-ranker. |
| `src/t3_semantic_search/server.py` | The MCP server. |
| `src/t3_semantic_search/cli.py` | The command line. |
