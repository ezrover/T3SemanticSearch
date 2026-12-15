# How it works

## 1. Cut files into passages

Files are cut into passages of about 750 characters along code and paragraph boundaries, and no passage is longer than 1,500 characters. Text that the parser leaves outside every node is kept.

## 2. Pick candidates

A keyword index and an embedding index each take up to 100 passages for the question, and again for the wordings. The two rankings are merged by reciprocal rank. In folders, documentation, source and secondary files (tests, examples, vendored and generated code) are ranked separately, with secondary files given a third of the depth. Each folder, individual file or pasted text contributes up to 150 candidates.

## 3. Re-rank

[ettin-reranker-32m](https://huggingface.co/cross-encoder/ettin-reranker-32m-v1), pinned to one revision and run on the CPU with ONNX Runtime, reads the question next to each candidate. The best 15 (or `top_k`, if larger) are scored again with 300 characters on either side, and the two scores are averaged.

## 4. Return passages

The engine joins adjacent passages in source order up to 2,500 characters. If that leaves fewer than `top_k` results, it scores more candidates until it fills the request or runs out.

## Indexes

The engine saves folder indexes on disk. Each search reads eligible files to compare their contents with the saved fingerprints. Only changed files need new embeddings. Indexes contain the text of your files. The first two stages build on [semble](https://github.com/MinishLab/semble) (MIT), pinned to 0.9.1. The re-ranker is Apache-2.0.
