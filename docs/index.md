# T3SemanticSearch

Ask a question in plain words and get the passages that answer it, with file paths and line numbers. It searches folders, single files and pasted text on your own machine. Nothing is uploaded and there is no API key.

[Install](install.html){.button} [View on GitHub](https://github.com/ezrover/T3SemanticSearch){.button .secondary}

## What is it for?

Use it when you know what you mean but not the words the file uses: "where do we refresh expired tokens" or "what does this spec say about lock recovery". Use grep when you know the exact text or need every occurrence.

## Which agents can use it?

It is an MCP server, so agents in T3 Code (Claude, Codex, Gemini Antigravity and others) can call it, as can Claude Code, Codex and Gemini Antigravity on their own. There is also a command line.

## How accurate is it?

On 50 held-out questions, a passage that answers the question was among the first 5 results 98% of the time when the agent supplied likely wordings, and 90% with the question alone. See [accuracy and limits](accuracy.html).
