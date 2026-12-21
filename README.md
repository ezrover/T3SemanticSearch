# T3SemanticSearch

Ask a question in plain words and get the passages that answer it, with file paths and line numbers. It searches folders, single files (tested up to 9 MB) and pasted text, and it runs on your own machine: nothing is uploaded and there is no API key.

It is an MCP server, so every agent in T3 Code can use it: Claude, Codex, Gemini Antigravity and the others. There is also a command line.

```
$ t3-semantic-search "why do remote islands have no native frogs" origin-of-species.txt -k 1 \
    -w "batrachians absent" -w "oceanic islands"
/Users/you/books/origin-of-species.txt:11745-11767  (score 10.45)
 ...
 11752  With respect to the absence of whole orders on
 11753  oceanic islands, Bory St. Vincent long ago remarked that Batrachians
 11754  (frogs, toads, newts) have never been found on any of the many islands
 ...
```

**Documentation site** (live once the repository is public): https://ezrover.github.io/T3SemanticSearch/

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and access to this repository on GitHub.

1. Install the program:

   ```
   uv tool install git+https://github.com/ezrover/T3SemanticSearch
   ```

2. Check that it works. The first run downloads the models (about 150 MB):

   ```
   echo "The committee meets on Tuesdays." | t3-semantic-search "when does the group get together" -
   ```

3. Add it to T3 Code. Run `which t3-semantic-search` to get the full path, then either:

   - ask an agent in a Full access thread: *"Add an MCP server named semantic-search with the command `<full path>` and the argument `--mcp`"*, or
   - add it yourself where T3 Code lists its MCP servers in Settings, with the same name, command and argument.

4. Start a new thread. Threads that were already open do not see the new tool.

To use it outside T3 Code:

```
claude mcp add -s user semantic-search -- "$(which t3-semantic-search)" --mcp
codex mcp add semantic-search -- "$(which t3-semantic-search)" --mcp
t3-semantic-search setup --agents antigravity
```

Update with `uv tool upgrade t3-semantic-search`. Remove with `uv tool uninstall t3-semantic-search`, then delete `~/.cache/t3-semantic-search` (the indexes). The downloaded models are kept by Hugging Face in `~/.cache/huggingface/hub`: delete the folders `models--cross-encoder--ettin-reranker-32m-v1`, `models--minishlab--blink-code-16M-int8` and `models--minishlab--shimmer` if nothing else uses them.

## Use it in T3 Code

Ask as you normally would. Agents pick the tool when they do not know the exact wording. To make sure, name it:

- "Use semantic search to find where we refresh expired tokens."
- "Semantic search this log for the first sign of the disk filling up: /var/log/app.log"
- "Find the part of this 300-page spec that covers lock recovery."

Use grep when you know the exact text or need every occurrence. Semantic search returns the closest passages, so it always returns something, even when the answer is not there.

### The tool: `semantic_search`

| Input | Meaning |
|-|-|
| `query` | The question, in plain words |
| `wordings` | 2-4 phrases the passage itself probably uses. Agents fill this in; it matters (see Accuracy) |
| `paths` | Absolute paths of folders or files |
| `text` | Text to search, on its own or together with `paths` |
| `top_k` | Number of passages, 1-20 (default 5) |
| `content` | `all` (default), `code`, `docs` or `config`, for folders |

### The command line

```
t3-semantic-search "question" [folder or file ...] [-w "likely phrase"] [-k 10] [--content docs] [--json]
some-command | t3-semantic-search "question" -
```

With no path it searches the current folder. If you pass `-` alone and the pipe is empty, the command exits with an error.

## Set up, hooks and health checks

```
t3-semantic-search setup --dry-run   # register the server in each agent's config; shows the plan first
t3-semantic-search setup --hooks --agents claude-code,codex,antigravity   # or --hooks-only where the server is already provided
t3-semantic-search doctor            # checks the install; each failing row names its fix
t3-semantic-search history           # earlier searches and where the best passage was
t3-semantic-search stats | upgrade | purge --indexes
```

`setup` supports Claude Code, Codex, Gemini Antigravity, Gemini CLI, Qwen Code, Kiro, OpenCode, VS Code and Copilot CLI. It saves the original of every file it edits, restores them if a write fails and leaves other servers alone. The Claude Code, Codex and Gemini Antigravity hooks refuse a whole-file read (or `cat`) of a large text file and point to `semantic_search`; on any error it allows the call. A local journal of searches (locations only, never passage text) lets an agent reopen a result with the `search_history` tool; `T3_SEMANTIC_SEARCH_JOURNAL=0` turns it off. [Details](docs/operations.md). The requirements are in [SPEC.md](SPEC.md).

## Accuracy

A search counts as correct when a passage that answers the question is among the 5 results.

| 50 held-out questions | Top 1 | Top 3 | Top 5 | Top 10 |
|-|-|-|-|-|
| With wordings, as agents call it | 82% | 96% | **98%** (49 of 50) | 100% |
| Question alone | 80% | 88% | 90% (45 of 50) | 94% |

