"""MCP server exposing semantic_search and auxiliary operations tools."""
import asyncio
import hashlib
import time
import uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from . import doctor as health, journal, maintenance
from .cli import render
from .engine import Engine

WAIT_SECONDS = 45  # some MCP clients give up on a call after 60 seconds
IDLE_SECONDS = 600
RETRY_SECONDS = 120
MAX_JOBS = 16
PURGE_WAIT_SECONDS = 10

INSTRUCTIONS = """\
semantic_search finds passages by meaning, on this machine, in folders, single files (including very large ones) and pasted text.
Use it when you do not know the exact wording: "where is X handled", "what does this document say about Y", or a large file that would be costly to read whole.
Use grep when you know the exact string or need every occurrence.
Ask one specific question per call and always fill in wordings. Results are the closest passages, not proof: read the lines before relying on them, and if none fit, rephrase once with other words before concluding it is absent.
search_history lists earlier searches with where the best passage was, so you can reopen it instead of searching again."""


def create_server(engine: Engine | None = None) -> MCPServer:
    engine = engine or Engine()
    session_id = uuid.uuid4().hex[:8]

    def search_and_record(query, absolute, text, top_k, content, wordings):
        started = time.monotonic()
        hits = engine.search(query, absolute, text, top_k, content, wordings)
        journal.record(session_id, query, wordings, absolute, top_k, hits, (time.monotonic() - started) * 1000)
        return hits

    jobs: dict[tuple, asyncio.Task] = {}
    expiry: dict[tuple, asyncio.TimerHandle] = {}

    def forget(key, task):
        if jobs.get(key) is task:
            del jobs[key]
            if timer := expiry.pop(key, None):
                timer.cancel()

    def completed(key, task):
        if not task.cancelled():
            task.exception()  # retrieve failures even if the client never retries
        if jobs.get(key) is task:
            expiry[key] = asyncio.get_running_loop().call_later(RETRY_SECONDS, forget, key, task)

    async def free_memory():
        while True:
            await asyncio.sleep(60)
            engine.release_if_idle(IDLE_SECONDS)

    @asynccontextmanager
    async def lifespan(_server):
        cleaner = asyncio.create_task(free_memory())
        try:
            yield {}
        finally:
            cleaner.cancel()
            with suppress(asyncio.CancelledError):
                await cleaner
            for key, job in list(jobs.items()):
                forget(key, job)

    server = MCPServer("t3-semantic-search", instructions=INSTRUCTIONS, lifespan=lifespan)

    @server.tool()
    async def semantic_search(
        query: Annotated[str, Field(description="A question or description in plain words, 6-25 words works best.")],
        wordings: Annotated[list[str] | None, Field(
            description="2-4 short phrases the passage itself probably uses: technical terms, synonyms, likely "
                        "identifiers or headings. Guess other words than the question's. Finds noticeably more.")] = None,
        paths: Annotated[list[str] | None, Field(
            description="Absolute paths of folders or files to search. Narrower folders are faster and more precise.")] = None,
        text: Annotated[str | None, Field(description="Text to search instead of, or as well as, paths.")] = None,
        top_k: Annotated[int, Field(description="Number of passages to return.", ge=1, le=20)] = 5,
        content: Annotated[Literal["all", "code", "docs", "config"], Field(
            description="Limit which file types are searched inside folders.")] = "all",
    ) -> str:
        """Find the passages closest in meaning to a question, in folders, files or pasted text.

        Returns path:start-end and the numbered lines, best match first. Runs locally; nothing is uploaded.
        """
        absolute = []
        for path in paths or []:
            try:
                expanded = Path(path).expanduser()
            except (RuntimeError, OSError, ValueError) as error:
                raise ToolError(f"Cannot expand {path}. Pass an absolute path.") from error
            if not expanded.is_absolute():
                raise ToolError(f"{path} is relative; pass an absolute path")
            absolute.append(str(expanded))
        key = (query, tuple(absolute), hashlib.sha256((text or "").encode()).digest(),
               top_k, content, tuple(wordings or ()))
        work = jobs.get(key)
        if work is None:
            if len(jobs) >= MAX_JOBS:
                raise ToolError("Search queue is full. Retry after earlier searches finish.")
            work = asyncio.create_task(asyncio.to_thread(
                search_and_record, query, absolute, text, top_k, content, wordings))
            jobs[key] = work
            work.add_done_callback(lambda task: completed(key, task))

        done, _ = await asyncio.wait({work}, timeout=WAIT_SECONDS)
        if not done:
            return ("Search is still running in the background. "
                    "Call again with the same arguments.")
        forget(key, work)
        try:
            return render(work.result())
        except (OSError, RuntimeError, ValueError) as error:
            raise ToolError(str(error)) from error

    @server.tool()
    def search_history(
        limit: Annotated[int, Field(description="How many searches to list.", ge=1, le=50)] = 10,
        session: Annotated[Literal["current", "all"], Field(description="This server session, or every session.")] = "current",
    ) -> str:
        """List earlier semantic searches, newest first, with where the best passage was. Not a search."""
        return journal.describe(journal.recent(limit, session_id if session == "current" else None))

    @server.tool()
    async def doctor() -> str:
        """Check the install: python, packages, models, cache and agent registration. Use only to diagnose a problem."""
        return health.render(await asyncio.to_thread(health.run_checks))

    @server.tool()
    def stats() -> str:
        """Count searches, timings and cache size. Not a search."""
        return maintenance.stats_text(session_id)

    @server.tool()
    async def purge(
        confirm: Annotated[bool, Field(description="Must be true to delete. Otherwise only describes.")] = False,
    ) -> str:
        """Delete the saved search indexes. They rebuild on the next search, which is slower. Describes first unless confirm is true."""
        def delete() -> str:
            try:
                targets = maintenance.purge_targets("indexes")
                if not confirm:
                    return maintenance.describe_purge(targets) + " Call again with confirm=true to delete."
                if not engine._lock.acquire(timeout=PURGE_WAIT_SECONDS):  # a search is building or reading
                    return "A search is still running. Call again when it has finished."
                try:  # no search is building an index while it is deleted
                    engine._indexes.clear()
                    return maintenance.purge("indexes")
                finally:
                    engine._lock.release()
            except maintenance.PurgeError as error:
                raise ToolError(str(error)) from error

        return await asyncio.to_thread(delete)

    return server


def serve() -> None:
    create_server().run("stdio")
