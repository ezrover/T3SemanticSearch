# Accuracy and speed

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

[docs/design.md](design.html) has the full measurements, including the first design, which scored 74% on questions it had not seen.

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

## Speed and limits

- **First search of a folder** builds an index: about 5 seconds for 1,000 files and 50 seconds for 9,500 files on a busy 2019 Intel MacBook Pro. If a call takes longer than 45 seconds, the tool asks the agent to call again and carries on in the background. Later searches read each eligible file to check its contents and re-index only changed files.
- **Each search** took 5 to 13 seconds on that machine, always with other heavy work running. It has not been timed on an idle or newer machine.
- **Skipped in folders:** anything in `.gitignore`, dependency and build folders, binary files, and data files such as JSON, CSV and SVG. Pass such a text file by its own path to search it.
- **Size limit:** 50 MB per file. Set `T3_SEMANTIC_SEARCH_MAX_FILE_BYTES` to change it. PDF and Word files must be converted to text first.
- **Language:** tested in English only.
- **Storage:** indexes contain the text of your files and stay in `~/.cache/t3-semantic-search`. Set `T3_SEMANTIC_SEARCH_CACHE` to move it, and delete the folder to clear it.