- The 95% range for 49 of 50 is 90-100%, so 98% is the measured score, not a guarantee.
- The questions cover a 9,500-file TypeScript repo, a Go server, Git's documentation, SQLite's 9 MB source file, a book, a 1.5 MB specification and two pasted texts. 46 of the 50 avoid the wording of the passage.
- They were written by Claude agents that had not seen the tool. A second agent checked the labels, a third wrote the wordings from the questions alone, and the set was scored once, after the design was fixed.
- Your own files may score lower, above all where the vocabulary is private to your team.

[docs/design.md](docs/design.md) has the full measurements, including the first design, which scored 74% on questions it had not seen.

### Run the evals

```
git clone https://github.com/ezrover/T3SemanticSearch && cd T3SemanticSearch
uv sync
python3 evals/fetch.py            # downloads the test files (245 MB unpacked) to ~/.cache
uv run python evals/run.py        # 50 held-out questions, about 10 minutes; fails below 98%
uv run python tests/test_search.py
uv run python tests/test_mcp_ops.py
python3 tests/test_ops.py        # setup, hooks, doctor, journal; no models
```

`evals/run.py tune1 tune2` scores the 100 questions used for tuning, and `--no-wordings` shows the score for the question alone.

## Models and hardware

The defaults were chosen on a 2019 Intel MacBook Pro with no GPU. [Models compared, why these, and what to try on a stronger machine](docs/models.md).

To repeat the re-ranker tests on your own computer and share the results, follow [the benchmark kit](evals/local/README.md).

## Speed and limits

- **First search of a folder** builds an index: about 5 seconds for 1,000 files and 50 seconds for 9,500 files on a busy 2019 Intel MacBook Pro. If a call takes longer than 45 seconds, the tool asks the agent to call again and carries on in the background. Later searches read each eligible file to check its contents and re-index only changed files.
- **Each search** took 5 to 13 seconds on that machine, always with other heavy work running. It has not been timed on an idle or newer machine.
- **Skipped in folders:** anything in `.gitignore`, dependency and build folders, binary files, and data files such as JSON, CSV and SVG. Pass such a text file by its own path to search it.
- **Size limit:** 50 MB per file. Set `T3_SEMANTIC_SEARCH_MAX_FILE_BYTES` to change it. PDF and Word files must be converted to text first.
- **Language:** tested in English only.
- **Storage:** indexes contain the text of your files and stay in `~/.cache/t3-semantic-search`. Set `T3_SEMANTIC_SEARCH_CACHE` to move it, and delete the folder to clear it.

## How it works

1. Files are cut into passages of about 750 characters along code and paragraph boundaries.
2. Two fast indexes, one for keywords and one for meaning, pick up to 150 candidates per folder, individual file or pasted text. Docs, source code and tests are ranked separately, so a large code folder cannot hide the one page with the answer.
3. A small model ([ettin-reranker-32m](https://huggingface.co/cross-encoder/ettin-reranker-32m-v1), 32 million parameters) reads the question next to each candidate and scores it. It scores the best 15 again with surrounding text, or more if needed to fill the requested results.

Steps 1 and 2 build on [semble](https://github.com/MinishLab/semble) (MIT). The re-ranker is Apache-2.0.

## Layout

- `src/t3_semantic_search/`: the search engine, MCP server and command line
- `.agents/skills/`: agent skills (symlinked from `.claude/skills` for Claude Code; auto-discovered by Gemini Antigravity and Codex)
- `AGENTS.md` / `CLAUDE.md`: repository rules for coding agents
- `evals/`: the questions, the test file list and the scorer
- `tests/`: behaviour tests (`test_search.py`, `test_mcp_ops.py` need the full install; `test_ops.py` needs only Python)
- `bench/`: the [scripts](bench/README.md) and saved results behind the design choices
- `docs/design.md`: design and measurements
- `docs/`: the documentation site; after editing `docs/_src/`, this file, `docs/design.md` or `bench/README.md`, run `python3 docs/_src/build.py` (needs pandoc)

## Security checks

A privacy and secret gate blocks keys, tokens, private keys, personal email addresses, home-folder paths, private IP addresses, real IDs and private repository names. Turn it on once in every clone (needs Node 22 or newer):

```sh
node scripts/privacy/privacy-gate.mjs --install-hooks
```

It then checks every commit, commit message and push. `node scripts/privacy/privacy-gate.mjs --repo` scans the files and history at any time. GitHub Actions runs the same scan, plus [gitleaks](https://github.com/gitleaks/gitleaks), on every push and pull request, so a skipped hook is still caught. Allowed addresses and repositories are listed in `.privacy-gate.json`.

## License

Copyright © 2026 [HMI2.com](https://HMI2.com).

[MIT](LICENSE). It builds on [semble](https://github.com/MinishLab/semble) (MIT) and downloads [ettin-reranker-32m](https://huggingface.co/cross-encoder/ettin-reranker-32m-v1) (Apache-2.0), [blink-code-16M](https://huggingface.co/minishlab/blink-code-16M-int8) and [shimmer](https://huggingface.co/minishlab/shimmer) (MIT), which keep their own licenses. See [third-party notices](THIRD_PARTY_NOTICES.md).
