"""Search folders, files and pasted text: hybrid retrieval first, then a small cross-encoder re-ranks."""
from __future__ import annotations

import hashlib
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .settings import cache_dir

CACHE = cache_dir()
MAX_FILE_BYTES = int(os.environ.get("T3_SEMANTIC_SEARCH_MAX_FILE_BYTES", 50_000_000))
# semble reads these when it is imported
os.environ["SEMBLE_MAX_FILE_BYTES"] = str(MAX_FILE_BYTES)
os.environ["SEMBLE_CACHE_LOCATION"] = str(CACHE / "index-v4")  # fingerprints and whitespace spans

import semble.index.index as semble_index  # noqa: E402
from semble import ContentType, SembleIndex  # noqa: E402
from semble.cache import find_index_from_cache_folder, save_index_to_cache  # noqa: E402
from semble.chunking import chunk_source  # noqa: E402
from semble.index.create import SelectableBasicBackend, embed_chunks  # noqa: E402
from semble.index.dense import _load_cached, load_model  # noqa: E402
from semble.index.files import detect_language  # noqa: E402
from semble.index.sparse import enrich_for_sparse  # noqa: E402
from semble.index.sparse_index import SparseIndex, _load_cached as _sparse_cached  # noqa: E402
from semble.index.types import make_chunk_id  # noqa: E402
from semble.search import _search_semantic, _search_sparse  # noqa: E402
from semble.types import Chunk  # noqa: E402
from vicinity.backends.basic import BasicArgs  # noqa: E402

from . import chunks as _chunks, files  # noqa: E402, F401  (import installs the chunker)
from .rerank import Reranker  # noqa: E402

files.install()
semble_index.get_validated_cache = files.validated_cache

semble_index.save_search_stats = lambda *args, **kwargs: None  # no usage log

CONTENT = {"all": tuple(ContentType), "code": (ContentType.CODE,), "docs": (ContentType.DOCS,),
           "config": (ContentType.CONFIG,)}
DEPTH = 100  # passages taken from each ranked list
RANK_OFFSET = 20  # reciprocal-rank merge constant
MAX_CANDIDATES = 150  # passages the cross-encoder scores
SECOND_LOOK = 15  # passages scored again with their surroundings
CONTEXT_CHARS = 300
CONTEXT_WEIGHT = 0.5
MAX_JOINED_CHARS = 2500


@dataclass(frozen=True)
class Hit:
    """One passage. `path` is absolute, or "text" for pasted text."""

    path: str
    start_line: int
    end_line: int
    score: float
    content: str


@dataclass(frozen=True)
class Candidate:
    """A passage waiting to be scored, with the text just before and after it."""

    path: str
    label: str
    chunk: Chunk
    before: str
    after: str
    offset: int

    @classmethod
    def make(cls, root: str, index: SembleIndex, row: int, offset: int) -> Candidate:
        chunks, chunk = index.chunks, index.chunks[row]
        before = chunks[row - 1].content[-CONTEXT_CHARS:] if row and chunks[row - 1].file_path == chunk.file_path else ""
        after = (chunks[row + 1].content[:CONTEXT_CHARS]
                 if row + 1 < len(chunks) and chunks[row + 1].file_path == chunk.file_path else "")
        path = os.path.join(root, chunk.file_path) if root else chunk.file_path
        label = os.path.join(os.path.basename(root), chunk.file_path) if root else os.path.basename(path)
        return cls(path, label, chunk, before, after, offset)

    def in_context(self) -> str:
        return f"{self.label}\n{self.before}{self.chunk.content}{self.after}"


class SearchError(ValueError):
    """The request cannot be searched; the message says why."""


def stamp(folder: Path) -> bytes:
    """Match the in-memory index to its manifest even when timestamps are preserved."""
    return hashlib.sha256((folder / "metadata.json").read_bytes()).digest()


def index_text(source: str, name: str, language: str | None, content: ContentType) -> SembleIndex:
    """Index one document held in memory."""
    chunks = chunk_source(source, name, language)
    if not chunks:
        raise SearchError(f"{name} has no text to search")
    model, model_path = load_model(None)
    sparse = SparseIndex.empty()
    ids = [make_chunk_id(name, slot) for slot in range(len(chunks))]
    for chunk_id, chunk in zip(ids, chunks):
        sparse.add_document(chunk_id, enrich_for_sparse(chunk))
    sparse.set_doc_order(ids)
    dense = SelectableBasicBackend(embed_chunks(model, chunks), BasicArgs())
    return SembleIndex(model, sparse, dense, chunks, model_path, content=(content,))


