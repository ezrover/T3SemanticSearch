# SPEC: operations layer

Status: implemented in 0.2.0 and reviewed independently (see the end of this file). This file is the acceptance contract for everything around the search engine. The search behaviour itself is described in `docs/design.md` and is not changed by this spec.

## Origin and licence

A comparison with a similar project (context-mode) showed that its strength is the work around the search: install, health checks, upgrades, per-agent adapters, hooks, session memory and test depth. This spec adds those to T3SemanticSearch.

Everything is written from the described behaviour. No code is copied: that project uses the Elastic License 2.0 and this one is MIT.

## Non-goals

- No sandboxed code execution, no output interception for `Bash` or `WebFetch`, no hosted service, no telemetry. The tool stays a read-only search.
- No change to ranking, chunking or the models.
- No dependency beyond the standard library for the new modules.

## Principles

- **P1 Fail open.** A hook never blocks the agent because of its own error: it exits 0 and allows the call.
- **P2 Plan, back up, apply, roll back.** Anything that edits another program's config shows a plan first, saves the original, and restores it if a step fails.
- **P3 Idempotent.** Running setup twice changes nothing the second time. Remove after setup restores the original bytes when the file is in a style this tool reproduces: line endings, indent width or tabs, a minified single line, `\u` escapes and the final newline are kept, and so are key order and values. Other layout (for example an object written on one line inside an indented file) is normalised to the file's dominant style. A file that setup created is left holding an empty config after `--remove`, not deleted. A JSON file with duplicate keys or a number that cannot be written back exactly (such as `1e400`) is refused, never rewritten. TOML files are edited line by line and keep every other byte.
- **P4 Local and private.** Nothing is sent anywhere. The journal stores locations (path and line range), never passage text. `T3_SEMANTIC_SEARCH_JOURNAL=0` turns it off.
- **P5 Light start.** Commands other than search and `--mcp` do not import semble, onnxruntime or numpy.
- **P6 No private data in the repo.** Paths in code and tests are built from a home folder passed in, never typed.

## Command line

Subcommands are recognised only as the first argument: `setup`, `doctor`, `upgrade`, `stats`, `history`, `purge`, `hook`. Any other first argument is a search query, as before. To search for one of those words, put `--` first.

| ID | Requirement |
|-|-|
| CLI-1 | `t3-semantic-search --version` prints the package version and exits 0. |
| CLI-2 | Existing search and `--mcp` behaviour is unchanged. |
| CLI-3 | Every subcommand prints `--help`. |
| CLI-4 | Piped input and output are UTF-8 whatever the locale, unless `PYTHONIOENCODING` is set; a character that cannot be encoded never ends a search with an error. |

## Setup (`setup`)

`setup [--agents a,b] [--hooks] [--remove] [--dry-run] [--yes]`

Hosts: `claude-code`, `codex`, `antigravity`, `gemini`, `qwen`, `kiro`, `opencode`, `vscode`, `copilot-cli`. Each has a config file and an entry format; the registered server is named `semantic-search`, runs this program's absolute path with the argument `--mcp`.

