"""Register the MCP server (and hooks for Claude Code, Codex and Gemini Antigravity) in each agent's own config file.

Every change goes through a plan, a backup of the original bytes and an atomic write. If a write fails, the files
already written are restored. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import settings

HOOK_EVENTS = {"PreToolUse": "pre-tool-use", "SessionStart": "session-start"}


class SetupError(Exception):
    """Setup cannot start or finish; the message says why."""


@dataclass(frozen=True)
class Host:
    name: str
    label: str
    config: Callable[[Path], Path]
    marker: Callable[[Path], Path]  # exists when the agent is installed
    key: str = "mcpServers"
    kind: str = "json"
    entry: Callable[[str], object] = lambda command: {"command": command, "args": ["--mcp"]}


def _vscode_user(home: Path) -> Path:
    if sys.platform == "darwin":
        return home / "Library/Application Support/Code/User"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or home / "AppData/Roaming") / "Code/User"
    return home / ".config/Code/User"


HOSTS: dict[str, Host] = {h.name: h for h in (
    Host("claude-code", "Claude Code", lambda h: h / ".claude.json", lambda h: h / ".claude",
         entry=lambda c: {"type": "stdio", "command": c, "args": ["--mcp"], "env": {}}),
    Host("codex", "Codex", lambda h: h / ".codex/config.toml", lambda h: h / ".codex",
         key="mcp_servers", kind="toml"),
    Host("antigravity", "Gemini Antigravity", lambda h: h / ".gemini/config/mcp_config.json",
         lambda h: h / ".gemini/config"),
    Host("gemini", "Gemini CLI", lambda h: h / ".gemini/settings.json", lambda h: h / ".gemini"),
    Host("qwen", "Qwen Code", lambda h: h / ".qwen/settings.json", lambda h: h / ".qwen"),
    Host("kiro", "Kiro", lambda h: h / ".kiro/settings/mcp.json", lambda h: h / ".kiro"),
    Host("opencode", "OpenCode", lambda h: h / ".config/opencode/opencode.json", lambda h: h / ".config/opencode",
         key="mcp", entry=lambda c: {"type": "local", "command": [c, "--mcp"], "enabled": True}),
    Host("vscode", "VS Code (Copilot)", lambda h: _vscode_user(h) / "mcp.json", _vscode_user, key="servers",
         entry=lambda c: {"type": "stdio", "command": c, "args": ["--mcp"]}),
    Host("copilot-cli", "Copilot CLI", lambda h: h / ".copilot/mcp-config.json", lambda h: h / ".copilot",
         entry=lambda c: {"type": "local", "command": c, "args": ["--mcp"], "tools": ["*"]}),
)}
SHELL_TOOLS = "Bash|shell|local_shell|exec_command|container.exec|exec|shell_command"
HOOK_HOSTS = ("claude-code", "codex", "antigravity")
HOOK_FILE = {
    "claude-code": lambda home: home / ".claude/settings.json",
    "codex": lambda home: home / ".codex/hooks.json",
    "antigravity": lambda home: home / ".gemini/config/hooks.json",
}
HOOK_MATCHER = {
    "claude-code": f"Read|{SHELL_TOOLS}",
    "codex": SHELL_TOOLS,
    "antigravity": "read_file|view_file|run_command",
}
ANTIGRAVITY_HOOK_NAME = settings.NAME


@dataclass
class Change:
    host: str
    path: Path
    action: str  # add, update, unchanged, remove, error, skipped
    note: str = ""
    before: bytes | None = None
    after: bytes | None = None

    @property
    def writes(self) -> bool:
        return self.action in {"add", "update", "remove"}


@dataclass
class Report:
    changes: list[Change] = field(default_factory=list)
    backups: list[Path] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return any(c.action == "error" for c in self.changes)


def resolve_command(override: str | None = None) -> str:
    """The absolute path a host should run. Fails when it cannot be found."""
    for candidate in [override] if override else [shutil.which(settings.NAME), sys.argv[0]]:
        if candidate and Path(candidate).name.lower().startswith(settings.NAME) and Path(candidate).exists():
            return os.path.abspath(candidate)
    raise SetupError(f"cannot find the {settings.NAME} command. Install it with uv, or pass --command <full path>")


# ---- reading and editing one config file -------------------------------------------------------------------------

def _pairs(items):
    keys = [k for k, _ in items]
    if len(keys) != len(set(keys)):
        raise ValueError("a key appears twice")
    return dict(items)


def _finite(text: str) -> float:
    value = float(text)
    if value in (float("inf"), float("-inf")):
        raise ValueError("a number is too large to rewrite safely")
    return value


def _load(text: str):
    """json.loads that refuses what could not be written back unchanged: duplicate keys and non-finite numbers."""
    return json.loads(text, object_pairs_hook=_pairs, parse_float=_finite)


def _blocked(file: Path) -> str | None:
    """Why a config path cannot be edited at all, or None."""
    if file.is_dir():
        return "is a folder, left untouched"
    if file.is_symlink() and not file.exists():
        return "is a broken link, left untouched"
    return None


def _indent(text: str) -> str | int:
    found = re.search(r"\n([ \t]+)\"", text.replace("\r\n", "\n"))
    if not found:
        return 2
    return "\t" if found.group(1).startswith("\t") else len(found.group(1))


def _json_dump(data, original: str) -> bytes:
    """Write JSON in the style the file already has: line endings, indent (or none), escapes, final newline."""
    body = original.strip()
    minified = bool(body) and "\n" not in body and not re.search(r'"\s*:\s|,\s', body)
    dump = json.dumps(data, allow_nan=False, ensure_ascii="\\u" in original,
                      **({"separators": (",", ":")} if minified else {"indent": _indent(original)}))
    if "\r\n" in original:
        dump = dump.replace("\n", "\r\n")
    ending = ("\r\n" if "\r\n" in original else "\n") if original.endswith("\n") or not original else ""
    return (dump + ending).encode()


def _toml_header(line: str) -> str | None:
    found = re.match(r"\s*\[\s*mcp_servers\s*\.\s*(?:\"([^\"]+)\"|'([^']+)'|([A-Za-z0-9_-]+))\s*(\..*)?\]\s*(#.*)?$", line)
    return (found.group(1) or found.group(2) or found.group(3)) if found else None


_OWN_BLOCK = re.compile(  # exactly what _toml_block writes
    rf'\[mcp_servers\.{re.escape(settings.SERVER)}\]\ncommand = "[^\n]*"\nargs = \["--mcp"\]\n')


def _toml_without(text: str) -> str:
    """Remove the semantic-search table and its sub-tables, keeping every other line and the comments that
    belong to the next table."""
    kept: list[str] = []
    pending: list[str] = []  # blank and comment lines seen while skipping: they may belong to the next table
    skipping = False
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("["):
            was = skipping
            skipping = _toml_header(line) == settings.SERVER
            if was and not skipping:
                while pending and not pending[0].strip() and (not kept or not kept[-1].strip()):
                    pending.pop(0)
                kept += pending
            pending = []
        elif skipping and (not line.strip() or line.lstrip().startswith("#")):
            pending.append(line)
            continue
        elif skipping:
            pending = []
        if not skipping:
            kept.append(line)
    rest = "".join(kept)
    if skipping and kept and kept[-1] not in ("\n", "\r\n") and _OWN_BLOCK.fullmatch(text[len(rest):]):
        # No blank line before the block: setup found no final newline and added one. It adds "\n", never "\r\n".
        return rest if rest.endswith("\r\n") else rest.removesuffix("\n")
    if skipping and len(kept) > 1 and not kept[-1].strip():
        kept.pop()  # the blank line that setup put in front of its own block
    return "".join(kept)


def _toml_block(command: str) -> str:
    return f"[mcp_servers.{settings.SERVER}]\ncommand = {json.dumps(command)}\nargs = [\"--mcp\"]\n"


def _toml_update(text: str, command: str) -> str | None:
    """Change command and args inside this tool's own [mcp_servers.semantic-search] table, keeping any other key
    the user put there. None when the table is written in a form this cannot edit (dotted or inline)."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, l in enumerate(lines) if _toml_header(l) == settings.SERVER
                  and re.match(r"\s*\[\s*mcp_servers\s*\.[^.\]]+\]", l)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    newline = "\r\n" if "\r\n" in text else "\n"
    wanted = {"command": f"command = {json.dumps(command)}", "args": 'args = ["--mcp"]'}
    for key, new in wanted.items():
        pattern = re.compile(rf"\s*{key}\s*=")
        at = next((i for i in range(start + 1, end) if pattern.match(lines[i])), None)
        if at is None:
            lines.insert(start + 1, new + newline)
            end += 1
        else:
            lines[at] = new + newline  # a multi-line value or an odd line fails the check made by the caller
    return "".join(lines)