class Engine:
    """Holds the models and the most recently used indexes."""

    def __init__(self, reranker: Reranker | None = None, keep: int = 4):
        self._reranker = reranker
        self._indexes: OrderedDict[tuple, SembleIndex] = OrderedDict()
        self._keep = keep
        self._lock = threading.Lock()
        self._last_used = time.monotonic()

    @property
    def reranker(self) -> Reranker:
        if self._reranker is None:
            self._reranker = Reranker()
        return self._reranker

    def release_if_idle(self, seconds: float) -> None:
        """Free the models and indexes when nothing was searched for a while. They reload on the next search."""
        if self._lock.acquire(blocking=False):
            try:
                if time.monotonic() - self._last_used > seconds and (self._indexes or self._reranker):
                    self._indexes.clear()
                    self._reranker = None
                    # Other engines retain their own strong references.
                    _load_cached.cache_clear()
                    _sparse_cached.cache_clear()
            finally:
                self._lock.release()

    def _remember(self, key: tuple, build) -> SembleIndex:
        if key not in self._indexes:
            for old in [k for k in self._indexes if k[:-1] == key[:-1] and key[0] != "text"]:
                del self._indexes[old]  # an earlier state of the same place
            self._indexes[key] = build()
        self._indexes.move_to_end(key)
        while len(self._indexes) > self._keep:
            self._indexes.popitem(last=False)
        return self._indexes[key]

    def _folder(self, path: Path, content: str) -> SembleIndex:
        """Load the folder's index, updating it on disk first if any file changed."""
        kinds = CONTENT[content]
        saved = files.validated_cache(str(path), None, kinds)
        if saved is None:
            try:
                index = SembleIndex.from_path(path, content=kinds)  # re-indexes only the changed files
            except ValueError as error:
                raise SearchError(str(error)) from error
            save_index_to_cache(index, str(path))
            saved = find_index_from_cache_folder(str(path), kinds)
            return self._remember(("folder", str(path), content, stamp(saved)), lambda: index)
        return self._remember(("folder", str(path), content, stamp(saved)), lambda: SembleIndex.load_from_disk(saved))

    def _file(self, path: Path) -> SembleIndex:
        stat = path.stat()
        if stat.st_size > MAX_FILE_BYTES:
            raise SearchError(f"{path} is larger than {MAX_FILE_BYTES:,} bytes; raise T3_SEMANTIC_SEARCH_MAX_FILE_BYTES")

        data = path.read_bytes()
        if files.binary(data):
            raise SearchError(f"{path} is a binary file")
        key = ("file", str(path), hashlib.sha256(data).digest())
        return self._remember(key, lambda: index_text(
            data.decode("utf-8", "replace"), str(path), detect_language(path), ContentType.DOCS))

    def _text(self, text: str) -> SembleIndex:
        key = ("text", hashlib.sha256(text.encode()).hexdigest())
        return self._remember(key, lambda: index_text(text, "text", None, ContentType.DOCS))

    def _targets(self, paths: list[str], text: str | None, content: str) -> list[tuple[str, SembleIndex]]:
        """Return (root folder or "", index) for each place to search."""
        targets = []
        for name in dict.fromkeys(paths):
            path = Path(name).expanduser().resolve()
            if path.is_dir():
                targets.append((str(path), self._folder(path, content)))
            elif path.is_file():
                targets.append(("", self._file(path)))
            else:
                raise SearchError(f"{name} does not exist")
        if text and text.strip():
            targets.append(("", self._text(text)))
        return targets

    def search(self, query: str, paths: list[str] | None = None, text: str | None = None, top_k: int = 5,
               content: str = "all", wordings: list[str] | None = None) -> list[Hit]:
        """Return the top_k passages closest in meaning to the query, best first.

        `wordings` are phrases the passage itself may use; they widen what is considered.
        """
        if not query.strip():
            raise SearchError("query is empty")
        if not paths and not (text and text.strip()):
            raise SearchError("give at least one path, or text")
        if top_k < 1:
            raise SearchError("top_k must be at least 1")
        if content not in CONTENT:
            raise SearchError(f"content must be one of {', '.join(CONTENT)}")
        with self._lock:
            self._last_used = time.monotonic()
            found: dict[tuple, Candidate] = {}
            for root, index in self._targets(paths or [], text, content):
                for candidate in first_stage(query, root, index, tuple(wordings or ())):
                    found.setdefault((candidate.path, candidate.offset, candidate.chunk.content), candidate)
            asked = f"{query} ({', '.join(wordings)})" if wordings else query
            return self._rank(asked, list(found.values()), top_k)

    def _rank(self, query: str, found: list[Candidate], top_k: int) -> list[Hit]:
        """Score every candidate alone, then the best ones again with the text around them."""
        if not found:
            return []
        scores = self.reranker.score(query, [f"{Path(c.path).name}\n{c.chunk.content}" for c in found])
        order = np.argsort(-scores, kind="stable")
        batch = max(SECOND_LOOK, top_k)
        scored = []
        for start in range(0, len(order), batch):
            best = order[start:start + batch]
            again = self.reranker.score(query, [found[i].in_context() for i in best])
            final = CONTEXT_WEIGHT * again + (1 - CONTEXT_WEIGHT) * scores[best]
            scored.extend(zip(best, final))
            hits = merge_ranked(found, scored, top_k)
            if len(hits) == top_k:
                break
        return hits


