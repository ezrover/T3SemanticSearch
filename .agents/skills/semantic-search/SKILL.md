---
name: semantic-search
description: >-
  Use when searching folders, large files, or pasted text by meaning with
  t3-semantic-search (MCP tool `semantic_search` or CLI `t3-semantic-search`),
  when crafting `wordings` for higher recall, or when deciding between
  `semantic_search`, `search_history`, and `grep`.
---

# Semantic Search Workflow

`semantic_search` finds passages by meaning locally (no network, no API key)
and returns `path:start-end` with numbered lines.

## When to use which tool

- **Use `semantic_search`** when you do not know the exact wording ("where are
  expired tokens refreshed?", "what does this spec say about lock recovery?"),
  or when a text file is too large (>256 KB) to read whole.
- **Use `grep`** when you know the exact string or need every occurrence.
- **Use `search_history`** before repeating a search in the same project—it
  lists recent queries and their top `path:start-end` hit so you can open the
  lines directly.

## Getting high recall (98% vs 90% Top-5)

1. **Ask one specific question per call** (6–25 words works best).
2. **Always supply `wordings` (2–4 short phrases)** that the target passage
   itself likely uses—technical terms, synonyms, likely identifiers, or section
   headings different from the words in `query`.
3. **Narrow `paths` and `content`** (`all`, `code`, `docs`, `config`) when you
   know where the answer lives. Pass absolute paths.
4. **Use quotes or exact identifiers** when you know a specific phrase or
   symbol (e.g. `"lock recovery"` or `validate_cache`)—the engine gives quoted
   phrases and code identifiers an extra lexical pass automatically.
5. **Verify before relying on a hit.** Semantic search always returns the
   closest passages even when the answer is absent. Read the returned lines; if
   none fit, rephrase once with different `wordings` before concluding it is
   missing.

## Agent setup & diagnostics

```sh
t3-semantic-search setup --dry-run
t3-semantic-search setup --hooks --agents claude-code,codex,antigravity
t3-semantic-search doctor
```