CORE = ("type", "command", "args")  # the keys setup owns; anything else the user added is left alone


def _is_current(found, wanted) -> bool:
    return isinstance(found, dict) and all(found.get(k) == wanted[k] for k in CORE if k in wanted)


def _toml_servers(raw: bytes, key: str):
    try:
        servers = tomllib.loads(raw.decode()).get(key, {})
    except (ValueError, UnicodeDecodeError):
        return None
    return servers if isinstance(servers, dict) else None


def server_state(host: Host, home: Path, command: str | None = None) -> tuple[str, str]:
    """(state, command) of this tool in a host: absent, present or error. `command` is what is registered."""
    file = host.config(home)
    if not file.exists():
        return "absent", ""
    try:
        text = file.read_text(encoding="utf-8")
        data = tomllib.loads(text) if host.kind == "toml" else (_load(text) if text.strip() else {})
    except (OSError, ValueError) as error:
        return "error", f"cannot read {file.name}: {error}"
    if not isinstance(data, dict):
        return "error", f"{file.name} is not an object"
    servers = data.get(host.key, {})
    entry = servers.get(settings.SERVER) if isinstance(servers, dict) else None
    if entry is None:
        return "absent", ""
    run = entry.get("command") if isinstance(entry, dict) else None
    run = run[0] if isinstance(run, list) and run else run
    return "present", run if isinstance(run, str) else ""


