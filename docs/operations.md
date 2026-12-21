# Setup, hooks and health checks

## Set up your agents

`setup` adds the MCP server to the config file of each agent it finds, so you do not edit them by hand.

```sh
t3-semantic-search setup --dry-run     # show the plan, change nothing
t3-semantic-search setup               # apply it
t3-semantic-search setup --remove      # take it out again, hooks included
```

Supported agents: Claude Code, Codex, Gemini Antigravity, Gemini CLI, Qwen Code, Kiro, OpenCode, VS Code (Copilot) and Copilot CLI. Pick some with `--agents claude-code,codex,antigravity`.

- It shows a plan first, and saves the original of every file it changes under `~/.cache/t3-semantic-search/backups`.
- If a write fails, the files already written are put back.
- A config file it cannot parse is left alone and reported; the other agents are still set up, and the command exits with 1.
- If a file changes between the plan and the write, it is not overwritten: run setup again.
- Other servers and settings in the file are kept, and so are extra keys you added to this server's own entry. Running it twice changes nothing. JSON files keep their line endings, indent style and final newline, so `--remove` restores them; a symbolic link stays a link.
- Restart the agent afterwards. Sessions that are already open do not see the new tool.

## Hooks (Claude Code, Codex and Gemini Antigravity)

```sh
t3-semantic-search setup --hooks --agents claude-code,codex,antigravity      # also registers the MCP server
t3-semantic-search setup --hooks-only --agents claude-code,codex,antigravity # hooks only, for agents that already get the server (T3 Code)
```

Hooks go into `~/.claude/settings.json`, `~/.codex/hooks.json` and `~/.gemini/config/hooks.json`, next to any hooks you already have. Codex asks you to trust a new hook the first time.

- **Before a file read:** a whole-file `Read` (or Antigravity `read_file` / `view_file`) of a text file over 256 KB, or a shell command that is exactly `cat <that file>` (no flags, pipes or redirects), is refused with a message that names `semantic_search`. A ranged read (`offset`/`limit` or `StartLine`/`EndLine`/`ByteOffset`), and any other command, always goes through. The hook does nothing unless this server is registered in Claude Code, T3 Code, Codex or Gemini Antigravity. Change the limit with `T3_SEMANTIC_SEARCH_HOOK_BYTES`.
- **At session start:** one line that tells the agent the tool exists and, when you searched this project before, how many earlier searches there are.

A hook never blocks the agent because of its own problem: on any error it allows the call and writes one line to `hook-errors.log` in the cache folder. Turn all hooks off with `T3_SEMANTIC_SEARCH_HOOKS=0`. Other agents are not supported yet.

## Check the install

```sh
t3-semantic-search doctor          # a table; each failing row names its fix
t3-semantic-search doctor --json
```

It checks the Python version, the packages, the downloaded models, the cache folder, each agent's registration, the hooks and the journal. A journal that another process is using is a warning, not a failure. The exit code is 1 when a check fails. Agents can call the `doctor` tool.

## Earlier searches

Each search is noted in `journal.db` in the cache folder: the time, the question, your wordings, the folders, how long it took and where the best passage was (`path:start-end`). The text of passages is never stored. Entries older than 90 days are deleted.

```sh
t3-semantic-search history          # the latest session; -n 20 for more, --all for every session
t3-semantic-search stats
```

An agent can call `search_history` to reopen a passage it found earlier without searching again. Turn the journal off with `T3_SEMANTIC_SEARCH_JOURNAL=0`.

## Upgrade and clean up

```sh
t3-semantic-search upgrade                 # uv tool upgrade, then doctor
t3-semantic-search purge --indexes         # saved indexes; the next search rebuilds them
t3-semantic-search purge --journal
t3-semantic-search purge --all
```

`purge` lists what it will delete and asks first (`--yes` skips the question). It only touches index folders and the journal inside the cache folder; the journal is emptied in place. The `purge` tool for agents can only delete saved indexes, and only when `confirm` is true.
