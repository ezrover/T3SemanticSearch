"""Command line: `t3-semantic-search "question" path...`, and `t3-semantic-search --mcp` for agents."""
import argparse
import json
import logging
import os
import sys
import time
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from . import journal, ops_cli, settings

if TYPE_CHECKING:  # the engine pulls in semble and numpy; only a search needs it
    from .engine import Hit

CONTENT = ("all", "code", "docs", "config")


def render(hits: "list[Hit]") -> str:
    """Show each passage as path:start-end followed by its numbered lines."""
    if not hits:
        return "No passages found."
    blocks = []
    for hit in hits:
        lines = hit.content.rstrip("\n").split("\n")
        numbered = "\n".join(f"{number:>6}  {line}" for number, line in enumerate(lines, hit.start_line))
        blocks.append(f"{hit.path}:{hit.start_line}-{hit.end_line}  (score {hit.score:.2f})\n{numbered}")
    return "\n\n".join(blocks)


def use_utf8() -> None:
    """Exchange UTF-8 with the program at the other end of a pipe.

    Python would otherwise use the locale's encoding (cp1252 on most Windows machines), so a passage with an arrow
    or a Japanese word would crash the search, and a hook would misread such a path. A terminal keeps its own
    encoding, and so does a stream whose encoding the user chose with PYTHONIOENCODING.
    """
    for stream in (sys.stdin, sys.stdout):
        with suppress(AttributeError, OSError, ValueError):  # replaced, closed or already read from
            keep = stream.isatty() or os.environ.get("PYTHONIOENCODING")
            stream.reconfigure(encoding=stream.encoding if keep else "utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    use_utf8()
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] and argv[0] in ops_cli.SUBCOMMANDS:
        return ops_cli.run(argv)
    parser = argparse.ArgumentParser(
        prog="t3-semantic-search", description="Find passages by meaning, locally.",
        epilog="Other commands: setup, doctor, upgrade, stats, history, purge. Run `t3-semantic-search <command> --help`.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {settings.version()}")
    parser.add_argument("query", nargs="?", help="what you are looking for, in plain words")
    parser.add_argument("paths", nargs="*", help="folders or files; use - to search text from stdin")
    parser.add_argument("-k", "--top-k", type=int, default=5, help="number of passages (default 5)")
    parser.add_argument("-w", "--wording", action="append", default=[], metavar="PHRASE",
                        help="a phrase the passage probably uses; repeat for more. Finds noticeably more")
    parser.add_argument("--content", choices=CONTENT, default="all", help="file types to search in folders")
    parser.add_argument("--json", action="store_true", help="print results as JSON")
    parser.add_argument("--mcp", action="store_true", help="run as an MCP server on stdio")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.ERROR, stream=sys.stderr)
    if args.mcp:
        from .server import serve
        serve()
        return 0
    if not args.query:
        parser.error("give a query, or --mcp")
    if args.top_k < 1:
        parser.error("--top-k must be at least 1")
    text = sys.stdin.read() if "-" in args.paths else None
    from .engine import Engine, SearchError

    paths = [p for p in (args.paths or ["."]) if p != "-"]
    started = time.monotonic()
    try:
        hits = Engine().search(args.query, paths, text, args.top_k, args.content, args.wording)
    except (SearchError, OSError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    millis = (time.monotonic() - started) * 1000
    print(json.dumps([asdict(h) for h in hits], indent=1, ensure_ascii=False) if args.json else render(hits), flush=True)
    journal.record("cli", args.query, args.wording, [str(Path(p).expanduser().resolve()) for p in paths],
                   args.top_k, hits, millis)
    return 0


if __name__ == "__main__":
    sys.exit(main())
