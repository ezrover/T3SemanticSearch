"""The subcommands: setup, doctor, upgrade, stats, history, purge and hook. Light imports only."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import agents, doctor, hooks, journal, maintenance, settings

SUBCOMMANDS = ("setup", "doctor", "upgrade", "stats", "history", "purge", "hook")


def _parser(name: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{settings.NAME} {name}")
    if name == "setup":
        parser.description = "Register the MCP server (and optionally hooks) in your agents' config files."
        parser.add_argument("--agents", help=f"comma-separated: {', '.join(agents.HOSTS)} (default: every one found)")
        parser.add_argument("--hooks", action="store_true",
                            help="also install Claude Code, Codex and Gemini Antigravity hooks")
        parser.add_argument("--hooks-only", action="store_true",
                            help="install only the hooks, not the MCP server (for agents that already get it another way, such as T3 Code)")
        parser.add_argument("--remove", action="store_true", help="remove the server and hooks (with --hooks-only, just the hooks)")
        parser.add_argument("--dry-run", action="store_true", help="show the plan and change nothing")
        parser.add_argument("--yes", action="store_true", help="apply without asking")
        parser.add_argument("--command", help="full path of the command to register (default: the installed one)")
    elif name == "doctor":
        parser.description = "Check the install."
        parser.add_argument("--json", action="store_true")
    elif name == "upgrade":
        parser.description = "Upgrade with uv, then run doctor."
        parser.add_argument("--dry-run", action="store_true")
    elif name == "stats":
        parser.description = "Searches, timings and cache size."
    elif name == "history":
        parser.description = "Earlier searches, newest first."
        parser.add_argument("-n", type=int, default=10, help="how many (default 10)")
        parser.add_argument("--all", action="store_true", help="every session, not only the latest")
    elif name == "purge":
        parser.description = "Delete indexes and/or the search journal. Nothing else is touched."
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--indexes", action="store_true")
        group.add_argument("--journal", action="store_true")
        group.add_argument("--all", action="store_true")
        parser.add_argument("--yes", action="store_true", help="do not ask")
    elif name == "hook":
        parser.description = "Run by an agent, not by hand."
        parser.add_argument("event", choices=list(hooks.EVENTS))
    return parser


def _setup(args, out) -> int:
    home = Path.home()
    try:
        command = agents.resolve_command(args.command)
        names = [n.strip() for n in args.agents.split(",") if n.strip()] if args.agents else None
        changes = agents.plan(home, command, names, args.hooks or args.hooks_only or args.remove, args.remove,
                              servers=not args.hooks_only)
    except agents.SetupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for c in changes:
        print(f"{c.host:<20} {c.action:<10} {c.path}  {c.note}".rstrip(), file=out)
    refused = [c for c in changes if c.action == "error"]
    for c in refused:
        print(f"error: {c.host}: {c.note}", file=sys.stderr)
    if args.dry_run or not any(c.writes for c in changes):
        print("dry run: nothing was changed" if args.dry_run else "nothing to change", file=out)
        return 1 if refused else 0
    if not args.yes and sys.stdin.isatty() and input("Apply this plan? [y/N] ").strip().lower() != "y":
        print("cancelled", file=out)
        return 1
    report = agents.apply(changes, settings.cache_dir() / "backups")
    failed = [c for c in report.changes if c.action == "error" and c not in refused]
    if failed:
        for c in failed:
            print(f"error: {c.host}: {c.note}", file=sys.stderr)
        return 1
    print(f"done. Originals saved under {settings.cache_dir() / 'backups'}. Restart your agent: sessions already "
          "open do not see changes.", file=out)
    return 1 if refused else 0


def run(argv: list[str], out=None) -> int:
    out = out or sys.stdout
    name, rest = argv[0], argv[1:]
    args = _parser(name).parse_args(rest)
    if name == "hook":
        return hooks.main(args.event)
    if name == "setup":
        return _setup(args, out)
    if name == "doctor":
        rows = doctor.run_checks()
        print(doctor.to_json(rows) if args.json else doctor.render(rows), file=out)
        return doctor.exit_code(rows)
    if name == "upgrade":
        code, message = maintenance.upgrade(args.dry_run)
        print(message, file=out if code == 0 else sys.stderr)
        if code == 0 and not args.dry_run:
            rows = doctor.run_checks()
            print(doctor.render(rows), file=out)
            return doctor.exit_code(rows)
        return code
    if name == "stats":
        print(maintenance.stats_text(), file=out)
        return 0
    if name == "history":
        latest = journal.stats()["session"]
        print(journal.describe(journal.recent(args.n, None if args.all else latest)), file=out)
        return 0
    try:
        what = "all" if args.all else "journal" if args.journal else "indexes"
        targets = maintenance.purge_targets(what)
        print(maintenance.describe_purge(targets), file=out)
        if targets and not args.yes and (not sys.stdin.isatty() or input("Delete? [y/N] ").strip().lower() != "y"):
            print("nothing deleted (pass --yes to confirm)", file=out)
            return 1
        print(maintenance.purge(what), file=out)
    except maintenance.PurgeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0
