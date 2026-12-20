"""Stats, purge and upgrade. Standard library only."""
from __future__ import annotations

import shutil
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import doctor, journal, settings


class PurgeError(Exception):
    """Purge refused to run."""


def indexed_folders(cache: Path) -> int:
    return sum(1 for d in cache.glob("index*") if d.is_dir() and not d.is_symlink() for _ in _metadata(d))


def stats_text(session: str | None = None) -> str:
    s = journal.stats(session)
    cache = settings.cache_dir()
    size = doctor.folder_bytes(cache) if cache.exists() else 0
    return "\n".join([
        f"{settings.NAME} {settings.version()}",
        f"searches: {s['in_session']} in {'this' if session else 'the latest'} session, {s['today']} today, {s['total']} in all",
        f"time per search: median {s['median_ms']} ms, slowest {s['slowest_ms']} ms",
        f"cache: {doctor.human(size)} in {cache}; {indexed_folders(cache) if cache.exists() else 0} indexed folders",
    ])


@dataclass(frozen=True)
class Target:
    path: Path
    label: str


def _metadata(folder: Path):
    """The index files of a folder, looked for at the depths semble uses (not a walk of the whole tree)."""
    for pattern in ("metadata.json", "*/metadata.json", "*/*/metadata.json"):
        yield from folder.glob(pattern)


def _is_index(folder: Path) -> bool:
    """An index folder of this tool: a symbolic link (removed as a link) or a folder that holds an index."""
    if folder.is_symlink():
        return True
    return folder.is_dir() and next(_metadata(folder), None) is not None


def purge_targets(what: str, cache: Path | None = None) -> list[Target]:
    """What `purge` would delete. what is indexes, journal or all."""
    if what not in {"indexes", "journal", "all"}:
        raise PurgeError("choose indexes, journal or all")
    cache = cache or settings.cache_dir()
    if cache != settings.cache_dir():
        raise PurgeError("refusing to purge a folder that is not the configured cache")
    if cache.resolve() in {Path.home().resolve(), Path(cache.anchor).resolve()}:
        raise PurgeError(f"refusing to purge {cache}: set T3_SEMANTIC_SEARCH_CACHE to a dedicated folder")
    found: list[Target] = []
    if what in {"indexes", "all"} and cache.is_dir():
        found += [Target(d, "index") for d in sorted(cache.glob("index*")) if _is_index(d)]
    if what in {"journal", "all"} and (cache / "journal.db").exists():
        found.append(Target(cache / "journal.db", "journal"))
    return found


def size_of(path: Path) -> int:
    if path.name == "journal.db":
        return sum(p.stat().st_size for p in path.parent.glob("journal.db*") if p.exists())
    return doctor.folder_bytes(path) if path.is_dir() and not path.is_symlink() else (
        path.lstat().st_size if path.exists() or path.is_symlink() else 0)


def describe_purge(targets: list[Target]) -> str:
    if not targets:
        return "Nothing to delete."
    total = sum(size_of(t.path) for t in targets)
    return f"Would delete {len(targets)} item(s), {doctor.human(total)}: " + ", ".join(t.path.name for t in targets)


def purge(what: str, cache: Path | None = None) -> str:
    """Delete the targets and report. Indexes are removed (links as links, never followed); the journal is
    emptied in place, so another running server that has it open is not disturbed."""
    targets = purge_targets(what, cache)
    freed = 0
    for target in targets:
        freed += size_of(target.path)
        if target.label == "journal":
            try:
                journal.clear()
            except sqlite3.OperationalError as error:
                raise PurgeError(f"the journal is in use by another process ({error}); try again in a moment") from error
        elif target.path.is_dir() and not target.path.is_symlink():
            shutil.rmtree(target.path)
        else:
            target.path.unlink(missing_ok=True)
    return f"Deleted {len(targets)} item(s), freed {doctor.human(freed)}."


def upgrade(dry_run: bool = False, which: Callable[[str], str | None] = shutil.which,
            run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> tuple[int, str]:
    command = ["uv", "tool", "upgrade", settings.NAME]
    if dry_run:
        return 0, " ".join(command)
    if which("uv") is None:
        return 1, f"uv was not found. Install it, then run: {' '.join(command)}"
    done = run(command, check=False)
    return done.returncode, "upgraded" if done.returncode == 0 else f"{' '.join(command)} failed ({done.returncode})"