def _plan_server(host: Host, home: Path, command: str, remove: bool) -> Change:
    file = host.config(home)
    if (why := _blocked(file)):
        return Change(host.name, file, "error", why)
    try:
        before = file.read_bytes() if file.exists() else None
        text = before.decode("utf-8") if before is not None else ""
        if host.kind == "toml":
            data = tomllib.loads(text) if text.strip() else {}
        else:
            data = _load(text) if text.strip() else {}
        if not isinstance(data, dict):
            raise ValueError("top level is not an object")
        servers = data.get(host.key, {})
        if not isinstance(servers, dict):
            raise ValueError(f"'{host.key}' is not an object")
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return Change(host.name, file, "error", f"cannot read or parse, left untouched ({error})")
    current = servers.get(settings.SERVER)
    wanted = host.entry(command)
    if remove:
        if current is None:
            return Change(host.name, file, "unchanged", "not registered", before, before)
        if host.kind == "toml":
            after = _toml_without(text).encode()
            kept = {k: v for k, v in servers.items() if k != settings.SERVER}
            if _toml_servers(after, host.key) != kept:
                return Change(host.name, file, "error", "this tool's entry is written in a form that cannot be "
                                                        "removed safely; delete it by hand", before)
        else:
            del servers[settings.SERVER]
            try:
                after = _json_dump(data, text)
            except ValueError as error:
                return Change(host.name, file, "error", f"cannot be rewritten safely ({error})", before)
        return Change(host.name, file, "remove", "", before, after)
    if _is_current(current, wanted):
        return Change(host.name, file, "unchanged", "already registered", before, before)
    if host.kind == "toml":
        others = {k: v for k, v in servers.items() if k != settings.SERVER}
        if current is None:
            # A blank line in front, or only the missing final newline: _toml_without tells the two apart.
            base = text + "\n" if text else ""
            after_text = base + _toml_block(command)
        else:
            after_text = _toml_update(text, command)
            if after_text is None:
                return Change(host.name, file, "error", "the existing entry is written in a form that cannot be "
                                                        "edited safely; change it by hand", before)
        after = after_text.encode()
        saved = _toml_servers(after, host.key)
        mine = saved.get(settings.SERVER) if saved is not None else None
        ok = (isinstance(mine, dict) and mine.get("command") == command and mine.get("args") == ["--mcp"]
              and {k: v for k, v in saved.items() if k != settings.SERVER} == others)
        if not ok:
            return Change(host.name, file, "error", "the generated config failed its own check; nothing written", before)
    else:
        merged = dict(current) if isinstance(current, dict) else {}
        merged.update({k: v for k, v in wanted.items() if k in CORE})
        for key, value in wanted.items():
            merged.setdefault(key, value)
        data.setdefault(host.key, {})
        data[host.key][settings.SERVER] = merged
        try:
            after = _json_dump(data, text)
        except ValueError as error:
            return Change(host.name, file, "error", f"cannot be rewritten safely ({error})", before)
    return Change(host.name, file, "add" if current is None else "update", "", before, after)