| ID | Requirement |
|-|-|
| SET-1 | With no `--agents`, setup targets every host whose config folder or file already exists, and says which it skipped. |
| SET-2 | Setup prints the plan (host, file, action: add, update, unchanged, remove) before changing anything. `--dry-run` stops there and changes nothing. |
| SET-3 | Before the first change to a file, its original bytes are copied to `<cache>/backups/<timestamp>-<host>/`. A file that did not exist is recorded as absent. |
| SET-4 | Before each write the file is read again; if it differs from what the plan saw, that file is not written and the run is rolled back. If any write fails, every file already written in that run is restored, and the command exits 1 naming the failed host. A failed restore says which backup folder holds the original. |
| SET-5 | Existing keys in a host's config, including other MCP servers and any extra keys the user put in this tool's own entry (such as `env`), are preserved: only `type`, `command` and `args` are set. Config that cannot be read or parsed (permission denied, a folder or broken link in its place, invalid or unsafe JSON or TOML) is never overwritten: that host is reported as an error and skipped, and the others are still set up (exit 1). |
| SET-6 | A second run reports `unchanged` for every host and writes nothing. |
| SET-7 | `--remove` deletes only the `semantic-search` entry (and its hook entries), leaving the rest of the file, including comments that belong to the next table. If the entry is written in a TOML form that cannot be edited safely (dotted keys, inline table), setup reports an error instead of a false success, and writes nothing. |
| SET-8 | The command path is resolved with `shutil.which` or the running script; if it cannot be found as an absolute path, setup fails before planning. |
| SET-9 | Writes are atomic: a temporary file in the same folder, then a rename. A config that is a symbolic link stays a link; the file it points to is replaced. |
| SET-10 | A tool reload note is printed: agents already open do not see the new tool. |

## Hooks (`setup --hooks`, `hook <event>`)

Supported for Claude Code (`~/.claude/settings.json`), Codex (`~/.codex/hooks.json`; Codex asks you to trust a new hook the first time) and Gemini Antigravity (`~/.gemini/config/hooks.json`). Hosts without a verified hook format are named as unsupported in the plan, not silently skipped. `setup --hooks-only` installs hooks without registering the MCP server, for agents that already get it another way (T3 Code).

| ID | Requirement |
|-|-|
| HOOK-1 | `hook pre-tool-use` reads the host's JSON from stdin and writes the host's reply to stdout (`hookSpecificOutput` for Claude Code/Codex; protojson `{"decision": "deny", "reason": ...}` for Gemini Antigravity). |
| HOOK-2b | A shell tool call (`Bash`, `shell`, `exec_command`, `run_command` and the other shell tool names Codex uses) that is exactly `cat <one file>`, with no flag, pipe, redirect, substitution or glob, is treated like a whole-file `Read`. Anything else is allowed. |
| HOOK-2 | A `Read` (or Antigravity `read_file` / `view_file`) of a text file larger than `T3_SEMANTIC_SEARCH_HOOK_BYTES` (default 262144) with no `offset`/`limit` (or `StartLine`/`EndLine`/`ByteOffset`) is denied with a reason that names `semantic_search` and the ranged read. A ranged read is allowed. |
| HOOK-3b | The server counts as present when Claude Code (user, project or `.mcp.json`), T3 Code (`~/.t3/userdata/settings.json`), Codex (`config.toml`) or Gemini Antigravity (`~/.gemini/config/mcp_config.json`) has it. |
| HOOK-3 | A missing file, a small file, a non-`Read` tool, a missing semantic-search server, unparsable input, an empty stdin or any exception results in exit 0 and an allow (empty output). |
| HOOK-4 | `hook session-start` prints one line of added context (`additionalContext` for Claude Code/Codex; `injectSteps` for Gemini Antigravity) that names the tools and, when the journal has entries for the project, how many earlier searches exist. |
| HOOK-5 | The hook never writes to stderr or stdout except its reply; errors, including journal errors, go as one line to `<cache>/hook-errors.log`. It finishes in under one second on a cold start (no heavy imports, P5). |
| HOOK-6 | Hooks are installed into the host's settings by setup, de-duplicated by command, and removed by `setup --remove` (with or without `--hooks`). `setup --remove --hooks-only` removes the hooks and keeps the server. |
| HOOK-7 | `T3_SEMANTIC_SEARCH_HOOKS=0` makes every hook a no-op. |

## Journal and session memory

A SQLite file `<cache>/journal.db`, standard library only, WAL mode.

