# Repository guidance

This file provides shared instructions for coding agents (Gemini Antigravity, Codex, and Claude Code). `CLAUDE.md` imports it via `@AGENTS.md`.

## Principles

Follow the six principles in [SPEC.md](SPEC.md):

1. **Fail open on hooks (P1).** A hook never blocks an agent because of its own error: exit 0 and allow the call, logging one line to `<cache>/hook-errors.log`.
2. **Plan, back up, apply, roll back (P2).** Any edit to another program's config shows a plan first, backs up the original bytes, re-checks for drift before writing, writes atomically, and restores prior files if a step fails.
3. **Idempotent config edits (P3).** Running `setup` twice changes nothing. `--remove` restores original JSON formatting (line endings, indent, escapes, final newline) and edits TOML line by line. Refuse unsafe/unparseable configs rather than overwriting them.
4. **Local and private (P4).** No network calls at search time, no telemetry, no API keys. The SQLite journal stores locations (`path:start-end`), never passage text.
5. **Light start (P5).** Subcommands other than search and `--mcp` (`setup`, `doctor`, `upgrade`, `stats`, `history`, `purge`, `hook`) must stay stdlib-only and never import `semble`, `numpy`, `onnxruntime`, `scipy`, or `tokenizers`.
6. **No private data in the repo (P6).** Never commit personal paths, emails, tokens, private IPs, or private repo names. Tests must use temporary home/cache directories.

## Key constraints

- **Pin `semble==0.9.1`.** `src/t3_semantic_search/chunks.py` and `src/t3_semantic_search/files.py` patch `semble` internals to prevent lost text and skipped files. Do not bump `semble` without re-running `tests/test_search.py` and `evals/run.py`.
- **Keep `evals/holdout.json` clean.** Never tune parameters, prompts, or wordings on `evals/holdout.json`; use `tune1` and `tune2` for tuning.
- **Keep MCP tool descriptions small.** Auxiliary tool descriptions (`search_history`, `doctor`, `stats`, `purge`) must total under 1,200 characters and state when *not* to use each tool (`MCP-4`).
- **Support all three primary agents equally:** Claude Code, Codex, and Gemini Antigravity (MCP registration, hooks, skills, and rules).
- **Rebuild docs when editing sources.** After editing `docs/_src/`, `README.md`, `docs/design.md`, or `bench/README.md`, run `python3 docs/_src/build.py` (requires `pandoc`).
- **Privacy gate.** Run `node scripts/privacy/privacy-gate.mjs --repo` (and install git hooks with `--install-hooks`) before pushing.

## Layout

- `src/t3_semantic_search/`: search engine (`engine.py`, `rerank.py`, `chunks.py`, `files.py`), MCP server (`server.py`), CLI (`cli.py`, `ops_cli.py`), agent setup (`agents.py`), hooks (`hooks.py`), health checks (`doctor.py`), journal (`journal.py`), maintenance (`maintenance.py`).
- `.agents/skills/`: agent skills (`.claude/skills` symlinks here so Claude Code, Codex, and Gemini Antigravity share one copy).
- `tests/`: `test_ops.py` (stdlib-only, no models), `test_search.py`, `test_mcp_ops.py`, `privacy.test.mjs`, and `fixtures/hooks/`.
- `evals/` & `bench/`: retrieval evaluation datasets, scorer, and tuning scripts.
- `docs/_src/` & `docs/`: documentation sources and generated site.

## Verification commands

```sh
python3 tests/test_ops.py                        # stdlib only; no models or network
uv run python tests/test_search.py               # search engine behaviour tests
uv run python tests/test_mcp_ops.py              # MCP tool surface tests
node --test tests/privacy.test.mjs               # privacy gate tests
node scripts/privacy/privacy-gate.mjs --repo     # full repo privacy/secret scan
```
