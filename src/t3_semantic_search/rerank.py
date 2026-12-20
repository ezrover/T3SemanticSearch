"""Cross-encoder that reads the query and a passage together and scores the match."""
from __future__ import annotations

import os

import numpy as np

MODEL = "cross-encoder/ettin-reranker-32m-v1"
REVISION = "b33e5ceb5110773ea9cf5e00c9bedc83a8c2afdd"
MAX_TOKENS = 512
BATCH = 16


def has_vnni() -> bool:
    try:
        from numpy._core._multiarray_umath import __cpu_features__ as features
    except ImportError:  # numpy 1.x
        from numpy.core._multiarray_umath import __cpu_features__ as features
    return bool(features.get("AVX512VNNI") or features.get("AVX512_CLX"))


def onnx_file() -> str:
    """The int8 file where it was measured (AVX-512 VNNI): about a third faster, same top 1 and top 5."""
    chosen = os.environ.get("T3_SEMANTIC_SEARCH_ONNX")
    return chosen or ("onnx/model_qint8_avx512_vnni.onnx" if has_vnni() else "onnx/model.onnx")


class Reranker:
    """Runs the ONNX encoder, then the scoring head that the published ONNX file leaves out."""

    def __init__(self, threads: int = 0):
        import onnxruntime
        from huggingface_hub import hf_hub_download
        from safetensors.numpy import load_file
        from tokenizers import Tokenizer

        def get(name: str) -> str:
            try:  # no network once downloaded
                return hf_hub_download(MODEL, name, revision=REVISION, local_files_only=True)
            except FileNotFoundError:
                return hf_hub_download(MODEL, name, revision=REVISION)

        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3
        options.intra_op_num_threads = threads
        self.session = onnxruntime.InferenceSession(
            get(onnx_file()), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(get("tokenizer.json"))
        self.tokenizer.enable_truncation(MAX_TOKENS)
        self.tokenizer.enable_padding()
        self.dense, self.norm, self.out = (load_file(get(f"{part}/model.safetensors"))
                                           for part in ("2_Dense", "3_LayerNorm", "4_Dense"))

    def _head(self, hidden: np.ndarray) -> np.ndarray:
        from scipy.special import erf

        x = hidden[:, 0] @ self.dense["linear.weight"].T
        x = x * 0.5 * (1 + erf(x / np.sqrt(2)))  # GELU
        x = (x - x.mean(-1, keepdims=True)) / np.sqrt(x.var(-1, keepdims=True) + 1e-5)
        x = x * self.norm["norm.weight"] + self.norm["norm.bias"]
        return (x @ self.out["linear.weight"].T + self.out["linear.bias"])[:, 0]

    def score(self, query: str, passages: list[str]) -> np.ndarray:
        """Return one score per passage; higher is a better match."""
        scores = np.empty(len(passages), dtype=np.float32)
        order = sorted(range(len(passages)), key=lambda i: len(passages[i]))  # similar lengths need less padding
        for start in range(0, len(order), BATCH):
            rows = order[start:start + BATCH]
            encoded = self.tokenizer.encode_batch([(query, passages[i]) for i in rows])
            hidden = self.session.run(None, {
                "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encoded], dtype=np.int64)})[0]
            scores[rows] = self._head(hidden)
        return scores
