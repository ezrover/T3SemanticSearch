"""Chunking for semble with three fixes: linear time on large files, no lost text, and no oversized passages."""
import os

from semble.chunking import chunking, core
from semble.chunking.core import ChunkBoundary
from semble.index import create

MAX_CHARS = 1500  # twice semble's target size


def split_long(text: str, boundary: ChunkBoundary, target: int) -> list[ChunkBoundary]:
    """Split a passage longer than MAX_CHARS at line ends, and a very long line by length."""
    if boundary.end - boundary.start <= MAX_CHARS:
        return [boundary]
    pieces = []
    parts = core.chunk_lines(text[boundary.start:boundary.end], target)
    if not parts:  # A whitespace-only span still occupies source offsets.
        parts = [ChunkBoundary(0, boundary.end - boundary.start)]
    for part in parts:
        start, end = boundary.start + part.start, boundary.start + part.end
        step = end - start if end - start <= MAX_CHARS else target
        pieces += [ChunkBoundary(at, min(at + step, end)) for at in range(start, end, step)]
    return pieces


def chunk(text: str, language: str, target: int) -> list[ChunkBoundary] | None:
    """semble.chunking.core.chunk, converting byte offsets to characters in one pass."""
    if not text.strip():
        return []
    parser = core._cached_get_parser(language)
    if parser is None:
        return None
    data = text.encode("utf-8")
    ascii_only = len(data) == len(text)
    at_byte = at_char = 0

    def to_char(offset: int) -> int:
        nonlocal at_byte, at_char
        if ascii_only:
            return offset
        if offset < at_byte:
            at_byte = at_char = 0
        at_char += len(data[at_byte:offset].decode("utf-8", "replace"))
        at_byte = offset
        return at_char

    # Some grammars (AsciiDoc, YAML) leave text outside every node, so each passage runs to the start of the next.
    starts = [to_char(b.start) for b in core._merge_node(parser.parse(data).root_node, target)]
    starts = [0, *sorted({s for s in starts if 0 < s < len(text)})]
    return [ChunkBoundary(a, b) for a, b in zip(starts, [*starts[1:], len(text)])]


def install() -> None:
    """Make semble use this chunker. semble is pinned to the version this was written against."""

    def structured(text, language, target):
        found = chunk(text, language, target)
        return None if found is None else [p for b in found for p in split_long(text, b, target)]

    def by_line(text, target):
        return [p for b in core.chunk_lines(text, target) for p in split_long(text, b, target)]

    chunking.chunk = structured
    chunking.chunk_lines = by_line
    create._chunk_file = chunk_file
    os.environ.setdefault("SEMBLE_INDEX_WORKERS", str(min(4, os.cpu_count() or 1)))


def chunk_file(path, indexed_path):
    """semble's per-file step. Worker processes load it from here, which installs this chunker in them too."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    # Preserve line endings so folder and direct-file spans use the same offsets.
    return chunking.chunk_source(data.decode("utf-8", "replace"), indexed_path, create.detect_language(path))


install()
