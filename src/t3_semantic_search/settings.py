"""Settings shared by every command. Light on purpose: no semble, numpy or onnxruntime is imported here."""
from __future__ import annotations

import os
import re
from importlib import metadata
from pathlib import Path

NAME = "t3-semantic-search"
SERVER = "semantic-search"  # the name a host registers the MCP server under


def cache_dir() -> Path:
    return Path(os.environ.get("T3_SEMANTIC_SEARCH_CACHE") or Path.home() / ".cache/t3-semantic-search")


def version() -> str:
    try:
        return metadata.version(NAME)
    except metadata.PackageNotFoundError:
        return "0.0.0"


def enabled(variable: str) -> bool:
    """True unless the variable is set to 0, false, no or off."""
    return os.environ.get(variable, "1").strip().lower() not in {"0", "false", "no", "off"}


def log_error(message: str) -> None:
    """Append one line to hook-errors.log in the cache folder. Never raises."""
    try:
        folder = cache_dir()
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "hook-errors.log").open("a", encoding="utf-8") as stream:
            stream.write(" ".join(message.split())[:500] + "\n")
    except OSError:
        pass


_SECRET = re.compile(
    r"(?i)\b((?:gh[pousr]_|github_pat_|sk[-_]|xox[abprs]-|(?-i:AKIA|AIza))[A-Za-z0-9_\-]{8,})"
    r"|((?:token|secret|password|passwd|api[_-]?key|authorization)\s*[=:]\s*)(\S+)")


def mask(text: str) -> str:
    """Hide token-shaped values and the value of secret-named keys."""
    return _SECRET.sub(lambda m: "***" if m.group(1) else f"{m.group(2)}***", text)
