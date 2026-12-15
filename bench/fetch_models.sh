#!/usr/bin/env bash
# Download the compared re-rankers (about 1.3 GB) to ~/.cache/t3-semantic-search/models
set -euo pipefail
models="${T3_SEMANTIC_SEARCH_CACHE:-$HOME/.cache/t3-semantic-search}/models"
get() { # folder, Hugging Face repo, files...
  local folder="$models/$1" repo="$2"; shift 2; mkdir -p "$folder"
  for file in "$@"; do
    local out="${file#onnx/}"; out="$folder/${out/\/model.safetensors/.safetensors}"
    [ -s "$out" ] || { curl -fsSL -o "$out.part" "https://huggingface.co/$repo/resolve/main/$file" && mv "$out.part" "$out"; }
  done
}
head=(2_Dense/model.safetensors 3_LayerNorm/model.safetensors 4_Dense/model.safetensors)
get mm cross-encoder/ms-marco-MiniLM-L6-v2 onnx/model_quint8_avx2.onnx tokenizer.json
get hs hindsight-ai/hs-rerank-1 onnx/model.onnx tokenizer.json
get e32 cross-encoder/ettin-reranker-32m-v1 onnx/model.onnx onnx/model_quint8_avx2.onnx tokenizer.json "${head[@]}"
get e150 cross-encoder/ettin-reranker-150m-v1 onnx/model_quint8_avx2.onnx tokenizer.json "${head[@]}"
echo "models in $models"
