# Troubleshooting

| What you see | What to do |
|---|---|
| `t3-semantic-search: command not found` | Run `uv tool update-shell`, then open a new terminal. |
| The agent has no `semantic_search` tool | Start a new thread. Check that the MCP entry uses the full path and the argument `--mcp`. |
| "Search is still running in the background" | Repeat the call with the same arguments to collect the result. |
| "... is relative; pass an absolute path" | Give the tool full paths. |
| "... is larger than 50,000,000 bytes" | Raise `T3_SEMANTIC_SEARCH_MAX_FILE_BYTES`. |
| "... is a binary file" | Convert PDF and Word files to text first. |
| A JSON or CSV file is not found in a folder search | Data files are skipped in folders. Pass the file by its own path. |
| A file is missing from results | Files ignored by `.gitignore` and dependency folders are skipped. |
| Results look stale or wrong | Delete `~/.cache/t3-semantic-search` and search again. The models are cached separately and stay. |
