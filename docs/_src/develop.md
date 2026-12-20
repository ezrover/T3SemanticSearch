## Set up and test

```sh
git clone https://github.com/ezrover/T3SemanticSearch && cd T3SemanticSearch
uv sync
uv run python tests/test_search.py
```

Most tests use a stand-in re-ranker. The stdio test loads the real model and downloads it on first use. Run `node --test tests/privacy.test.mjs` for the Git privacy checks.

## Run the evals

```sh
python3 evals/fetch.py       # downloads the test files (245 MB unpacked)
uv run python evals/run.py   # 50 held-out questions, about 10 minutes; fails below 98%
```

`evals/run.py tune1 tune2` scores the tuning questions, `--no-wordings` scores the question alone, and `--out FILE` saves each result. Rerun the tests and evals before changing the semble version.

## Rebuild this site

The site in `docs/` is generated from `docs/_src/`, `README.md`, `docs/design.md` and `bench/README.md`. With [pandoc](https://pandoc.org/installing.html) installed:

```sh
python3 docs/_src/build.py
```

## Model comparisons
