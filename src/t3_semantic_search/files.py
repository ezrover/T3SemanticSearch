"""Which files in a folder are searched, and what kind each one is."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from semble import ContentType
from semble.index import create, file_walker, files
from semble import cache

# Data and generated formats would bury prose and code. Such a file can still be searched by passing its own path.
SKIPPED = frozenset(""".json .jsonl .ndjson .json5 .csv .tsv .psv .svg .lock .map .sum .pem .crt .cer .key .p12 .snap .patch
.png .jpg .jpeg .gif .webp .ico .icns .bmp .tiff .avif .heic .pdf .docx .xlsx .pptx .zip .gz .tgz .xz .zst .bz2 .7z .tar .dmg
.so .a .o .dylib .dll .exe .wasm .class .jar .pyc .bin .dat .db .sqlite .ttf .otf .woff .woff2 .eot .mp3 .mp4 .mov .webm .wav
.ogg .flac .glb .gguf .onnx .safetensors .pt .npz .npy .pkl .parquet""".split())
KNOWN = frozenset(files.get_extensions(tuple(ContentType)))
DOCS = frozenset(files.get_extensions((ContentType.DOCS,))) | {".txt", ".log", ""}

_LOW = re.compile(
    r"(^|/)(tests?|__tests__|testdata|specs?|fixtures?|__fixtures__|mocks?|__mocks__|e2e|examples?|vendor|third_party|generated|_generated)/"
    r"|(^|/)(test_[^/]*|conftest\.py|[^/]*([._-](test|spec|stories|gen|generated|min|pb)|_test|_pb2)\.[^/]*)$|\.d\.ts$"
    r"|\.xcframework/", re.I)


class _AnyText:
    """Stands in for semble's extension list: accepts every suffix that is not a known data or binary format."""

    def __contains__(self, suffix: str) -> bool:
        return suffix not in SKIPPED


def kind(path: str) -> str:
    """Sort a file into docs, source or secondary (tests, examples, generated and vendored files)."""
    path = path.replace("\\", "/")
    if Path(path).suffix.lower() in DOCS and not re.search(r"(^|/)(fixtures?|testdata|vendor|third_party)/", path, re.I):
        return "docs"
    return "secondary" if _LOW.search(path) else "source"


def binary(data: bytes) -> bool:
    return b"\0" in data


def fingerprint(item: Path) -> int | None:
    digest = hashlib.blake2b(digest_size=8)
    with item.open("rb") as stream:
        while block := stream.read(131072):
            if binary(block):
                return None
            digest.update(block)
    return int.from_bytes(digest.digest(), "big")


def manifest_files(path, extensions, display_root, previous_manifest, skipped_large):
    """Use Semble's integer version slot for a content fingerprint, even on timestamp-preserving edits."""
    entries = []
    for item in file_walker.walk_files(path, extensions):
        try:
            status = files.get_file_status(item, item.stat())
            if status == files.FileStatus.TOO_LARGE:
                skipped_large.append(str(item))
            if status != files.FileStatus.VALID:
                continue
            version = fingerprint(item)
            if version is None:
                continue
        except OSError:
            continue
        name = str(item.relative_to(display_root) if display_root else item)
        entries.append((item, name, version, previous_manifest.get(name)))
    return entries


def validated_cache(path, model_path, content):
    if cache.is_git_url(str(path)):
        return cache.get_validated_cache(path, model_path, content)
    loaded = cache._load_matching_metadata(path, model_path, content)
    if loaded is None:
        return None
    saved, metadata = loaded
    root = Path(path).resolve()
    entries = manifest_files(root, files.get_extensions(content), root, {}, [])
    versions = {name: version for _, name, version, _ in entries}
    if versions == {name: entry.get("mtime_ns") for name, entry in metadata.get("files", {}).items()}:
        return saved.metadata.parent
    return None


def install() -> None:
    """Make semble's folder walk include any text file when all content types are wanted."""
    walk = file_walker._walk

    def walk_any(directory, specs, extensions):
        if isinstance(extensions, frozenset) and extensions == KNOWN:
            extensions = _AnyText()
        return walk(directory, specs, extensions)

    file_walker._walk = walk_any
    create._stat_files = manifest_files