def merge_ranked(found, scored, top_k: int) -> list[Hit]:
    hits: list[tuple[int, Hit]] = []
    for i, score in sorted(scored, key=lambda pair: -pair[1]):
        candidate = found[i]
        chunk = candidate.chunk
        hit = Hit(candidate.path, chunk.start_line, chunk.end_line, float(score), chunk.content)
        for slot, (offset, other) in enumerate(hits):
            if joined := join(other, hit, offset, candidate.offset):
                hits[slot] = (min(offset, candidate.offset), joined)
                break
        else:
            if len(hits) == top_k:
                break
            hits.append((candidate.offset, hit))
    return [hit for _, hit in hits]


def join(better: Hit, hit: Hit, offset: int, other_offset: int) -> Hit | None:
    """Only concatenate touching character spans, in source order."""
    if better.path != hit.path or len(better.content) + len(hit.content) > MAX_JOINED_CHARS:
        return None
    if offset > other_offset:
        first, second = hit, better
        offset, other_offset = other_offset, offset
    else:
        first, second = better, hit
    if offset + len(first.content) != other_offset:
        return None
    return Hit(hit.path, first.start_line, second.end_line, better.score, first.content + second.content)


def chunk_offsets(chunks: list[Chunk]) -> list[int]:
    """Semble stores each file's chunks together in source order."""
    offsets = []
    end = 0
    for row, chunk in enumerate(chunks):
        if row and chunk.file_path != chunks[row - 1].file_path:
            end = 0
        offsets.append(end)
        end += len(chunk.content)
    return offsets


_QUOTED = re.compile(r'"([^"\n]{2,})"')
_SYMBOL = re.compile(
    r"\b[A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*|\.[A-Za-z_][A-Za-z0-9_]*\(\))"
    r"|\b(?=[A-Za-z0-9_]*[A-Za-z])[A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+\b"
    r"|\b[a-z][a-z0-9]*[A-Z][A-Za-z0-9]*\b"
    r"|\b[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*\b"
)


def extract_lexical_terms(query: str) -> str:
    """Pull quoted phrases and code identifiers out of a query for an extra lexical-only pass.

    Returns an empty string for plain-language queries so their retrieval path is unchanged.
    """
    terms = list(dict.fromkeys(m.strip() for m in _QUOTED.findall(query) if m.strip()))
    terms.extend(s for s in dict.fromkeys(_SYMBOL.findall(query)) if s not in terms)
    return " ".join(terms)


def first_stage(query: str, root: str, index: SembleIndex, wordings: tuple[str, ...] = ()) -> list[Candidate]:
    """Passages worth scoring: the best by keyword and by embedding, for the question and for the likely wordings.

    Docs, source and secondary files (tests, vendored and generated code) are ranked apart, so that a big code folder
    cannot crowd out the one page that answers the question. Quoted phrases and code identifiers get an extra
    lexical-only pass.
    """
    # Equal chunks on a repeated long line still represent distinct source spans.
    rows = {id(chunk): row for row, chunk in enumerate(index.chunks)}
    offsets = chunk_offsets(index.chunks)
    merged: dict[int, float] = {}
    lexical = extract_lexical_terms(query)
    for rows_of_kind, depth in strata(index, bool(root)):
        for text in filter(None, (query, " ".join(wordings))):
            for found in (_search_sparse(text, index._sparse_index, index.chunks, depth, rows_of_kind),
                          _search_semantic(text, index.model, index._semantic_index, index.chunks, depth, rows_of_kind)):
                for rank, result in enumerate(found):
                    row = rows[id(result.chunk)]
                    merged[row] = merged.get(row, 0) + 1 / (RANK_OFFSET + rank)
        if lexical:
            for rank, result in enumerate(_search_sparse(lexical, index._sparse_index, index.chunks, depth, rows_of_kind)):
                row = rows[id(result.chunk)]
                merged[row] = merged.get(row, 0) + 1 / (RANK_OFFSET + rank)
    best = sorted(merged, key=merged.__getitem__, reverse=True)[:MAX_CANDIDATES]
    return [Candidate.make(root, index, row, offsets[row]) for row in best]


def strata(index: SembleIndex, is_folder: bool) -> list[tuple[np.ndarray | None, int]]:
    """Return (rows, depth) for each kind of file in the index."""
    if not is_folder:
        return [(None, DEPTH)]
    groups: dict[str, list[np.ndarray]] = {}
    for path, rows in index._file_mapping.items():
        groups.setdefault(files.kind(path), []).append(np.asarray(rows))
    return [(np.sort(np.concatenate(rows)), DEPTH // 3 if kind == "secondary" else DEPTH) for kind, rows in groups.items()]
