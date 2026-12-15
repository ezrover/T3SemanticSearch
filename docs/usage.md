# Using semantic search

## Ask from an agent

Ask as you normally would. Agents pick the tool when they do not know the exact wording. To make sure, name it:

- "Use semantic search to find where we refresh expired tokens."
- "Semantic search this log for the first sign of the disk filling up: /var/log/app.log"
- "Find the part of this 300-page spec that covers lock recovery."

The tool always returns its closest passages, even when the answer is not there. Read the lines before relying on them. If none fit, ask again with other words.

## Use the command line

Search a folder:

```sh
t3-semantic-search "where are uploads size-limited" ~/code/my-app
```

Search one file, ask for more results and add likely wordings:

```sh
t3-semantic-search "why do remote islands have no native frogs" book.txt -k 10 -w "batrachians absent" -w "oceanic islands"
```

Search the output of another command:

```sh
git log -p | t3-semantic-search "when did we change the retry limit" -
```

Search only documentation and print JSON:

```sh
t3-semantic-search "how to configure logging" . --content docs --json
```

With no path, it searches the current folder.

## Write good questions

- Ask one specific question per search. Between 6 and 25 words works best.
- Add 2 to 4 wordings (`-w`) that the passage itself probably uses: technical terms, synonyms, identifiers or headings.
- Narrow the folder when you can. It is faster and more precise.