| ID | Requirement |
|-|-|
| JRN-1 | Each search from the MCP server or CLI records: time, session id, query, wordings, paths, `top_k`, number of hits, the best hit as `path:start-end`, and elapsed milliseconds. |
| JRN-2 | Passage text is never stored. |
| JRN-3 | A journal failure never fails a search, and a locked journal delays it by at most a few seconds (short waits, a few retries, then the row is dropped). Failures are written once to `hook-errors.log` and never printed. In the CLI, results are printed before the journal is written. |
| JRN-4 | The MCP server session id is random per server process; the CLI uses `cli`. |
| JRN-5 | Concurrent writers (threads and processes) do not lose rows or raise to the caller under ordinary contention (tested with 4 processes x 8 threads). A row is dropped only when another process holds a lock for longer than the JRN-3 budget. |
| JRN-6 | Rows older than 90 days are pruned when the journal is opened, at most once a day. |
| JRN-7 | `T3_SEMANTIC_SEARCH_JOURNAL=0` records nothing and creates no file. |
| JRN-8 | MCP tool `search_history(limit=10, session="current"\|"all")` and CLI `history [-n N] [--all]` list recent searches, newest first, with the best hit location so the agent can reopen it without searching again. The CLI records absolute paths, so its searches count toward the session-start total. |

## Doctor (`doctor`, MCP tool `doctor`)

Prints one row per check: status (`PASS`, `WARN`, `FAIL`), detail, and a fix command for each non-PASS. Exit code 1 if any FAIL.

| ID | Check |
|-|-|
| DOC-1 | Python version in the supported range. |
| DOC-2 | `semble`, `onnxruntime`, `tokenizers`, `huggingface_hub` importable (checked with `importlib.util.find_spec`, not imported). |
| DOC-3 | Re-ranker and embedding models are already in the local Hugging Face cache, found the way `huggingface_hub` finds it (`HF_HUB_CACHE`, then `HUGGINGFACE_HUB_CACHE`, then `HF_HOME`), and no download is marked incomplete (WARN, not FAIL, with the first-run download note). |
| DOC-4 | The cache folder is writable and its size is reported. |
| DOC-5 | For each host: registered, registered with a command that exists, or not registered (WARN only for hosts whose config exists). |
| DOC-6 | Hooks: installed and pointing at an existing command, or not installed (informational). |
| DOC-7 | Journal opens and is readable (FAIL when damaged; WARN, without suggesting a purge, when another process holds it). |
| DOC-8 | The running command path is absolute and exists. |
| DOC-9 | Secret-looking values in any printed detail are masked. Nothing prints the contents of a host config beyond this tool's own entry. |
| DOC-10 | `doctor --json` prints a machine-readable list. |

## Upgrade and maintenance

| ID | Requirement |
|-|-|
| UPG-1 | `upgrade` runs `uv tool upgrade t3-semantic-search`, then `doctor`. If `uv` is not found it prints the manual command and exits 1. `--dry-run` prints the command only. |
| UPG-2 | `stats` prints search count (session, today, all time), median and slowest elapsed time, cache size and number of indexed folders. |
| UPG-3 | `purge --indexes` deletes only folders named `index*` inside the cache folder that hold an index (a `metadata.json`), and symbolic links of that name as links. `purge --journal` empties the journal in place (the file stays, because another server may have it open; a file that is not a database is deleted). `purge --all` does both. Nothing else is touched, and a cache path that is not the configured one, or is the home folder or a drive root, is refused. |
| UPG-4 | `purge` needs `--yes`, or an interactive `y`. The MCP tool `purge` can delete saved indexes only (they rebuild), never the journal, and needs `confirm=true`; otherwise it describes what would be deleted and deletes nothing. It waits up to ten seconds for a search in progress (then asks the agent to call again) and clears the in-memory indexes first. Purging deletes indexes only inside this server process's lock: another server process that is building an index at that moment is not coordinated with. Purging the journal refuses, and leaves the file alone, while another process holds it. |
| UPG-5 | `purge` reports what it deleted and the bytes freed. |

## MCP surface

