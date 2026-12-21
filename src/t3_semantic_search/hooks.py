"""Agent hooks (Claude Code, Codex and Gemini Antigravity). They fail open: any problem ends in exit 0 and an allow.

Keep the imports here light, so a hook starts fast. Never import the engine, semble or numpy from this file.
"""
from __future__ import annotations

import json
import os
import shlex
import sys
import tomllib
from pathlib import Path

from . import journal, settings

BYTES = 262144
HOOKS_FLAG = "T3_SEMANTIC_SEARCH_HOOKS"
SAMPLE = 8192


def limit() -> int:
    try:
        return max(1, int(os.environ.get("T3_SEMANTIC_SEARCH_HOOK_BYTES", BYTES)))
    except ValueError:
        return BYTES


def _has_key(node, name: str) -> bool:
    if isinstance(node, dict):
        return name in node or any(_has_key(v, name) for v in node.values())
    if isinstance(node, list):
        return any(_has_key(v, name) for v in node)
    return False


def registered(home: Path, cwd: str) -> bool:
    """True when an agent has this server: Claude Code (user, project or .mcp.json), T3 Code, Codex or Antigravity."""
    try:
        t3 = json.loads((home / ".t3/userdata/settings.json").read_text(encoding="utf-8"))
        if _has_key(t3.get("mcpServers", t3), settings.SERVER):
            return True
    except (OSError, ValueError, AttributeError):
        pass
    try:
        agy = json.loads((home / ".gemini/config/mcp_config.json").read_text(encoding="utf-8"))
        if settings.SERVER in (agy.get("mcpServers") or {}):
            return True
    except (OSError, ValueError, AttributeError):
        pass
    try:
        codex = tomllib.loads((home / ".codex/config.toml").read_text(encoding="utf-8"))
        if settings.SERVER in (codex.get("mcp_servers") or {}):
            return True
    except (OSError, ValueError, TypeError):
        pass
    try:
        data = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
        if settings.SERVER in (data.get("mcpServers") or {}):
            return True
        if settings.SERVER in (((data.get("projects") or {}).get(cwd) or {}).get("mcpServers") or {}):
            return True
    except (OSError, ValueError, AttributeError):
        pass
    try:
        project = json.loads((Path(cwd) / ".mcp.json").read_text(encoding="utf-8"))
        return settings.SERVER in (project.get("mcpServers") or {})
    except (OSError, ValueError, AttributeError):
        return False


def _reply(event: str, **fields) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": event, **fields}})


SHELL_TOOLS = {"Bash", "shell", "local_shell", "exec_command", "container.exec", "exec", "shell_command"}
UNSAFE = set("|;&<>$`()*?{}\n\\")


def cat_target(command: object, windows: bool | None = None) -> str | None:
    """The file of a plain `cat FILE` command, or None for anything else (pipes, redirects, other commands).

    On Windows a backslash is part of a path, not an escape."""
    windows = (sys.platform == "win32") if windows is None else windows
    if isinstance(command, list):
        command = " ".join(str(part) for part in command)
    unsafe = UNSAFE - {"\\"} if windows else UNSAFE
    if not isinstance(command, str) or any(c in unsafe for c in command):
        return None
    try:
        words = shlex.split(command, posix=not windows)
    except ValueError:
        return None
    if len(words) != 2 or words[0] != "cat" or words[1].startswith("-"):
        return None
    return words[1].strip("\"'") if windows else words[1]


def _is_antigravity(payload: dict) -> bool:
    return any(k in payload for k in ("toolCall", "conversationId", "workspacePaths", "hookEventName"))


def _cwd(payload: dict, args: dict | None = None) -> str:
    workspaces = payload.get("workspacePaths")
    first = workspaces[0] if isinstance(workspaces, list) and workspaces and isinstance(workspaces[0], str) else None
    return str((args or {}).get("Cwd") or (args or {}).get("workdir") or (args or {}).get("cwd")
               or payload.get("cwd") or first or os.getcwd())


def _deny_large(file: Path, antigravity: bool = False) -> str | None:
    if not file.is_file():
        return None
    size = file.stat().st_size
    if size <= limit():
        return None
    with file.open("rb") as stream:
        head = stream.read(SAMPLE)
    if b"\0" in head or head.startswith(b"%PDF"):
        return None  # images, PDFs and other binary files are not what search is for
    reason = (f"{file.name} is {size:,} bytes; reading it whole fills the context. If the semantic_search tool is "
              f"available, use it (paths: [\"{file}\"]) to find the passage you need. Otherwise grep for the exact "
              "text, or read only a range of lines.")
    if antigravity:
        return json.dumps({"decision": "deny", "reason": reason})
    return _reply("PreToolUse", permissionDecision="deny", permissionDecisionReason=reason)


def pre_tool_use(payload: dict, home: Path) -> str | None:
    """Deny a whole-file read of a large text file, and say what to do instead. None means allow."""
    if _is_antigravity(payload):
        call = payload.get("toolCall")
        if not isinstance(call, dict):
            return None
        tool = call.get("name")
        args = call.get("args")
        if not isinstance(args, dict):
            return None
        cwd = _cwd(payload, args)
        if tool == "read_file":
            if args.get("StartLine") is not None or args.get("EndLine") is not None or args.get("ByteOffset") is not None:
                return None
            name = args.get("Path")
        elif tool == "view_file":
            if args.get("StartLine") is not None or args.get("EndLine") is not None:
                return None
            name = args.get("AbsolutePath") or args.get("Path")
        elif tool == "run_command":
            name = cat_target(args.get("CommandLine"))
        else:
            return None
        if not isinstance(name, str) or not name or not registered(home, cwd):
            return None
        file = Path(name).expanduser()
        return _deny_large(file if file.is_absolute() else Path(cwd) / file, antigravity=True)

    tool = payload.get("tool_name")
    args = payload.get("tool_input")
    if isinstance(args, str):
        args = {"command": args}
    if not isinstance(args, dict):
        return None
    cwd = _cwd(payload, args)
    if tool == "Read":
        if args.get("offset") is not None or args.get("limit") is not None:
            return None
        name = args.get("file_path")
    elif tool in SHELL_TOOLS:
        name = cat_target(args.get("command") or args.get("cmd"))
    else:
        return None
    if not isinstance(name, str) or not name or not registered(home, cwd):
        return None
    file = Path(name).expanduser()
    return _deny_large(file if file.is_absolute() else Path(cwd) / file)


def session_start(payload: dict, home: Path) -> str | None:
    cwd = _cwd(payload)
    text = ("Local semantic search is available: semantic_search finds passages by meaning in folders, files or "
            "pasted text; use grep for exact strings.")
    earlier = journal.count_under(cwd)
    if earlier:
        text += f" search_history lists {earlier} earlier searches in this project, with where the best passage was."
    if _is_antigravity(payload):
        return json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": text}}]})
    return _reply("SessionStart", additionalContext=text)


EVENTS = {"pre-tool-use": pre_tool_use, "session-start": session_start}


def run(event: str, raw: str, home: Path | None = None) -> str | None:
    """The reply to print, or None. Never raises."""
    try:
        if not settings.enabled(HOOKS_FLAG) or event not in EVENTS:
            return None
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            return None
        return EVENTS[event](payload, home or Path.home())
    except Exception as error:  # noqa: BLE001 - fail open
        settings.log_error(f"hook {event}: {type(error).__name__}: {error}")
        return None


def main(event: str) -> int:
    try:
        raw = sys.stdin.read()
    except Exception:  # noqa: BLE001
        raw = ""
    reply = run(event, raw)
    if reply:
        sys.stdout.write(reply + "\n")
    return 0