# ---- hooks -----------------------------------------------------------------------------------------------------

def hook_command(command: str, event: str) -> str:
    quoted = f'"{command}"' if sys.platform == "win32" else shlex.quote(command)
    return f"{quoted} hook {HOOK_EVENTS[event]}"


def is_ours(command: object) -> bool:
    """A hook command that runs this tool's `hook` subcommand."""
    if not isinstance(command, str):
        return False
    try:
        parts = shlex.split(command, posix=sys.platform != "win32")
    except ValueError:
        return False
    return (len(parts) >= 3 and parts[1] == "hook" and parts[2] in HOOK_EVENTS.values()
            and Path(parts[0].strip('"')).name.lower().startswith(settings.NAME))


def _without_ours(groups: list) -> list:
    kept = []
    for group in groups:
        inner = [h for h in group.get("hooks", []) if not (isinstance(h, dict) and is_ours(h.get("command")))]
        if inner or not group.get("hooks"):
            kept.append({**group, "hooks": inner} if "hooks" in group else group)
    return kept


def _antigravity_commands(data: dict) -> list[str]:
    found: list[str] = []
    for spec in data.values():
        if not isinstance(spec, dict):
            raise ValueError("a hook entry is not an object")
        pre = spec.get("PreToolUse", [])
        if not isinstance(pre, list) or not all(isinstance(g, dict) for g in pre):
            raise ValueError("'PreToolUse' is not a list of objects")
        for g in pre:
            inner = g.get("hooks", [])
            if not isinstance(inner, list) or not all(isinstance(h, dict) for h in inner):
                raise ValueError("'hooks' is not a list of objects")
            for h in inner:
                if is_ours(h.get("command")):
                    found.append(h["command"])
        start = spec.get("SessionStart", [])
        if not isinstance(start, list) or not all(isinstance(h, dict) for h in start):
            raise ValueError("'SessionStart' is not a list of objects")
        for h in start:
            if is_ours(h.get("command")):
                found.append(h["command"])
    return found


def hook_state(home: Path, host: str = "claude-code") -> tuple[str, str]:
    """(state, detail) for one agent's hooks: absent, present or error."""
    file = HOOK_FILE[host](home)
    if not file.exists():
        return "absent", ""
    try:
        data = _load(file.read_text(encoding="utf-8") or "{}")
        if not isinstance(data, dict):
            raise ValueError("top level is not an object")
        if host == "antigravity":
            commands = _antigravity_commands(data)
        else:
            commands = [h.get("command") for groups in data.get("hooks", {}).values() for g in groups
                        for h in g.get("hooks", []) if is_ours(h.get("command"))]
    except (OSError, ValueError, AttributeError, TypeError) as error:
        return "error", f"cannot read {file.name}: {error}"
    return ("present", commands[0]) if commands else ("absent", "")


