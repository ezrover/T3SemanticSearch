"""A local record of searches, so an agent can find an earlier result again without repeating the search.

It holds locations (path and line range), never passage text. Standard library only.
"""
from __future__ import annotations

import json
import sqlite3
import statistics
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import settings

RETENTION_SECONDS = 90 * 86400
PRUNE_EVERY_SECONDS = 86400
BUSY_SECONDS = 0.1  # one wait for a lock; a search must never be held up by its own journal
ATTEMPTS = 5
FLAG = "T3_SEMANTIC_SEARCH_JOURNAL"
_warned = False


@dataclass(frozen=True)
class Entry:
    time: float
    session: str
    query: str
    wordings: list[str]
    paths: list[str]
    top_k: int
    hits: int
    best: str  # "path:start-end", or "" when nothing was found
    millis: int


def path() -> Path:
    return settings.cache_dir() / "journal.db"


def _warn(error: Exception) -> None:
    """Note the first failure in hook-errors.log. Nothing is printed: a hook must stay silent."""
    global _warned
    if not _warned:
        _warned = True
        settings.log_error(f"search journal unavailable: {error}")


@contextmanager
def _open(create: bool):
    """Yield a connection, or None when the journal is off or (when not creating) absent."""
    file = path()
    if not settings.enabled(FLAG) or (not create and not file.exists()):
        yield None
        return
    if create:
        file.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(file, timeout=BUSY_SECONDS)) as db:
        if db.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
            db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS searches (
            id INTEGER PRIMARY KEY, time REAL NOT NULL, session TEXT NOT NULL, query TEXT NOT NULL,
            wordings TEXT NOT NULL, paths TEXT NOT NULL, top_k INTEGER NOT NULL, hits INTEGER NOT NULL,
            best TEXT NOT NULL, millis INTEGER NOT NULL)""")
        db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value REAL NOT NULL)")
        if create:
            _prune(db)
        yield db


def is_locked(error: Exception) -> bool:
    """Another process holds the journal: a passing state, not damage."""
    return isinstance(error, sqlite3.OperationalError) and any(word in str(error) for word in ("locked", "busy"))


def _with_db(create: bool, work):
    """Run work(db) and return its result, retrying while another writer holds the lock."""
    for attempt in range(ATTEMPTS):
        try:
            with _open(create) as db:
                return work(db)
        except sqlite3.OperationalError as error:
            if attempt == ATTEMPTS - 1 or not is_locked(error):
                raise
            time.sleep(0.01 * 2 ** attempt)


def _prune(db: sqlite3.Connection) -> None:
    """Delete rows past the retention period, at most once a day."""
    now = time.time()
    row = db.execute("SELECT value FROM meta WHERE key='pruned'").fetchone()
    if row is None or now - row[0] > PRUNE_EVERY_SECONDS:
        with db:
            db.execute("DELETE FROM searches WHERE time < ?", (now - RETENTION_SECONDS,))
            db.execute("INSERT OR REPLACE INTO meta VALUES ('pruned', ?)", (now,))


def record(session: str, query: str, wordings, paths, top_k: int, hits, millis: float) -> None:
    """Add one search. Any failure is swallowed: the journal must never break a search."""
    try:
        best = f"{hits[0].path}:{hits[0].start_line}-{hits[0].end_line}" if hits else ""
        def add(db):
            if db is not None:
                with db:
                    db.execute("INSERT INTO searches (time, session, query, wordings, paths, top_k, hits, best, millis)"
                               " VALUES (?,?,?,?,?,?,?,?,?)",
                               (time.time(), session, query, json.dumps(list(wordings or [])),
                                json.dumps(list(paths or [])), top_k, len(hits), best, round(millis)))

        _with_db(True, add)
    except Exception as error:  # noqa: BLE001 - see docstring
        _warn(error)


def _entry(row) -> Entry:
    return Entry(row[0], row[1], row[2], json.loads(row[3]), json.loads(row[4]), row[5], row[6], row[7], row[8])


COLUMNS = "time, session, query, wordings, paths, top_k, hits, best, millis"


def read_recent(limit: int = 10, session: str | None = None) -> list[Entry]:
    """Newest first. Raises when the journal cannot be read, which is what a health check needs to know."""
    def read(db):
        if db is None:
            return []
        where, args = ("WHERE session = ?", (session,)) if session else ("", ())
        rows = db.execute(f"SELECT {COLUMNS} FROM searches {where} ORDER BY id DESC LIMIT ?",
                          (*args, max(1, limit))).fetchall()
        return [_entry(row) for row in rows]

    return _with_db(False, read)


def recent(limit: int = 10, session: str | None = None) -> list[Entry]:
    """Newest first. `session` limits the list to one session. Empty when the journal cannot be read."""
    try:
        return read_recent(limit, session)
    except Exception as error:  # noqa: BLE001
        _warn(error)
        return []


def clear() -> None:
    """Delete every row. The file stays, so another process that has it open is not disturbed.

    Raises sqlite3.OperationalError when the journal stays locked; a file that is not a database is removed."""
    try:
        def wipe(db):
            if db is not None:
                with db:
                    db.execute("DELETE FROM searches")
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        _with_db(False, wipe)
    except sqlite3.OperationalError:
        raise  # locked: another process is using it, so it is left alone
    except sqlite3.DatabaseError:  # not a database at all: nothing else can be using it
        for name in ("journal.db", "journal.db-wal", "journal.db-shm"):
            (settings.cache_dir() / name).unlink(missing_ok=True)


def count_under(folder: str, scan: int = 500) -> int:
    """How many of the latest searches touched a path inside `folder`."""
    prefix = folder.rstrip("/\\")
    return sum(any(p == prefix or p.startswith((prefix + "/", prefix + "\\")) for p in e.paths)
               for e in recent(scan))


def stats(session: str | None = None) -> dict:
    """Counts and timings. With no session given, the session of the newest search is used."""
    empty = {"session": None, "in_session": 0, "today": 0, "total": 0, "median_ms": 0, "slowest_ms": 0}
    try:
        def read(db):
            if db is None:
                return empty
            chosen = session
            if chosen is None:
                row = db.execute("SELECT session FROM searches ORDER BY id DESC LIMIT 1").fetchone()
                chosen = row[0] if row else None
            midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
            millis = [r[0] for r in db.execute("SELECT millis FROM searches")]
            return {
                "session": chosen,
                "in_session": db.execute("SELECT COUNT(*) FROM searches WHERE session=?", (chosen,)).fetchone()[0],
                "today": db.execute("SELECT COUNT(*) FROM searches WHERE time >= ?", (midnight,)).fetchone()[0],
                "total": len(millis),
                "median_ms": round(statistics.median(millis)) if millis else 0,
                "slowest_ms": max(millis, default=0),
            }

        return _with_db(False, read)
    except Exception as error:  # noqa: BLE001
        _warn(error)
        return empty


def describe(entries: list[Entry]) -> str:
    """One block per search, newest first, with the best location to reopen."""
    if not entries:
        return "No earlier searches."
    blocks = []
    for e in entries:
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.time))
        words = f" (wordings: {'; '.join(e.wordings)})" if e.wordings else ""
        where = ", ".join(e.paths) if e.paths else "pasted text"
        found = e.best if e.best else "nothing found"
        blocks.append(f"{stamp}  {e.query}{words}\n  in: {where}\n  best: {found}  ({e.hits} passages, {e.millis} ms)")
    return "\n\n".join(blocks)
