"""Health checks. Each non-passing row names the command that fixes it. Standard library only."""
from __future__ import annotations

import json
import os
import shlex
import sys
from dataclasses import asdict, dataclass
from importlib import util
from pathlib import Path

from . import agents, journal, settings

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"
SUPPORTED = ((3, 11), (3, 14))  # inclusive lower bound, exclusive upper bound
PACKAGES = ("semble", "onnxruntime", "tokenizers", "huggingface_hub")
MODELS = ("cross-encoder--ettin-reranker-32m-v1", "minishlab--blink-code-16M-int8", "minishlab--shimmer")


@dataclass(frozen=True)
class Check:
    id: str
    name: str
    status: str
    detail: str
    fix: str = ""


def hub_cache() -> Path:
    for variable in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        if os.environ.get(variable):
            return Path(os.environ[variable])
    base = os.environ.get("HF_HOME")
    return (Path(base) if base else Path.home() / ".cache/huggingface") / "hub"


def downloaded(model: Path) -> bool:
    """A snapshot exists and no download is still marked incomplete."""
    snapshots = model / "snapshots"
    if not snapshots.is_dir() or not any(snapshots.iterdir()):
        return False
    return not any((model / "blobs").glob("*.incomplete"))


def folder_bytes(folder: Path) -> int:
    total = 0
    for root, _dirs, names in os.walk(folder):
        for name in names:
            try:
                total += (Path(root) / name).lstat().st_size
            except OSError:
                pass
    return total


def human(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size} B"


def run_checks(home: Path | None = None, command: str | None = None) -> list[Check]:
    home = home or Path.home()
    rows: list[Check] = []
    add = lambda *a: rows.append(Check(*a))  # noqa: E731

    here = sys.version_info[:2]
    ok = SUPPORTED[0] <= here < SUPPORTED[1]
    add("DOC-1", "python", PASS if ok else FAIL, f"{here[0]}.{here[1]}",
        "" if ok else "uv tool install --python 3.12 git+https://github.com/ezrover/T3SemanticSearch")

    missing = [p for p in PACKAGES if util.find_spec(p) is None]
    add("DOC-2", "packages", FAIL if missing else PASS, f"missing: {', '.join(missing)}" if missing else "all present",
        "uv tool install --force git+https://github.com/ezrover/T3SemanticSearch" if missing else "")

    cache = hub_cache()
    absent = [m for m in MODELS if not downloaded(cache / f"models--{m}")]
    add("DOC-3", "models", WARN if absent else PASS, f"not downloaded yet: {len(absent)} of {len(MODELS)}" if absent
        else "all downloaded", "the first search downloads them (about 150 MB)" if absent else "")

    folder = settings.cache_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".probe-{os.getpid()}"
        probe.write_text("x")
        probe.unlink()
        add("DOC-4", "cache", PASS, f"{folder} ({human(folder_bytes(folder))})")
    except OSError as error:
        add("DOC-4", "cache", FAIL, f"{folder} is not writable ({error})", "set T3_SEMANTIC_SEARCH_CACHE to a writable folder")

    for host in agents.HOSTS.values():
        state, detail = agents.server_state(host, home)
        installed = host.marker(home).exists() or host.config(home).exists()
        if state == "present" and detail and Path(detail).exists():
            add("DOC-5", host.name, PASS, f"registered: {detail}")
        elif state == "present":
            add("DOC-5", host.name, FAIL, f"registered, but the command does not exist: {detail or '(none)'}",
                f"{settings.NAME} setup --agents {host.name}")
        elif state == "error":
            add("DOC-5", host.name, WARN, detail)
        elif installed:
            add("DOC-5", host.name, WARN, "agent found, server not registered", f"{settings.NAME} setup --agents {host.name}")
        else:
            add("DOC-5", host.name, PASS, "agent not installed here")

    for name in agents.HOOK_HOSTS:
        state, detail = agents.hook_state(home, name)
        try:
            command_path = shlex.split(detail, posix=sys.platform != "win32")[0].strip('"') if detail else ""
        except (ValueError, IndexError):
            command_path = ""
        command_path = os.path.expanduser(os.path.expandvars(command_path))  # hosts expand $HOME and ~ themselves
        if state == "present" and not Path(command_path).exists():
            add("DOC-6", f"hooks {name}", FAIL, f"installed, but the command does not exist: {command_path}",
                f"{settings.NAME} setup --hooks --agents {name}")
        elif state == "error":
            add("DOC-6", f"hooks {name}", WARN, detail)
        else:
            add("DOC-6", f"hooks {name}", PASS, "installed" if state == "present" else "not installed (optional)")

    try:
        journal.read_recent(1)
        add("DOC-7", "journal", PASS, "off" if not settings.enabled(journal.FLAG) else "readable")
    except Exception as error:  # noqa: BLE001
        if journal.is_locked(error):  # not damaged, so do not suggest deleting it
            add("DOC-7", "journal", WARN, "in use by another process", f"run {settings.NAME} doctor again in a moment")
        else:
            add("DOC-7", "journal", FAIL, f"unreadable ({error})", f"{settings.NAME} purge --journal --yes")

    try:
        chosen = agents.resolve_command(command)
        add("DOC-8", "command", PASS, chosen)
    except agents.SetupError as error:
        add("DOC-8", "command", FAIL, str(error), "uv tool install git+https://github.com/ezrover/T3SemanticSearch")

    return [Check(r.id, r.name, r.status, settings.mask(r.detail), r.fix) for r in rows]


def render(rows: list[Check]) -> str:
    lines = [f"{settings.NAME} {settings.version()}", "| Check | Status | Detail | Fix |", "|---|---|---|---|"]
    lines += [f"| {r.name} | {r.status} | {r.detail} | {r.fix} |" for r in rows]
    bad = sum(r.status == FAIL for r in rows)
    warn = sum(r.status == WARN for r in rows)
    lines.append(f"{bad} failing, {warn} warnings" if bad or warn else "All checks passed")
    return "\n".join(lines)


def to_json(rows: list[Check]) -> str:
    return json.dumps([asdict(r) for r in rows], indent=1, ensure_ascii=False)


def exit_code(rows: list[Check]) -> int:
    return 1 if any(r.status == FAIL for r in rows) else 0