def _plan_antigravity_hooks(home: Path, command: str, remove: bool) -> Change:
    file = HOOK_FILE["antigravity"](home)
    label = "antigravity hooks"
    if (why := _blocked(file)):
        return Change(label, file, "error", why)
    try:
        before = file.read_bytes() if file.exists() else None
        text = before.decode("utf-8") if before is not None else ""
        data = _load(text) if text.strip() else {}
        if not isinstance(data, dict):
            raise ValueError("top level is not an object")
        _antigravity_commands(data)  # validate structure of every named hook
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return Change(label, file, "error", f"cannot read or parse, left untouched ({error})")
    original = json.dumps(data, sort_keys=True)
    had_ours = bool(_antigravity_commands(data))
    for hook_name in list(data):
        spec = data[hook_name]
        changed = False
        if "PreToolUse" in spec:
            stripped = _without_ours(spec["PreToolUse"])
            if len(stripped) != len(spec["PreToolUse"]) or stripped != spec["PreToolUse"]:
                changed = True
                if stripped:
                    spec["PreToolUse"] = stripped
                else:
                    spec.pop("PreToolUse", None)
        if "SessionStart" in spec:
            stripped = [h for h in spec["SessionStart"] if not is_ours(h.get("command"))]
            if len(stripped) != len(spec["SessionStart"]):
                changed = True
                if stripped:
                    spec["SessionStart"] = stripped
                else:
                    spec.pop("SessionStart", None)
        if changed and not any(k != "enabled" for k in spec):
            data.pop(hook_name, None)
    if not remove:
        pre_group = {"matcher": HOOK_MATCHER["antigravity"],
                     "hooks": [{"type": "command", "command": hook_command(command, "PreToolUse")}]}
        start_item = {"type": "command", "command": hook_command(command, "SessionStart")}
        existing = data.setdefault(ANTIGRAVITY_HOOK_NAME, {})
        existing.setdefault("PreToolUse", []).append(pre_group)
        existing.setdefault("SessionStart", []).append(start_item)
    if json.dumps(data, sort_keys=True) == original:
        return Change(label, file, "unchanged", "already installed" if not remove else "not installed", before, before)
    try:
        after = _json_dump(data, text)
    except ValueError as error:
        return Change(label, file, "error", f"cannot be rewritten safely ({error})", before)
    action = "remove" if remove else ("add" if not had_ours else "update")
    return Change(label, file, action, "", before, after)


def _plan_hooks(home: Path, command: str, remove: bool, host: str = "claude-code") -> Change:
    if host == "antigravity":
        return _plan_antigravity_hooks(home, command, remove)
    file = HOOK_FILE[host](home)
    label = f"{host} hooks"
    if (why := _blocked(file)):
        return Change(label, file, "error", why)
    try:
        before = file.read_bytes() if file.exists() else None
        text = before.decode("utf-8") if before is not None else ""
        data = _load(text) if text.strip() else {}
        if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
            raise ValueError("'hooks' is not an object")
        hooks = data.get("hooks", {})
        for groups in hooks.values():
            if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
                raise ValueError("a hook list is not a list of objects")
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return Change(label, file, "error", f"cannot read or parse, left untouched ({error})")
    original = json.dumps(hooks, sort_keys=True)
    for event in HOOK_EVENTS:
        stripped = _without_ours(hooks.get(event, []))
        if not remove:
            group = {"hooks": [{"type": "command", "command": hook_command(command, event)}]}
            if event == "PreToolUse":
                group = {"matcher": HOOK_MATCHER[host], **group}
            stripped.append(group)
        if stripped:
            hooks[event] = stripped
        else:
            hooks.pop(event, None)
    if hooks:
        data["hooks"] = hooks
    else:
        data.pop("hooks", None)
    if json.dumps(hooks, sort_keys=True) == original:
        return Change(label, file, "unchanged", "already installed" if not remove else "not installed", before, before)
    try:
        after = _json_dump(data, text)
    except ValueError as error:
        return Change(label, file, "error", f"cannot be rewritten safely ({error})", before)
    action = "remove" if remove else ("add" if hook_state(home, host)[0] == "absent" else "update")
    return Change(label, file, action, "", before, after)


