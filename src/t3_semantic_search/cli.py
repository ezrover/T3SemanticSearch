"""Command line: `t3-semantic-search "question" path...`, and `t3-semantic-search --mcp` for agents."""
import argparse
import json
import logging
import sys
from dataclasses import asdict

from .engine import CONTENT, Engine, Hit, SearchError


def render(hits: list[Hit]) -> str:
    """Show each passage as path:start-end followed by its numbered lines."""
    if not hits:
        return "No passages found."
    blocks = []
    for hit in hits:
        lines = hit.content.rstrip("\n").split("\n")
        numbered = "\n".join(f"{number:>6}  {line}" for number, line in enumerate(lines, hit.start_line))
        blocks.append(f"{hit.path}:{hit.start_line}-{hit.end_line}  (score {hit.score:.2f})\n{numbered}")
    return "\n\n".join(blocks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="t3-semantic-search", description="Find passages by meaning, locally.")
    parser.add_argument("query", nargs="?", help="what you are looking for, in plain words")
    parser.add_argument("paths", nargs="*", help="folders or files; use - to search text from stdin")
    parser.add_argument("-k", "--top-k", type=int, default=5, help="number of passages (default 5)")
    parser.add_argument("-w", "--wording", action="append", default=[], metavar="PHRASE",
                        help="a phrase the passage probably uses; repeat for more. Finds noticeably more")
    parser.add_argument("--content", choices=list(CONTENT), default="all", help="file types to search in folders")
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
    try:
        hits = Engine().search(args.query, [p for p in (args.paths or ["."]) if p != "-"], text,
                               args.top_k, args.content, args.wording)
    except (SearchError, OSError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps([asdict(h) for h in hits], indent=1, ensure_ascii=False) if args.json else render(hits))
    return 0


if __name__ == "__main__":
    sys.exit(main())
