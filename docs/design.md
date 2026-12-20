# Design and measurements

Built 2026-12-12. Measured on a 2019 Intel MacBook Pro (8 cores, no GPU used).

The held-out and tuning eval results are saved in `bench/results/`. The comparison figures below were noted during tuning and their raw results were not saved; the scripts in `bench/` rerun them.

## Choosing the model

Published benchmarks and licences gave the shortlist. Each re-ranker was then tested on 50 tuning questions, on the same candidate passages (up to 60 per question).

| Setup | Top 1 | Top 3 | Top 5 |
|-|-|-|-|
| Semble's own ranking, no re-ranker | 19 | 29 | 34 |
| ms-marco-MiniLM-L6 (23 MB) | 27 | 37 | 41 |
| hs-rerank-1 (160 MB) | 36 | 42 | 45 |
| **ettin-reranker-32m (128 MB)** | 36 | 44 | 46 |

With a wider pool of candidates, the 32M model reached 48 in the top 5 and the 150M version 49, at 3.9 and 26 seconds a question. Using the 150M model for only the second look gave no better top 5 than the 32M model, so the small one stayed.

Not tested: embedding every passage with a transformer such as EmbeddingGemma 2 or Qwen3-Embedding. At the speed measured here, the 180,000 passages of the largest test folder would take hours to index on this machine.

## What changed along the way

| Design | Questions it had not seen | Top 5 |
|-|-|-|
| First design | `tune2` (then the held-out set) | 37 of 50 (74%) |
| Final design | `holdout` (written afterwards) | 49 of 50 (98%) |

The first design scored 96% on the questions it was tuned on and 74% on new ones. The misses had three causes:

1. **Lost text.** Semble 0.9.1 drops text that its parser leaves outside every syntax node: 55% of Git's AsciiDoc documentation and up to 25% of some YAML files. It also skips files with unknown or no extension. Both are fixed here, and `tests/test_search.py` checks that no text is lost.
2. **Crowding.** In a folder of 180,000 passages, code pushed the right docs page out of the candidates. Docs, source and secondary files (tests, examples, vendored and generated code) are now ranked apart.
3. **Vocabulary.** Some questions share no words with the answer, such as "stamp each file with its content hash" for Git's `ident` attribute. The agent making the call usually knows the likely terms, so the tool takes them as `wordings`. With them, the right passage was among the candidates for all 100 tuning questions (96 without), and letting the re-ranker read them raised top 5 from 92 to 97.

That set was then used for tuning, and new questions were written for the final score.

## How the held-out set was made

1. A Claude agent wrote 50 questions and marked every passage that answers each. It was told not to look at the tool. 46 questions avoid the passage's wording.
2. A second agent checked each label and looked for other valid answers. It added one answer to each of two questions (`"added": true`).
3. A third agent (Claude Sonnet) wrote the `wordings` from the questions alone, with no access to the files.
4. The labels, wordings and design were committed before the set was scored, and it was scored once.

| Held-out result | Top 1 | Top 3 | Top 5 | Top 10 |
|-|-|-|-|-|
| With wordings | 41 | 48 | 49 | 50 |
| Question alone | 40 | 44 | 45 | 47 |

On the 28 questions about folders, plain Semble found 15 in the top 5; this tool found 27. Plain Semble had no wordings, and its passages of 100 lines or more were not counted.

The one miss, `caddy-24`, was ranked seventh.

After scoring, indexing was moved to several processes. It produces identical passages, which was checked on two folders.

## What the score does and does not show

- 49 of 50 has a 95% range of 90-100%. Telling 98% from 95% reliably would take several hundred questions.
- The final test uses the same folders and files as `tune2`, with new questions. Other projects may score differently.
- Claude models wrote both the questions and the wordings. Real questions may be vaguer.
- The wordings come from a model that knows public projects such as SQLite. On private code its guesses will be weaker, and the question-alone score of 90% is the safer expectation.
- A result counts when it overlaps an answer passage. The longest result was 82 lines.

## Settings

All in `src/t3_semantic_search/engine.py`. Semble is pinned to 0.9.1 because `chunks.py` and `files.py` replace parts of it; rerun the tests and evals before changing that version.
