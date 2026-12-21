# Install and set up

## Requirements

- [uv](https://docs.astral.sh/uv/getting-started/installation/). It installs a suitable Python (3.11 to 3.13) if needed.
- Access to the [GitHub repository](https://github.com/ezrover/T3SemanticSearch).
- About 150 MB for the models, downloaded on first use.

## 1. Install the program

```sh
uv tool install git+https://github.com/ezrover/T3SemanticSearch
```

With SSH keys set up for GitHub you can use `git+ssh://git@github.com/ezrover/T3SemanticSearch` instead.

## 2. Check that it works

```sh
echo "The committee meets on Tuesdays." | t3-semantic-search "when does the group get together" -
```

The first run downloads the models. You should see the sentence you piped in, labelled `text:1-1` with a score.

## 3. Add it to T3 Code

Get the full path of the program:

```sh
which t3-semantic-search
```

Then use one of these:

- Ask an agent in a Full access thread: "Add an MCP server named semantic-search with the command `<full path>` and the argument `--mcp`".
- Add it yourself where T3 Code lists MCP servers in Settings, with the same name, command and argument.

Start a new thread afterwards. Threads that were already open do not see the new tool.

## Use it without T3 Code

```sh
claude mcp add -s user semantic-search -- "$(which t3-semantic-search)" --mcp
codex mcp add semantic-search -- "$(which t3-semantic-search)" --mcp
t3-semantic-search setup --agents antigravity
```

## Update

```sh
uv tool upgrade t3-semantic-search
```

## Remove

```sh
uv tool uninstall t3-semantic-search
rm -rf ~/.cache/t3-semantic-search
```

The downloaded models are kept by Hugging Face in `~/.cache/huggingface/hub`: delete the folders `models--cross-encoder--ettin-reranker-32m-v1`, `models--minishlab--blink-code-16M-int8` and `models--minishlab--shimmer` if nothing else uses them.

Also remove the MCP server entry from T3 Code or your agent.
