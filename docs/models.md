# Models and hardware

## The short answer

Search uses two small models on your computer: semble's embedding index to find candidates, ([blink-code-16M](https://huggingface.co/minishlab/blink-code-16M-int8) and [shimmer](https://huggingface.co/minishlab/shimmer), MIT) and **ettin-reranker-32m** (Apache-2.0) to put them in order. They run on the CPU, need no GPU and no API key. On processors with AVX-512 VNNI, the re-ranker uses its int8 file; set `T3_SEMANTIC_SEARCH_ONNX=onnx/model.onnx` to turn that off.

## The machine we had

A 2019 MacBook Pro with an Intel Core i9-9980HK (x86_64, 8 cores), busy with other work during every measurement. The GPU was not used. On Intel Macs, ONNX Runtime has to stay below version 1.24, and the install handles that.

## Re-rankers we compared

50 tuning questions on the same candidates (up to 60 each). The numbers are questions answered within the first 1, 3 and 5 results.

| Setup | Top 1 | Top 3 | Top 5 |
|---|---|---|---|
| Semble's own ranking, no re-ranker | 19 | 29 | 34 |
| ms-marco-MiniLM-L6 (23 MB) | 27 | 37 | 41 |
| hs-rerank-1 (160 MB) | 36 | 42 | 45 |
| **ettin-reranker-32m (128 MB)** | **36** | **44** | **46** |

With more candidates, ettin 32M put 48 in the top 5 and the 150M version 49, at 3.9 and 26 seconds a question. One more answer was not worth almost seven times the wait, so the 32M model is the default.

**Not tested:** embedding every passage with a transformer such as EmbeddingGemma 2 or Qwen3-Embedding. On this machine the 180,000 passages of the largest test folder would have taken hours to index.

These comparison figures come from our tuning runs. Their raw results were not saved; the scripts in [bench](development.html) rerun them.

## On a stronger machine

Measured on a Ryzen 9 7940HS with a Radeon 780M and 64 GB, on the 50 holdout questions:

| Setup | Top 1 | Top 5 | Median search |
|---|---|---|---|
| ettin 32M, CPU full precision | 41 | 49 | 6.0 s |
| **ettin 32M, CPU int8** (default on this processor) | 41 | 49 | 4.1 s |
| ettin 150M, GPU (DirectML) | 45 | 50 | 17.4 s |

The int8 file is the cheap speed-up, though it put 46 answers in the top 3 against 48. The 150M model finds the answer first more often and is about three times slower.

[Run the same benchmarks on your computer](benchmarks.html). No code changes are needed. To adopt a result, change the code as below.

On this machine ONNX Runtime with DirectML used the GPU, and re-ranking with the 32M model was about 30% faster than on the CPU at full precision. The NPU (XDNA1) was not used.

A transformer embedding for the first stage is still untested.

### Try the larger re-ranker

In `src/t3_semantic_search/rerank.py`, set `MODEL` to `cross-encoder/ettin-reranker-150m-v1` and `REVISION` to the commit shown on its [Hugging Face page](https://huggingface.co/cross-encoder/ettin-reranker-150m-v1/tree/main). Then install your copy and compare:

```sh
git clone https://github.com/ezrover/T3SemanticSearch && cd T3SemanticSearch
uv sync
python3 evals/fetch.py                          # test files, 245 MB unpacked
# edit rerank.py, then:
uv run python evals/run.py tune1 tune2 --min 0
uv tool install --force .
```

The larger model ships its files under the same names, including the int8 ones.

### Try a GPU

In the same file, change `providers=["CPUExecutionProvider"]`, for example to `["CUDAExecutionProvider", "CPUExecutionProvider"]` with the `onnxruntime-gpu` package in place of `onnxruntime` on NVIDIA (change it in `pyproject.toml`, then reinstall), or `CoreMLExecutionProvider` first on a Mac.

Compare changes on the tuning sets (`tune1`, `tune2`) and keep `holdout` for a final check.