| ID | Requirement |
|-|-|
| MCP-1 | `semantic_search` keeps its name, inputs and output format. |
| MCP-2 | New tools: `search_history`, `doctor`, `stats`, `purge`. Their descriptions are short and say when not to use them. |
| MCP-3 | The server instructions mention `search_history` in one sentence. |
| MCP-4 | Tool-description size stays small: the four new descriptions total under 1,200 characters. |

## Tests

| ID | Requirement |
|-|-|
| TST-1 | `tests/test_ops.py` covers the IDs above with a temporary home folder, and needs neither models nor network. The class `Regressions` holds one test for each defect an independent review found. |
| TST-2 | Hook payload fixtures live in `tests/fixtures/hooks/` and are replayed through `hook` as a subprocess, checking stdout and exit code. |
| TST-3 | A round trip test per host: setup, setup again (unchanged), remove, and compare with the original bytes. |
| TST-4 | A failure-injection test for SET-4: the second write fails and the first file is restored. |
| TST-5 | A subprocess test for P5: `doctor --help` and `hook pre-tool-use` do not import semble or numpy. |
| TST-6 | A concurrency test for JRN-5. |
| TST-7 | A CI workflow runs `tests/test_ops.py` on Linux, macOS and Windows with plain Python, and the full suite on Linux. |
| TST-8 | The existing 27 tests in `tests/test_search.py` keep passing. |

## Documentation

| ID | Requirement |
|-|-|
| DOC-D1 | `README.md` and `docs/_src/` describe setup, doctor, upgrade, hooks, history, stats and purge, and the privacy of the journal. |
| DOC-D2 | `THIRD_PARTY_NOTICES.md` is unchanged (no new dependency). |

## Review record

An independent review (a fresh Opus 5.5 agent, same model family as the author, so a self-review in the sense of the project rules) read the code against this spec and ran experiments in a temporary home. It reported 15 defects; each was checked against the code and fixed, with a regression test in `tests/test_ops.py` (class `Regressions`) or `tests/test_mcp_ops.py`:

1. Setup overwrote a file edited after the plan (now re-read before writing; SET-4).
2. A symbolic-link config was replaced by a regular file (SET-9).
3. A locked journal could stall a search for about 50 seconds (JRN-3).
4. The session-start hook wrote to stderr when the journal failed (HOOK-5).
5. An update replaced the user's extra keys in the entry (SET-5, SET-6).
6. Remove rewrote JSON in a different style (P3).
7. TOML remove reported success without removing, and could drop the next table's comment (SET-7).
8. A failed rollback named the wrong backup folder (SET-4).
9. `purge` matched files named `index*` and any folder of that name (UPG-3).
10. MCP `purge` raced with searches and could delete the journal under another process (UPG-4).
11. `search_history` parameter was `scope`, not `session` (JRN-8).
12. CLI searches never counted toward the session-start total (JRN-8).
13. Hugging Face cache variable order and partial downloads (DOC-3).
14. `--` stripped a leading `--` from queries; doctor misread hook commands with a quote in the path (CLI-2, DOC-6).
15. CI had no Python version set (TST-7).

A second review round (a fresh Opus 5.5 agent) confirmed 13 fixes and found one blocker and five smaller defects, all fixed with tests in `SecondRound`:

16. `purge --journal` deleted a journal that was only locked, not corrupt (UPG-4).
17. A JSON number such as `1e400` was rewritten as `Infinity`, which strict parsers reject (now refused, with duplicate keys).
18. An unreadable config, or a folder or broken link in its place, raised a traceback instead of an error row.
19. JRN-3 and JRN-5 contradicted each other about dropped rows (reworded).
20. A TOML `command = "x" # note` line made the update refuse; the check now relies on re-parsing the result.
21. Index detection walked whole trees; it now looks at the depths semble uses.
22. The MCP `purge` could wait behind a long search; it now gives up after ten seconds with a clear message.

Not changed, by design: a config that is a self-referencing symbolic link is refused (as a broken link); `--remove` leaves `{}` in a file that setup created.