# ---- plan and apply -------------------------------------------------------------------------------------------

def plan(home: Path, command: str, names: list[str] | None, hooks: bool, remove: bool,
         servers: bool = True) -> list[Change]:
    """What setup would do. Hosts not named are chosen by whether the agent looks installed."""
    unknown = [n for n in names or [] if n not in HOSTS]
    if unknown:
        raise SetupError(f"unknown agent {', '.join(unknown)}. Choose from: {', '.join(HOSTS)}")
    changes: list[Change] = []
    for name, host in (HOSTS.items() if servers else ()):
        if names is None and not (host.marker(home).exists() or host.config(home).exists()):
            changes.append(Change(name, host.config(home), "skipped", "not installed here"))
        elif names is None or name in names:
            changes.append(_plan_server(host, home, command, remove))
    if hooks:
        for name in HOOK_HOSTS:
            installed = HOSTS[name].marker(home).exists() or HOSTS[name].config(home).exists()
            if (names is None and installed) or (names is not None and name in names):
                changes.append(_plan_hooks(home, command, remove, name))
        for name in names or []:
            if name not in HOOK_HOSTS and not remove:  # nothing was ever installed there to take out
                supported = f"{', '.join(HOOK_HOSTS[:-1])} and {HOOK_HOSTS[-1]}"
                changes.append(Change(f"{name} hooks", HOSTS[name].config(home), "skipped",
                                      f"hooks are only supported for {supported}"))
    return changes


def atomic_write(path: Path, data: bytes) -> None:
    path = Path(os.path.realpath(path))  # a symbolic link stays a link: the file it points to is replaced
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(data)
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _backup(root: Path, stamp: str, change: Change) -> Path:
    folder = root / f"{stamp}-{re.sub(r'[^A-Za-z0-9_.-]+', '-', change.host)}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.json").write_text(json.dumps({"path": str(change.path), "existed": change.before is not None}))
    if change.before is not None:
        (folder / "original").write_bytes(change.before)
    return folder


def _changed_since_plan(change: Change) -> bool:
    now = change.path.read_bytes() if change.path.exists() else None
    return now != change.before


def apply(changes: list[Change], backups: Path, write: Callable[[Path, bytes], None] = atomic_write) -> Report:
    """Write every change that has one. A file edited since the plan is not overwritten. On a failure, restore
    what this run already wrote."""
    report = Report(list(changes))
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1_000_000:06d}"
    done: list[tuple[Change, Path]] = []
    for change in report.changes:
        if not change.writes:
            continue
        try:
            if _changed_since_plan(change):
                raise OSError(f"{change.path.name} changed after the plan was made; run setup again")
            folder = _backup(backups, stamp, change)
            report.backups.append(folder)
            write(change.path, change.after or b"")
            done.append((change, folder))
        except Exception as error:  # noqa: BLE001 - restore, then report
            change.action, change.note = "error", f"write failed: {error}"
            for earlier, folder in reversed(done):
                try:
                    if earlier.before is None:
                        Path(os.path.realpath(earlier.path)).unlink(missing_ok=True)
                    else:
                        atomic_write(earlier.path, earlier.before)
                    earlier.action, earlier.note = "error", "rolled back after a later failure"
                except Exception as restore:  # noqa: BLE001
                    earlier.action = "error"
                    earlier.note = f"ROLLBACK FAILED ({restore}); the original is in {folder}"
            return report
    return report
