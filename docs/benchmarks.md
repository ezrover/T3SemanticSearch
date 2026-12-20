# Run the benchmarks on your computer

This kit answers one question: on your hardware, does a larger or quantized re-ranker, or a GPU, find more answers or answer sooner? It changes nothing in the search code.

## What you need

- [uv](https://docs.astral.sh/uv/getting-started/installation/) and `git`
- About 1.5 GB of disk and 3 GB of free memory
- Time: on a fast laptop CPU, one run of the 32M model takes about 10 minutes and one run of the 150M model about an hour

## Run it

```sh
git clone https://github.com/ezrover/T3SemanticSearch && cd T3SemanticSearch
uv sync
uv run python evals/fetch.py        # test files, 245 MB unpacked
uv run python evals/local/bench.py --label my-pc
uv run python evals/local/bench.py --label my-pc --int8
# without --int8 the full-precision file is measured, whatever your processor
uv run python evals/local/bench.py --label my-pc --model 150m
```

Each run scores the 100 tuning questions (`tune1`, `tune2`). Name `--label` after the hardware, for example `m3-max-64gb`, and never after yourself or your computer.

If `fetch.py` stops with `CERTIFICATE_VERIFY_FAILED` on Windows, let Python use the Windows certificate store:

```powershell
uv run --with truststore python -c "import truststore,runpy;truststore.inject_into_ssl();runpy.run_path('evals/fetch.py',run_name='__main__')"
```

## Try a GPU

A GPU needs a different ONNX Runtime package, so give it its own environment. Run the script with that environment's Python directly: `uv run` would put the CPU package back.

Windows with any GPU (DirectML):

```powershell
$env:UV_PROJECT_ENVIRONMENT = ".venv-gpu"; uv sync; Remove-Item Env:UV_PROJECT_ENVIRONMENT
uv pip uninstall --python .venv-gpu onnxruntime
uv pip install --python .venv-gpu onnxruntime-directml
.venv-gpu\Scripts\python evals/local/bench.py --label my-pc --provider dml
.venv-gpu\Scripts\python evals/local/bench.py --label my-pc --provider dml --model 150m
```

NVIDIA on Linux or Windows: the same steps with `onnxruntime-gpu` and `--provider cuda` (on Linux the Python is `.venv-gpu/bin/python`). Apple silicon needs no second environment: `uv run python evals/local/bench.py --provider coreml`.

We tested `dml` only. Check the `providers` line in the result file: if your provider is missing, the run used the CPU.

## Analyse your results

```sh
uv run python evals/local/compare.py
```

prints every saved run, ours included.

- **Top 1** is the best measure here. Top 5 is already 97 or more out of 100 for every setup, so it cannot separate them.
- **Median search s** is what an agent waits. **Re-rank total s** isolates the model.
- Compare times only between runs on your own computer, and close other heavy programs first.

Each filename includes a short hash of the ONNX file path. Repeated runs get a numeric suffix to preserve earlier results. To compare two runs, substitute the paths printed after `Saved`.

```sh
uv run python evals/local/compare.py first-run.json second-run.json
```

The p-value is from an exact McNemar test. With 50 questions, a gap of two or three is usually noise.

## Check the winner once on the holdout

Pick a setup on `tune1` and `tune2` only. Then run it, and the default, once on the 50 questions you have not looked at:

```sh
uv run python evals/local/bench.py --label my-pc --sets holdout
uv run python evals/local/bench.py --label my-pc --sets holdout --model 150m
```

If you go back and change the setup after seeing these, the holdout no longer tells you anything.

## Our results

One computer: Ryzen 9 7940HS, Radeon 780M, 64 GB, Windows 11, ONNX Runtime 1.32.0 (CPU) and 1.24.4 (DirectML). The raw files are in [results](https://github.com/ezrover/T3SemanticSearch/tree/main/evals/local/results). On the 50 holdout questions:

| Setup | Top 1 | Top 5 | Median search |
|---|---|---|---|
| 32M, CPU full precision | 41 | 49 | 6.0 s |
| 32M, CPU int8 (now the default here) | 41 | 49 | 4.1 s |
| 150M, DirectML | 45 | 50 | 17.4 s |

The int8 file was about a third faster with the same top 1 and top 5. The 150M model was more accurate and about three times slower; on the CPU alone it took 38 s a search. The NPU in this chip (XDNA1) was not tried.

## Share your results

Open a pull request that adds your `evals/local/results/<label>/` folder. The files hold your CPU, GPU, RAM size, operating system, question ids and scores, and no user or computer name. Read them before you send them. Turn on the privacy check first:

```sh
node scripts/privacy/privacy-gate.mjs --install-hooks
```
