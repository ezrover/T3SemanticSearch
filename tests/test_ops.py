"""Tests for setup, hooks, doctor, journal, upgrade, stats and purge (see SPEC.md).

They need no models, no network and no third-party package, and use a temporary home folder.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

CACHE = tempfile.TemporaryDirectory()
os.environ["T3_SEMANTIC_SEARCH_CACHE"] = CACHE.name
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from t3_semantic_search import agents, cli, doctor, hooks, journal, maintenance, ops_cli, settings  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "hooks"


class Hit:
    def __init__(self, path="/a/b.py", start=3, end=9, content="SECRET-PASSAGE-TEXT"):
        self.path, self.start_line, self.end_line, self.content = path, start, end, content


def fresh_cache(test):
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    patch = unittest.mock.patch.dict(os.environ, {"T3_SEMANTIC_SEARCH_CACHE": folder.name, "T3_SEMANTIC_SEARCH_JOURNAL": "1",
                                                   "T3_SEMANTIC_SEARCH_HOOKS": "1"})
    patch.start()
    test.addCleanup(patch.stop)
    return Path(folder.name)


def fake_home(test):
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    home = Path(folder.name)
    patch = unittest.mock.patch.dict(os.environ, {"APPDATA": str(home / "AppData/Roaming"), "HOME": str(home),
                                                  "USERPROFILE": str(home)})
    patch.start()  # nothing may see the machine's real application folders
    test.addCleanup(patch.stop)
    return home


def command_file(home: Path) -> str:
    path = home / "bin" / f"{settings.NAME}"
    path.parent.mkdir(exist_ok=True)
    path.write_text("#!/bin/sh\n")
    return str(path)


class Settings(unittest.TestCase):
    def test_mask_hides_tokens_and_secret_keys(self):
        text = "ghp_abcdefghijklmnop and password=hunter2 and api_key: abc123 and sk-ABCDEFGHIJKLMN"
        masked = settings.mask(text)
        for leaked in ("ghp_abcdefghijklmnop", "hunter2", "abc123", "sk-ABCDEFGHIJKLMN"):
            self.assertNotIn(leaked, masked)

    def test_mask_leaves_ordinary_paths_readable(self):
        for path in ("/opt/ghost-projects/bin/tool", "/opt/skeleton-app/tool", "/opt/skills-and-tools/tool",
                     "/opt/akiaborealis-notes/tool"):
            self.assertEqual(settings.mask(path), path)

    def test_mask_hides_each_token_format(self):
        body = "A1b2C3d4E5f6G7h8"
        for prefix in ("gho_", "github_" + "pat_", "sk-", "sk_live_", "xoxb-", "AKIA", "AIza"):
            self.assertEqual(settings.mask(f"run {prefix}{body} now"), "run *** now")

    def test_flag(self):
        for value, expected in (("0", False), ("off", False), ("1", True), ("", True)):
            with unittest.mock.patch.dict(os.environ, {"X_FLAG": value}):
                self.assertEqual(settings.enabled("X_FLAG"), expected)


class Journal(unittest.TestCase):
    def setUp(self):
        self.cache = fresh_cache(self)

    def test_records_newest_first_and_filters_by_session(self):
        journal.record("s1", "first", ["w"], ["/a"], 5, [Hit()], 12.4)
        journal.record("s2", "second", [], [], 5, [], 3)
        journal.record("s1", "third", [], ["/a"], 5, [Hit("/c.md", 1, 2)], 7)
        self.assertEqual([e.query for e in journal.recent(10)], ["third", "second", "first"])
        self.assertEqual([e.query for e in journal.recent(10, "s1")], ["third", "first"])
        top = journal.recent(1)[0]
        self.assertEqual((top.best, top.hits, top.millis, top.session), ("/c.md:1-2", 1, 7, "s1"))
        self.assertEqual(journal.recent(3)[2].wordings, ["w"])
        self.assertEqual(journal.recent(2)[1].best, "")

    def test_passage_text_is_never_stored(self):  # JRN-2
        journal.record("s", "q", [], ["/a"], 5, [Hit(content="SECRET-PASSAGE-TEXT")], 1)
        for name in os.listdir(self.cache):
            self.assertNotIn(b"SECRET-PASSAGE-TEXT", (self.cache / name).read_bytes())

    def test_off_means_no_file(self):  # JRN-7
        with unittest.mock.patch.dict(os.environ, {"T3_SEMANTIC_SEARCH_JOURNAL": "0"}):
            journal.record("s", "q", [], [], 5, [], 1)
            self.assertEqual(journal.recent(), [])
        self.assertFalse((self.cache / "journal.db").exists())

    def test_reading_never_creates_the_file(self):
        self.assertEqual(journal.recent(), [])
        self.assertEqual(journal.stats()["total"], 0)
        self.assertFalse((self.cache / "journal.db").exists())

    def test_a_broken_journal_never_raises(self):  # JRN-3
        (self.cache / "journal.db").write_bytes(b"this is not a database" * 100)
        journal.record("s", "q", [], [], 5, [], 1)
        self.assertEqual(journal.recent(), [])
        self.assertEqual(journal.stats()["total"], 0)

    def test_an_unwritable_cache_never_raises(self):
        blocker = self.cache / "blocker"
        blocker.write_text("a file, not a folder")
        with unittest.mock.patch.dict(os.environ, {"T3_SEMANTIC_SEARCH_CACHE": str(blocker / "inside")}):
            journal.record("s", "q", [], [], 5, [], 1)

    def test_old_rows_are_pruned_once_a_day(self):  # JRN-6
        journal.record("s", "recent", [], [], 5, [], 1)
        import sqlite3
        db = sqlite3.connect(self.cache / "journal.db")
        db.execute("INSERT INTO searches (time, session, query, wordings, paths, top_k, hits, best, millis) "
                   "VALUES (?, 's', 'ancient', '[]', '[]', 5, 0, '', 1)", (time.time() - 91 * 86400,))
        db.commit()
        journal.record("s", "again", [], [], 5, [], 1)  # pruned less than a day ago: the old row stays
        self.assertIn("ancient", [e.query for e in journal.recent(10)])
        db.execute("UPDATE meta SET value = ?", (time.time() - 2 * 86400,))
        db.commit()
        db.close()
        journal.record("s", "later", [], [], 5, [], 1)
        self.assertNotIn("ancient", [e.query for e in journal.recent(10)])
        self.assertIn("recent", [e.query for e in journal.recent(10)])

    def test_threads_do_not_lose_rows(self):  # JRN-5
        def write(n):
            for i in range(15):
                journal.record(f"t{n}", f"q{n}-{i}", [], [], 5, [], 1)
        workers = [threading.Thread(target=write, args=(n,)) for n in range(6)]
        [w.start() for w in workers]
        [w.join() for w in workers]
        self.assertEqual(journal.stats()["total"], 90)

    def test_processes_do_not_lose_rows(self):  # JRN-5
        code = ("from t3_semantic_search import journal\n"
                "for i in range(15): journal.record('p', f'q{i}', [], [], 5, [], 1)\n")
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        procs = [subprocess.Popen([sys.executable, "-c", code], env=env, stderr=subprocess.PIPE) for _ in range(4)]
        for p in procs:
            self.assertEqual(p.wait(timeout=60), 0, p.stderr.read())
            p.stderr.close()
        self.assertEqual(journal.stats()["total"], 60)

    def test_count_under_a_project_folder(self):
        journal.record("s", "a", [], ["/proj/src"], 5, [], 1)
        journal.record("s", "b", [], ["/proj"], 5, [], 1)
        journal.record("s", "c", [], ["/projector"], 5, [], 1)
        self.assertEqual(journal.count_under("/proj"), 2)

    def test_stats(self):
        for ms in (10, 30, 20):
            journal.record("s1", "q", [], [], 5, [], ms)
        journal.record("s2", "q", [], [], 5, [], 100)
        stats = journal.stats()
        self.assertEqual((stats["session"], stats["in_session"], stats["total"], stats["today"]), ("s2", 1, 4, 4))
        self.assertEqual((stats["median_ms"], stats["slowest_ms"]), (25, 100))
        self.assertEqual(journal.stats("s1")["in_session"], 3)

    def test_describe(self):
        self.assertEqual(journal.describe([]), "No earlier searches.")
        journal.record("s", "where is X", ["alpha"], ["/a"], 5, [Hit("/a/x.py", 4, 8)], 9)
        text = journal.describe(journal.recent())
        for part in ("where is X", "alpha", "/a/x.py:4-8"):
            self.assertIn(part, text)


def write_json(path: Path, data, indent=2):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=indent) + "\n")


OTHER = {"command": "other", "args": []}
TOML_ORIGINAL = '[model]\nname = "x"\n\n[mcp_servers.other]\ncommand = "other"\nargs = ["-v"]\n'


def seed(home: Path) -> dict[str, bytes]:
    """Give every host an existing config that holds another server, and return the original bytes."""
    for host in agents.HOSTS.values():
        file = host.config(home)
        if host.kind == "toml":
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(TOML_ORIGINAL)
        else:
            write_json(file, {"theme": "dark", host.key: {"other": OTHER}})
    return {h.name: h.config(home).read_bytes() for h in agents.HOSTS.values()}


class Setup(unittest.TestCase):
    def setUp(self):
        self.cache = fresh_cache(self)
        self.home = fake_home(self)
        self.command = command_file(self.home)
        self.backups = self.cache / "backups"

    def plan(self, **kw):
        kw = {"names": None, "hooks": False, "remove": False, **kw}
        return agents.plan(self.home, self.command, kw["names"], kw["hooks"], kw["remove"])

    def actions(self, changes):
        return {c.host: c.action for c in changes}

    def test_only_installed_agents_are_chosen_and_skips_are_named(self):  # SET-1
        (self.home / ".gemini").mkdir()
        actions = self.actions(self.plan())
        self.assertEqual(actions["gemini"], "add")
        self.assertEqual(actions["codex"], "skipped")
        self.assertEqual(sum(a == "add" for a in actions.values()), 1)

    def test_an_unknown_agent_is_refused(self):
        with self.assertRaisesRegex(agents.SetupError, "unknown agent nope"):
            self.plan(names=["nope"])

    def test_round_trip_for_every_host(self):  # SET-2, SET-5, SET-6, SET-7, TST-3
        original = seed(self.home)
        for host in agents.HOSTS.values():
            with self.subTest(host=host.name):
                first = self.plan(names=[host.name])
                self.assertEqual(self.actions(first), {host.name: "add"})
                self.assertEqual(host.config(self.home).read_bytes(), original[host.name])  # a plan writes nothing
                self.assertFalse(agents.apply(first, self.backups).failed)
                state, run = agents.server_state(host, self.home)
                self.assertEqual((state, run), ("present", self.command))
                self.assertEqual(self.actions(self.plan(names=[host.name])), {host.name: "unchanged"})
                if host.kind == "json":
                    saved = json.loads(host.config(self.home).read_text())
                    self.assertEqual(saved["theme"], "dark")
                    self.assertEqual(saved[host.key]["other"], OTHER)
                else:
                    import tomllib
                    saved = tomllib.loads(host.config(self.home).read_text())
                    self.assertEqual(saved["mcp_servers"]["other"]["args"], ["-v"])
                    self.assertEqual(saved["model"]["name"], "x")
                removal = self.plan(names=[host.name], remove=True)
                self.assertEqual(self.actions(removal), {host.name: "remove"})
                self.assertFalse(agents.apply(removal, self.backups).failed)
                self.assertEqual(host.config(self.home).read_bytes(), original[host.name])
                self.assertEqual(self.actions(self.plan(names=[host.name], remove=True)), {host.name: "unchanged"})

    def test_a_changed_command_is_an_update(self):
        host = agents.HOSTS["gemini"]
        seed(self.home)
        agents.apply(self.plan(names=["gemini"]), self.backups)
        other = self.home / "bin2" / settings.NAME
        other.parent.mkdir()
        other.write_text("x")
        changes = agents.plan(self.home, str(other), ["gemini"], False, False)
        self.assertEqual(self.actions(changes), {"gemini": "update"})

    def test_a_missing_file_is_created_and_a_backup_records_that_it_was_absent(self):  # SET-3
        report = agents.apply(self.plan(names=["gemini"]), self.backups)
        self.assertTrue(agents.HOSTS["gemini"].config(self.home).exists())
        meta = json.loads((report.backups[0] / "meta.json").read_text())
        self.assertFalse(meta["existed"])

    def test_backup_holds_the_original_bytes(self):  # SET-3
        original = seed(self.home)
        report = agents.apply(self.plan(names=["qwen"]), self.backups)
        self.assertEqual((report.backups[0] / "original").read_bytes(), original["qwen"])
        self.assertTrue(report.backups[0].name.endswith("-qwen"))

    def test_a_config_that_cannot_be_parsed_is_left_alone(self):  # SET-5
        seed(self.home)
        broken = agents.HOSTS["gemini"].config(self.home)
        broken.write_text("{ not json")
        toml = agents.HOSTS["codex"].config(self.home)
        toml.write_text("[[[ nope")
        before = {p: p.read_bytes() for p in (broken, toml)}
        changes = self.plan(names=["gemini", "codex", "qwen"])
        self.assertEqual(self.actions(changes), {"gemini": "error", "codex": "error", "qwen": "add"})
        agents.apply(changes, self.backups)
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertEqual(agents.server_state(agents.HOSTS["qwen"], self.home)[0], "present")

    def test_wrong_shapes_are_errors_not_crashes(self):
        for body in ('[]', '{"mcpServers": []}'):
            agents.HOSTS["gemini"].config(self.home).parent.mkdir(exist_ok=True)
            agents.HOSTS["gemini"].config(self.home).write_text(body)
            self.assertEqual(self.actions(self.plan(names=["gemini"])), {"gemini": "error"})

    def test_a_failed_write_restores_the_files_already_written(self):  # SET-4, TST-4
        original = seed(self.home)
        changes = self.plan(names=["gemini", "qwen", "kiro"])
        written = []

        def flaky(path, data):
            if len(written) == 2:
                raise OSError("disk full")
            agents.atomic_write(path, data)
            written.append(path)

        report = agents.apply(changes, self.backups, write=flaky)
        self.assertTrue(report.failed)
        for name in ("gemini", "qwen", "kiro"):
            self.assertEqual(agents.HOSTS[name].config(self.home).read_bytes(), original[name])
        self.assertIn("disk full", " ".join(c.note for c in report.changes))

    def test_rollback_deletes_a_file_the_run_created(self):
        changes = self.plan(names=["gemini", "qwen"])
        count = []

        def flaky(path, data):
            if count:
                raise OSError("boom")
            agents.atomic_write(path, data)
            count.append(1)

        self.assertTrue(agents.apply(changes, self.backups, write=flaky).failed)
        self.assertFalse(agents.HOSTS["gemini"].config(self.home).exists())

    def test_the_command_must_exist(self):  # SET-8
        with self.assertRaises(agents.SetupError):
            agents.resolve_command(str(self.home / "missing" / settings.NAME))
        with self.assertRaises(agents.SetupError):
            agents.resolve_command(str(self.home / "bin" / "unrelated"))
        self.assertEqual(agents.resolve_command(self.command), self.command)

    def test_writes_are_atomic_and_leave_no_temporary_file(self):  # SET-9
        target = self.home / "x" / "y.json"
        agents.atomic_write(target, b"{}")
        self.assertEqual(os.listdir(target.parent), ["y.json"])
        original = target.read_bytes()
        with unittest.mock.patch("os.replace", side_effect=OSError("no")):
            with self.assertRaises(OSError):
                agents.atomic_write(target, b"new")
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(os.listdir(target.parent), ["y.json"])

    def test_indentation_is_kept(self):
        write_json(agents.HOSTS["gemini"].config(self.home), {"a": 1}, indent=4)
        agents.apply(self.plan(names=["gemini"]), self.backups)
        self.assertIn('\n    "a"', agents.HOSTS["gemini"].config(self.home).read_text())

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(Path, "home", return_value=self.home), \
                unittest.mock.patch("sys.stderr", err):
            code = ops_cli.run(["setup", "--command", self.command, *argv], out)
        return code, out.getvalue(), err.getvalue()

    def test_cli_dry_run_changes_nothing(self):  # SET-2
        seed(self.home)
        before = {h.name: h.config(self.home).read_bytes() for h in agents.HOSTS.values()}
        code, out, _ = self.run_cli("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("add", out)
        self.assertEqual({h.name: h.config(self.home).read_bytes() for h in agents.HOSTS.values()}, before)
        self.assertFalse(self.backups.exists())

    def test_cli_applies_then_reports_nothing_to_change_and_reminds_to_restart(self):  # SET-6, SET-10
        seed(self.home)
        code, out, _ = self.run_cli("--yes")
        self.assertEqual(code, 0)
        self.assertIn("Restart your agent", out)
        code, out, _ = self.run_cli("--yes")
        self.assertEqual((code, "nothing to change" in out), (0, True))

    def test_cli_remove_takes_the_hooks_out_too(self):  # SET-7, HOOK-6
        hosts = "claude-code,codex,antigravity,gemini"
        self.assertEqual(self.run_cli("--yes", "--hooks", "--agents", hosts)[0], 0)
        self.assertEqual([agents.hook_state(self.home, h)[0] for h in agents.HOOK_HOSTS], ["present"] * 3)
        code, out, _ = self.run_cli("--yes", "--remove", "--agents", hosts)
        self.assertEqual(code, 0)
        self.assertNotIn("only supported", out)
        self.assertEqual([agents.hook_state(self.home, h)[0] for h in agents.HOOK_HOSTS], ["absent"] * 3)
        self.assertEqual([agents.server_state(agents.HOSTS[h], self.home)[0] for h in hosts.split(",")], ["absent"] * 4)

    def test_cli_remove_with_hooks_only_keeps_the_server(self):
        self.run_cli("--yes", "--hooks", "--agents", "claude-code")
        self.assertEqual(self.run_cli("--yes", "--remove", "--hooks-only", "--agents", "claude-code")[0], 0)
        self.assertEqual(agents.hook_state(self.home)[0], "absent")
        self.assertEqual(agents.server_state(agents.HOSTS["claude-code"], self.home)[0], "present")

    def test_cli_skips_a_broken_host_applies_the_rest_and_exits_1(self):  # SET-5
        seed(self.home)
        agents.HOSTS["gemini"].config(self.home).write_text("{ bad")
        code, out, err = self.run_cli("--yes", "--agents", "gemini,qwen")
        self.assertEqual(code, 1)
        self.assertEqual(agents.server_state(agents.HOSTS["qwen"], self.home)[0], "present")
        self.assertIn("gemini", err)

    def test_cli_unknown_agent_exits_1(self):
        code, _, err = self.run_cli("--agents", "nope")
        self.assertEqual(code, 1)
        self.assertIn("unknown agent", err)


class HookSetup(unittest.TestCase):
    def setUp(self):
        self.cache = fresh_cache(self)
        self.home = fake_home(self)
        self.command = command_file(self.home)
        self.file = self.home / ".claude/settings.json"

    def apply(self, remove=False, hooks=True, names=("claude-code",)):
        return agents.apply(agents.plan(self.home, self.command, list(names), hooks, remove), self.cache / "backups")

    def test_install_dedupe_and_remove_keep_other_hooks(self):  # HOOK-6
        mine = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "other-tool"}]}],
                          "Stop": [{"hooks": [{"type": "command", "command": "stop"}]}]}, "model": "x"}
        write_json(self.file, mine)
        original = self.file.read_bytes()
        self.apply()
        saved = json.loads(self.file.read_text())
        commands = [h["command"] for g in saved["hooks"]["PreToolUse"] for h in g["hooks"]]
        self.assertEqual(len(commands), 2)
        self.assertTrue(any(agents.is_ours(c) for c in commands))
        self.assertIn("other-tool", commands)
        self.assertEqual(saved["hooks"]["SessionStart"][0]["hooks"][0]["command"].split()[-2:], ["hook", "session-start"])
        self.assertTrue(next(g for g in saved["hooks"]["PreToolUse"] if g.get("matcher", "").startswith("Read"))["matcher"].startswith("Read|Bash"))
        again = agents.plan(self.home, self.command, ["claude-code"], True, False)
        self.assertEqual({c.host: c.action for c in again}["claude-code hooks"], "unchanged")
        self.apply(remove=True)
        self.assertEqual(self.file.read_bytes(), original)

    def test_hooks_are_only_for_supported_hosts(self):
        changes = agents.plan(self.home, self.command, ["gemini"], True, False)
        skipped = [c for c in changes if c.host == "gemini hooks"]
        self.assertEqual((skipped[0].action, "codex" in skipped[0].note, "antigravity" in skipped[0].note),
                         ("skipped", True, True))

    def test_hooks_only_leaves_every_server_config_alone(self):
        (self.home / ".codex").mkdir()
        (self.home / ".claude").mkdir()
        (self.home / ".gemini/config").mkdir(parents=True)
        changes = agents.plan(self.home, self.command, None, True, False, servers=False)
        self.assertEqual(sorted(c.host for c in changes), ["antigravity hooks", "claude-code hooks", "codex hooks"])
        agents.apply(changes, self.cache / "backups")
        self.assertFalse((self.home / ".claude.json").exists())
        self.assertFalse((self.home / ".codex/config.toml").exists())
        self.assertFalse((self.home / ".gemini/config/mcp_config.json").exists())

    def test_antigravity_hooks_keep_the_users_own_and_remove_cleanly(self):  # HOOK-6
        agy = self.home / ".gemini/config/hooks.json"
        theirs = {
            "lint-checker": {"PostToolUse": [{"matcher": "run_command",
                                              "hooks": [{"type": "command", "command": "./lint.sh"}]}]},
            agents.ANTIGRAVITY_HOOK_NAME: {"PreToolUse": [{"matcher": "run_command",
                                                           "hooks": [{"type": "command", "command": "./user-check.sh"}]}]},
        }
        write_json(agy, theirs)
        original = agy.read_bytes()
        self.apply(names=("antigravity",))
        saved = json.loads(agy.read_text())
        self.assertEqual(saved["lint-checker"], theirs["lint-checker"])
        ours = saved[agents.ANTIGRAVITY_HOOK_NAME]
        self.assertEqual(len(ours["PreToolUse"]), 2)
        self.assertEqual(ours["PreToolUse"][0]["hooks"][0]["command"], "./user-check.sh")
        self.assertEqual(ours["PreToolUse"][1]["matcher"], "read_file|view_file|run_command")
        self.assertEqual(ours["SessionStart"][0]["command"].split()[-2:], ["hook", "session-start"])
        self.assertEqual(agents.hook_state(self.home, "antigravity")[0], "present")
        self.assertEqual({c.action for c in agents.plan(self.home, self.command, ["antigravity"], True, False)
                          if c.host == "antigravity hooks"}, {"unchanged"})
        self.apply(remove=True, names=("antigravity",))
        self.assertEqual(agy.read_bytes(), original)
        self.assertEqual(agents.hook_state(self.home, "antigravity")[0], "absent")

    def test_malformed_antigravity_hooks_file_is_left_alone(self):
        agy = self.home / ".gemini/config/hooks.json"
        agy.parent.mkdir(parents=True)
        for bad in ('{"bad": "not-an-object"}', '{"t3-semantic-search": {"PreToolUse": [{"matcher": "*", "hooks": "oops"}]}}'):
            agy.write_text(bad)
            before = agy.read_bytes()
            changes = agents.plan(self.home, self.command, ["antigravity"], True, False)
            self.assertEqual({c.host: c.action for c in changes}["antigravity hooks"], "error")
            agents.apply(changes, self.cache / "backups")
            self.assertEqual(agy.read_bytes(), before)

    def test_codex_hooks_keep_the_users_own_and_remove_cleanly(self):  # HOOK-6
        codex = self.home / ".codex/hooks.json"
        theirs = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "their-gate", "timeout": 120}]}],
                            "Stop": [{"hooks": [{"type": "command", "command": "stop"}]}]}}
        write_json(codex, theirs)
        original = codex.read_bytes()
        self.apply(names=("codex",))
        saved = json.loads(codex.read_text())
        pre = saved["hooks"]["PreToolUse"]
        self.assertEqual(pre[0], theirs["hooks"]["PreToolUse"][0])
        self.assertEqual(pre[1]["matcher"], agents.SHELL_TOOLS)
        self.assertEqual(saved["hooks"]["Stop"], theirs["hooks"]["Stop"])
        self.assertEqual({c.action for c in agents.plan(self.home, self.command, ["codex"], True, False) if c.host == "codex hooks"}, {"unchanged"})
        self.apply(remove=True, names=("codex",))
        self.assertEqual(codex.read_bytes(), original)

    def test_a_malformed_hooks_file_is_left_alone(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text('{"hooks": {"PreToolUse": "oops"}}')
        before = self.file.read_bytes()
        changes = agents.plan(self.home, self.command, ["claude-code"], True, False)
        self.assertEqual({c.host: c.action for c in changes}["claude-code hooks"], "error")
        agents.apply(changes, self.cache / "backups")
        self.assertEqual(self.file.read_bytes(), before)

    def test_is_ours_ignores_look_alikes(self):
        self.assertTrue(agents.is_ours(f"'{self.command}' hook pre-tool-use"))
        self.assertFalse(agents.is_ours("other hook pre-tool-use"))
        self.assertFalse(agents.is_ours(f"{self.command} search pre-tool-use"))
        self.assertFalse(agents.is_ours(None))


class Hooks(unittest.TestCase):
    def setUp(self):
        self.cache = fresh_cache(self)
        self.home = fake_home(self)
        self.project = self.home / "project"
        self.project.mkdir()
        (self.project / "big.txt").write_text("line of text\n" * 30000)
        (self.project / "small.txt").write_text("tiny\n")
        (self.project / "blob.bin").write_bytes(b"\0" * 400000)
        write_json(self.home / ".claude.json", {"mcpServers": {settings.SERVER: {"command": "x"}}})
        self.paths = {"file": str(self.project / "big.txt"), "small": str(self.project / "small.txt"),
                      "binary": str(self.project / "blob.bin"), "cwd": str(self.project)}

    def fixture(self, name):
        def fill(node):  # after parsing, so a path with backslashes cannot break the JSON
            if isinstance(node, str):
                for key, value in self.paths.items():
                    node = node.replace("{" + key + "}", value)
                return node
            if isinstance(node, list):
                return [fill(item) for item in node]
            if isinstance(node, dict):
                return {key: fill(item) for key, item in node.items()}
            return node

        return fill(json.loads((FIXTURES / f"{name}.json").read_text()))

    def replay(self, name, home=None):
        case = self.fixture(name)
        env = {**os.environ, "HOME": str(home or self.home), "USERPROFILE": str(home or self.home),
               "PYTHONPATH": str(ROOT / "src")}
        started = time.monotonic()
        done = subprocess.run([sys.executable, "-m", "t3_semantic_search.cli", "hook", "pre-tool-use"],
                              input=json.dumps(case["payload"]), text=True, capture_output=True, env=env, timeout=30)
        return case["expect"], done, time.monotonic() - started

    def test_every_fixture_gives_the_expected_decision(self):  # TST-2, HOOK-1, HOOK-2, HOOK-3
        names = sorted(p.stem for p in FIXTURES.glob("*.json"))
        self.assertGreaterEqual(len(names), 20)
        for name in names:
            with self.subTest(fixture=name):
                expect, done, _ = self.replay(name)
                self.assertEqual(done.returncode, 0)
                self.assertEqual(done.stderr, "")  # HOOK-5
                if expect == "allow":
                    self.assertEqual(done.stdout, "")
                elif name.startswith("antigravity-"):
                    out = json.loads(done.stdout)
                    self.assertNotIn("hookSpecificOutput", out)
                    self.assertEqual(out["decision"], "deny")
                    self.assertIn("semantic_search", out["reason"])
                else:
                    out = json.loads(done.stdout)["hookSpecificOutput"]
                    self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))
                    self.assertIn("semantic_search", out["permissionDecisionReason"])

    def test_a_cold_start_is_fast(self):  # HOOK-5
        _, _, seconds = self.replay("read-large")
        self.assertLess(seconds, 1.0)

    def test_no_server_registered_means_allow(self):  # HOOK-3
        empty = fake_home(self)
        expect, done, _ = self.replay("read-large", home=empty)
        self.assertEqual((done.returncode, done.stdout), (0, ""))

    def test_project_scope_and_mcp_json_count_as_registered(self):
        other = fake_home(self)
        write_json(other / ".claude.json", {"projects": {str(self.project): {"mcpServers": {settings.SERVER: {}}}}})
        self.assertTrue(hooks.registered(other, str(self.project)))
        third = fake_home(self)
        write_json(self.project / ".mcp.json", {"mcpServers": {settings.SERVER: {}}})
        self.assertTrue(hooks.registered(third, str(self.project)))
        self.assertFalse(hooks.registered(third, str(third)))

    def test_t3_code_codex_and_antigravity_registrations_count(self):  # HOOK-3
        t3 = fake_home(self)
        write_json(t3 / ".t3/userdata/settings.json", {"theme": "x", "mcpServers": {settings.SERVER: {"command": "c"}}})
        self.assertTrue(hooks.registered(t3, str(t3)))
        codex = fake_home(self)
        (codex / ".codex").mkdir()
        (codex / ".codex/config.toml").write_text('[mcp_servers.semantic-search]\ncommand = "c"\n')
        self.assertTrue(hooks.registered(codex, str(codex)))
        agy = fake_home(self)
        write_json(agy / ".gemini/config/mcp_config.json", {"mcpServers": {settings.SERVER: {"command": "c"}}})
        self.assertTrue(hooks.registered(agy, str(agy)))
        nothing = fake_home(self)
        write_json(nothing / ".t3/userdata/settings.json", {"mcpServers": {"other": {}}})
        self.assertFalse(hooks.registered(nothing, str(nothing)))

    def test_codex_registration_is_read_as_toml_not_as_text(self):  # HOOK-3b
        home = fake_home(self)
        (home / ".codex").mkdir()
        for text, expected in (('[mcp_servers."semantic-search"]\ncommand = "c"\n', True),
                               ('mcp_servers = {semantic-search = {command = "c"}}\n', True),
                               ('# [mcp_servers.semantic-search]\n', False),
                               ('[mcp_servers.semantic-search-old]\ncommand = "c"\n', False),
                               ('mcp_servers = 3\n', False),
                               ('[mcp_servers.semantic-search\n', False)):
            with self.subTest(config=text):
                (home / ".codex/config.toml").write_text(text)
                self.assertEqual(hooks.registered(home, str(home)), expected)

    def test_a_null_project_entry_does_not_hide_mcp_json(self):  # HOOK-3b
        home = fake_home(self)
        write_json(home / ".claude.json", {"projects": {str(home): {"mcpServers": None}}})
        write_json(home / ".mcp.json", {"mcpServers": {settings.SERVER: {}}})
        self.assertTrue(hooks.registered(home, str(home)))

    def test_cat_target_only_accepts_a_plain_single_file_cat(self):
        for command, expected in (("cat a.txt", "a.txt"), ('cat "my file.txt"', "my file.txt"), (["cat", "a.txt"], "a.txt"),
                                  ("cat -n a.txt", None), ("cat a b", None), ("cat a | wc", None), ("cat a > b", None),
                                  ("cat $(x)", None), ("cat *.log", None), ("ls a", None), ("cat", None), (5, None),
                                  ("cat 'unterminated", None), ("cat a; rm b", None)):
            self.assertEqual(hooks.cat_target(command), expected, command)

    def test_cat_target_understands_windows_paths(self):  # HOOK-2b
        for command, expected in ((r"cat C:\data\big.log", r"C:\data\big.log"),
                                  (r'cat "C:\My Files\big.log"', r"C:\My Files\big.log"),
                                  (r"cat C:\a | more", None), (r"cat -n C:\a", None)):
            self.assertEqual(hooks.cat_target(command, windows=True), expected, command)
        self.assertIsNone(hooks.cat_target(r"cat C:\a\b", windows=False))  # on POSIX a backslash is an escape

    def test_garbage_empty_and_wrong_json_never_fail(self):  # HOOK-3
        for raw in ("", "   ", "not json", "[1,2]", "null", '{"tool_name": 5}', '{"tool_name":"Read","tool_input":[]}'):
            with self.subTest(raw=raw):
                env = {**os.environ, "HOME": str(self.home), "PYTHONPATH": str(ROOT / "src")}
                done = subprocess.run([sys.executable, "-m", "t3_semantic_search.cli", "hook", "pre-tool-use"],
                                      input=raw, text=True, capture_output=True, env=env, timeout=30)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def test_an_internal_error_allows_and_logs_one_line(self):  # P1, HOOK-5
        with unittest.mock.patch.object(hooks, "pre_tool_use", side_effect=RuntimeError("bug")), \
                unittest.mock.patch.dict(hooks.EVENTS, {"pre-tool-use": hooks.pre_tool_use}):
            self.assertIsNone(hooks.run("pre-tool-use", '{"tool_name": "Read"}', self.home))
        lines = (self.cache / "hook-errors.log").read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("RuntimeError", lines[0])

    def test_hooks_can_be_switched_off(self):  # HOOK-7
        case = self.fixture("read-large")
        with unittest.mock.patch.dict(os.environ, {"T3_SEMANTIC_SEARCH_HOOKS": "0"}):
            self.assertIsNone(hooks.run("pre-tool-use", json.dumps(case["payload"]), self.home))
            self.assertIsNone(hooks.run("session-start", "{}", self.home))
        self.assertIsNotNone(hooks.run("pre-tool-use", json.dumps(case["payload"]), self.home))

    def test_the_size_limit_can_be_set(self):  # HOOK-2
        case = json.dumps(self.fixture("read-small")["payload"])
        self.assertIsNone(hooks.run("pre-tool-use", case, self.home))
        with unittest.mock.patch.dict(os.environ, {"T3_SEMANTIC_SEARCH_HOOK_BYTES": "3"}):
            self.assertIsNotNone(hooks.run("pre-tool-use", case, self.home))
        with unittest.mock.patch.dict(os.environ, {"T3_SEMANTIC_SEARCH_HOOK_BYTES": "junk"}):
            self.assertIsNone(hooks.run("pre-tool-use", case, self.home))

    def test_a_pdf_is_allowed(self):
        pdf = self.project / "doc.pdf"
        pdf.write_bytes(b"%PDF-1.7\n" + b"text " * 100000)
        payload = {"tool_name": "Read", "tool_input": {"file_path": str(pdf)}, "cwd": str(self.project)}
        self.assertIsNone(hooks.run("pre-tool-use", json.dumps(payload), self.home))

    def test_session_start_names_the_tools_and_counts_earlier_searches(self):  # HOOK-4
        text = json.loads(hooks.run("session-start", json.dumps({"cwd": str(self.project)}), self.home))
        context = text["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(text["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("semantic_search", context)
        self.assertNotIn("earlier searches", context)
        for _ in range(3):
            journal.record("s", "q", [], [str(self.project / "src")], 5, [], 1)
        context = json.loads(hooks.run("session-start", json.dumps({"cwd": str(self.project)}), self.home))[
            "hookSpecificOutput"]["additionalContext"]
        self.assertIn("3 earlier searches", context)
        self.assertEqual(len(context.splitlines()), 1)

    def test_antigravity_session_start_uses_inject_steps(self):  # HOOK-4
        for _ in range(2):
            journal.record("s", "q", [], [str(self.project / "src")], 5, [], 1)
        payload = {"hookEventName": "SessionStart", "conversationId": "c1", "workspacePaths": [str(self.project)]}
        out = json.loads(hooks.run("session-start", json.dumps(payload), self.home))
        self.assertNotIn("hookSpecificOutput", out)
        msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("semantic_search", msg)
        self.assertIn("2 earlier searches", msg)

    def test_antigravity_run_command_prefers_args_cwd(self):
        payload = {
            "hookEventName": "PreToolUse",
            "conversationId": "c1",
            "cwd": str(self.home),
            "toolCall": {"id": "tc-cwd", "name": "run_command",
                         "args": {"CommandLine": "cat big.txt", "Cwd": str(self.project)}},
        }
        out = json.loads(hooks.run("pre-tool-use", json.dumps(payload), self.home))
        self.assertEqual(out["decision"], "deny")
        self.assertIn("semantic_search", out["reason"])


class Light(unittest.TestCase):
    def test_other_commands_do_not_import_the_search_stack(self):  # P5, TST-5
        for argv in (["doctor", "--help"], ["hook", "pre-tool-use"], ["history"], ["stats"], ["setup", "--help"],
                     ["purge", "--help"], ["--version"]):
            with self.subTest(argv=argv):
                code = ("import sys\nfrom t3_semantic_search import cli\n"
                        f"try: cli.main({argv!r})\nexcept SystemExit: pass\n"
                        "bad = [m for m in ('semble', 'numpy', 'onnxruntime', 'scipy', 'tokenizers') if m in sys.modules]\n"
                        "print('HEAVY', bad)\n")
                env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
                done = subprocess.run([sys.executable, "-c", code], input="{}", text=True, capture_output=True,
                                      env=env, timeout=60)
                self.assertIn("HEAVY []", done.stdout, done.stderr)


class Doctor(unittest.TestCase):
    def setUp(self):
        self.cache = fresh_cache(self)
        self.home = fake_home(self)
        self.command = command_file(self.home)

    def rows(self):
        return {(r.id, r.name): r for r in doctor.run_checks(self.home, self.command)}

    def test_every_check_is_reported(self):  # DOC-1 .. DOC-8
        rows = self.rows()
        ids = {i for i, _ in rows}
        self.assertEqual(ids, {f"DOC-{n}" for n in range(1, 9)})
        self.assertIn(rows[("DOC-1", "python")].status, (doctor.PASS, doctor.FAIL))  # depends on this interpreter
        self.assertEqual(rows[("DOC-8", "command")].detail, self.command)
        self.assertEqual(rows[("DOC-7", "journal")].status, doctor.PASS)

    def test_a_corrupt_journal_fails_and_its_fix_works(self):  # DOC-7
        (self.cache / "journal.db").write_bytes(b"not a database" * 200)
        row = self.rows()[("DOC-7", "journal")]
        self.assertEqual(row.status, doctor.FAIL)
        self.assertEqual(ops_cli.run(row.fix.split()[1:], io.StringIO()), 0)
        self.assertEqual(self.rows()[("DOC-7", "journal")].status, doctor.PASS)

    def test_a_locked_journal_is_a_warning_that_does_not_suggest_deleting_it(self):  # DOC-7
        import sqlite3
        journal.record("s", "first", [], [], 5, [], 1)
        blocker = sqlite3.connect(self.cache / "journal.db", isolation_level=None)
        self.addCleanup(blocker.close)
        blocker.execute("PRAGMA locking_mode=EXCLUSIVE")
        blocker.execute("BEGIN EXCLUSIVE")
        blocker.execute("DELETE FROM searches")
        row = self.rows()[("DOC-7", "journal")]
        self.assertEqual(row.status, doctor.WARN)
        self.assertNotIn("purge", row.fix)

    def test_python_range(self):  # DOC-1
        for version, status in (((3, 11, 0), doctor.PASS), ((3, 13, 9), doctor.PASS), ((3, 10, 9), doctor.FAIL),
                                ((3, 14, 0), doctor.FAIL)):
            with unittest.mock.patch.object(doctor, "sys", unittest.mock.Mock(version_info=version)):
                self.assertEqual(self.rows()[("DOC-1", "python")].status, status, version)

    def test_registration_states(self):  # DOC-5
        (self.home / ".gemini").mkdir()
        rows = self.rows()
        self.assertEqual(rows[("DOC-5", "gemini")].status, doctor.WARN)
        self.assertIn("setup --agents gemini", rows[("DOC-5", "gemini")].fix)
        self.assertEqual(rows[("DOC-5", "qwen")].status, doctor.PASS)
        agents.apply(agents.plan(self.home, self.command, ["gemini"], False, False), self.cache / "backups")
        self.assertEqual(self.rows()[("DOC-5", "gemini")].status, doctor.PASS)
        os.remove(self.command)
        self.assertEqual(self.rows()[("DOC-5", "gemini")].status, doctor.FAIL)

    def test_a_broken_host_config_is_a_warning(self):  # DOC-5
        (self.home / ".qwen").mkdir()
        (self.home / ".qwen/settings.json").write_text("{ nope")
        self.assertEqual(self.rows()[("DOC-5", "qwen")].status, doctor.WARN)

    def test_antigravity_doctor_checks_registration_and_hooks(self):  # DOC-5, DOC-6
        (self.home / ".gemini/config").mkdir(parents=True)
        rows = self.rows()
        self.assertEqual(rows[("DOC-5", "antigravity")].status, doctor.WARN)
        self.assertEqual(rows[("DOC-6", "hooks antigravity")].status, doctor.PASS)
        agents.apply(agents.plan(self.home, self.command, ["antigravity"], True, False), self.cache / "backups")
        rows = self.rows()
        self.assertEqual(rows[("DOC-5", "antigravity")].status, doctor.PASS)
        self.assertEqual(rows[("DOC-6", "hooks antigravity")].status, doctor.PASS)
        self.assertEqual(rows[("DOC-6", "hooks antigravity")].detail, "installed")
        os.remove(self.command)
        rows = self.rows()
        self.assertEqual(rows[("DOC-5", "antigravity")].status, doctor.FAIL)
        self.assertEqual(rows[("DOC-6", "hooks antigravity")].status, doctor.FAIL)

    def test_hook_states(self):  # DOC-6
        self.assertEqual(self.rows()[("DOC-6", "hooks claude-code")].status, doctor.PASS)
        agents.apply(agents.plan(self.home, self.command, ["claude-code"], True, False), self.cache / "backups")
        self.assertEqual(self.rows()[("DOC-6", "hooks claude-code")].detail, "installed")
        os.remove(self.command)
        self.assertEqual(self.rows()[("DOC-6", "hooks claude-code")].status, doctor.FAIL)

    @unittest.skipIf(sys.platform == "win32", "the JSON holds escaped backslashes there")
    def test_a_hook_command_written_with_home_is_found(self):  # DOC-6
        agents.apply(agents.plan(self.home, self.command, ["claude-code"], True, False), self.cache / "backups")
        file = self.home / ".claude/settings.json"
        file.write_text(file.read_text().replace(str(self.home), "$HOME"))
        self.assertIn("$HOME", file.read_text())
        self.assertEqual(self.rows()[("DOC-6", "hooks claude-code")].status, doctor.PASS)

    def test_a_missing_command_and_an_unwritable_cache_fail(self):  # DOC-4, DOC-8
        blocker = self.cache / "file"
        blocker.write_text("x")
        with unittest.mock.patch.dict(os.environ, {"T3_SEMANTIC_SEARCH_CACHE": str(blocker / "sub")}):
            rows = {(r.id, r.name): r for r in doctor.run_checks(self.home, str(self.home / "nothing" / settings.NAME))}
        self.assertEqual(rows[("DOC-4", "cache")].status, doctor.FAIL)
        self.assertEqual(rows[("DOC-8", "command")].status, doctor.FAIL)
        self.assertEqual(doctor.exit_code(list(rows.values())), 1)

    def test_models_warn_until_downloaded(self):  # DOC-3
        hub = self.home / "hub"
        with unittest.mock.patch.dict(os.environ, {"HUGGINGFACE_HUB_CACHE": str(hub)}):
            self.assertEqual(self.rows()[("DOC-3", "models")].status, doctor.WARN)
            for model in doctor.MODELS:
                (hub / f"models--{model}/snapshots/abc").mkdir(parents=True)
            self.assertEqual(self.rows()[("DOC-3", "models")].status, doctor.PASS)

    def test_a_missing_package_fails(self):  # DOC-2
        real = doctor.util.find_spec
        with unittest.mock.patch.object(doctor.util, "find_spec", lambda n: None if n == "semble" else real(n)):
            row = self.rows()[("DOC-2", "packages")]
        self.assertEqual(row.status, doctor.FAIL)
        self.assertIn("semble", row.detail)

    def test_secrets_are_masked_and_configs_are_not_dumped(self):  # DOC-9
        (self.home / ".gemini").mkdir()
        write_json(self.home / ".gemini/settings.json", {"mcpServers": {settings.SERVER: {"command": "ghp_abcdefghijklmnopqr"},
                                                                        "other": {"env": {"API_KEY": "topsecretvalue"}}}})
        rendered = doctor.render(doctor.run_checks(self.home, self.command))
        self.assertNotIn("ghp_abcdefghijklmnopqr", rendered)
        self.assertNotIn("topsecretvalue", rendered)

    def test_json_output_and_exit_code(self):  # DOC-10
        out = io.StringIO()
        with unittest.mock.patch.object(Path, "home", return_value=self.home):
            code = ops_cli.run(["doctor", "--json"], out)
        rows = json.loads(out.getvalue())
        self.assertTrue(all({"id", "name", "status", "detail", "fix"} == set(r) for r in rows))
        self.assertEqual(code, 1 if any(r["status"] == "FAIL" for r in rows) else 0)

    def test_the_table_has_a_summary(self):
        text = doctor.render([doctor.Check("DOC-1", "python", "PASS", "3.12"), doctor.Check("DOC-2", "x", "FAIL", "d", "f")])
        self.assertIn("| python | PASS | 3.12 |  |", text)
        self.assertIn("1 failing", text)


class Maintenance(unittest.TestCase):
    def setUp(self):
        self.cache = fresh_cache(self)
        for folder in ("index", "index-v2", "index-v4/abc"):
            (self.cache / folder).mkdir(parents=True)
            (self.cache / folder / "metadata.json").write_text("{}")
            (self.cache / folder / "data.bin").write_bytes(b"x" * 1000)
        (self.cache / "evals").mkdir()
        (self.cache / "evals" / "keep.txt").write_text("keep")
        (self.cache / "backups").mkdir()
        (self.cache / "hook-errors.log").write_text("keep")
        journal.record("s", "q", [], [], 5, [], 1)

    def names(self):
        return sorted(os.listdir(self.cache))

    def test_purge_indexes_touches_only_index_folders(self):  # UPG-3, UPG-5
        message = maintenance.purge("indexes")
        self.assertRegex(message, r"Deleted 3 item\(s\), freed")
        self.assertEqual([n for n in self.names() if n in {"backups", "evals", "hook-errors.log"}],
                         ["backups", "evals", "hook-errors.log"])
        self.assertTrue((self.cache / "evals/keep.txt").exists())
        self.assertFalse(any(n.startswith("index") for n in self.names()))
        self.assertTrue((self.cache / "journal.db").exists())

    def test_purge_journal_only(self):
        maintenance.purge("journal")
        self.assertEqual(journal.recent(), [])
        self.assertTrue((self.cache / "index-v4").exists())

    def test_purge_all(self):
        maintenance.purge("all")
        self.assertEqual(journal.recent(), [])
        self.assertEqual([n for n in self.names() if not n.startswith("journal.db")], ["backups", "evals", "hook-errors.log"])

    @unittest.skipIf(sys.platform == "win32", "symbolic links need extra rights on Windows")
    def test_a_symlinked_index_is_removed_as_a_link_not_followed(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / "precious.txt").write_text("keep me")
        (self.cache / "index-link").symlink_to(outside.name, target_is_directory=True)
        maintenance.purge("indexes")
        self.assertFalse((self.cache / "index-link").exists() or (self.cache / "index-link").is_symlink())
        self.assertEqual((Path(outside.name) / "precious.txt").read_text(), "keep me")

    def test_purge_refuses_a_foreign_or_dangerous_cache(self):  # UPG-3
        with self.assertRaisesRegex(maintenance.PurgeError, "not the configured cache"):
            maintenance.purge_targets("indexes", Path(tempfile.gettempdir()) / "elsewhere")
        with unittest.mock.patch.dict(os.environ, {"T3_SEMANTIC_SEARCH_CACHE": str(Path.home())}):
            with self.assertRaisesRegex(maintenance.PurgeError, "dedicated folder"):
                maintenance.purge_targets("all")
        with self.assertRaises(maintenance.PurgeError):
            maintenance.purge_targets("everything")

    def test_describe_deletes_nothing(self):
        text = maintenance.describe_purge(maintenance.purge_targets("all"))
        self.assertIn("Would delete", text)
        self.assertTrue((self.cache / "index").exists())
        self.assertEqual(maintenance.describe_purge([]), "Nothing to delete.")

    def run_purge(self, *argv, answer=None, tty=False):
        out = io.StringIO()
        with unittest.mock.patch("sys.stdin.isatty", return_value=tty), \
                unittest.mock.patch("builtins.input", return_value=answer or ""):
            code = ops_cli.run(["purge", *argv], out)
        return code, out.getvalue()

    def test_cli_purge_needs_confirmation(self):  # UPG-4
        code, out = self.run_purge("--indexes")
        self.assertEqual(code, 1)
        self.assertTrue((self.cache / "index").exists())
        code, _ = self.run_purge("--indexes", tty=True, answer="n")
        self.assertEqual(code, 1)
        self.assertTrue((self.cache / "index").exists())
        code, out = self.run_purge("--indexes", tty=True, answer="y")
        self.assertEqual(code, 0)
        self.assertFalse((self.cache / "index").exists())
        self.assertIn("freed", out)

    def test_cli_purge_with_yes(self):
        self.assertEqual(self.run_purge("--all", "--yes")[0], 0)
        self.assertEqual(journal.recent(), [])

    def test_stats(self):  # UPG-2
        for ms in (10, 30):
            journal.record("s", "q", [], [], 5, [], ms)
        text = maintenance.stats_text()
        self.assertIn("3 in the latest session", text)
        self.assertIn("median 10 ms, slowest 30 ms", text)
        self.assertIn("3 indexed folders", text)
        self.assertRegex(text, r"cache: [\d.]+ (KB|MB|B)")

    def test_upgrade(self):  # UPG-1
        self.assertEqual(maintenance.upgrade(dry_run=True), (0, "uv tool upgrade t3-semantic-search"))
        code, message = maintenance.upgrade(which=lambda _: None)
        self.assertEqual(code, 1)
        self.assertIn("uv tool upgrade t3-semantic-search", message)
        calls = []

        def run(command, check):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        self.assertEqual(maintenance.upgrade(which=lambda _: "/x/uv", run=run)[0], 0)
        self.assertEqual(calls, [["uv", "tool", "upgrade", "t3-semantic-search"]])
        failing = lambda command, check: subprocess.CompletedProcess(command, 3)  # noqa: E731
        self.assertEqual(maintenance.upgrade(which=lambda _: "/x/uv", run=failing)[0], 3)

    def test_history_command(self):  # JRN-8
        journal.record("s", "find the thing", [], ["/a"], 5, [Hit("/a/t.py", 2, 4)], 5)
        out = io.StringIO()
        ops_cli.run(["history", "-n", "1"], out)
        self.assertIn("/a/t.py:2-4", out.getvalue())
        journal.record("other", "different", [], [], 5, [], 1)
        out = io.StringIO()
        ops_cli.run(["history"], out)
        self.assertNotIn("find the thing", out.getvalue())  # latest session only
        out = io.StringIO()
        ops_cli.run(["history", "--all"], out)
        self.assertIn("find the thing", out.getvalue())


class Regressions(unittest.TestCase):
    """Defects found by an independent review. Each test fails on the code as it was."""

    def setUp(self):
        self.cache = fresh_cache(self)
        self.home = fake_home(self)
        self.command = command_file(self.home)
        self.backups = self.cache / "backups"

    def plan(self, names, **kw):
        return agents.plan(self.home, self.command, names, kw.get("hooks", False), kw.get("remove", False))

    def test_a_file_edited_after_the_plan_is_not_overwritten(self):  # SET-4, P2
        file = agents.HOSTS["gemini"].config(self.home)
        write_json(file, {"x": 1})
        changes = self.plan(["gemini", "qwen"])
        write_json(file, {"x": 1, "added_meanwhile": True})
        report = agents.apply(changes, self.backups)
        self.assertTrue(report.failed)
        self.assertIn("added_meanwhile", file.read_text())
        self.assertNotIn(settings.SERVER, file.read_text())
        self.assertFalse(agents.HOSTS["qwen"].config(self.home).exists())

    @unittest.skipIf(sys.platform == "win32", "symbolic links need extra rights on Windows")
    def test_a_symlinked_config_stays_a_link_and_the_target_is_edited(self):  # SET-9
        real = self.home / "dotfiles" / "settings.json"
        write_json(real, {"a": 1})
        link = agents.HOSTS["gemini"].config(self.home)
        link.parent.mkdir(parents=True)
        link.symlink_to(real)
        agents.apply(self.plan(["gemini"]), self.backups)
        self.assertTrue(link.is_symlink())
        self.assertIn(settings.SERVER, real.read_text())
        agents.apply(self.plan(["gemini"], remove=True), self.backups)
        self.assertTrue(link.is_symlink())
        self.assertEqual(json.loads(real.read_text()), {"a": 1, "mcpServers": {}})

    def test_an_entry_the_user_customised_is_kept(self):  # SET-5, SET-6
        host = agents.HOSTS["claude-code"]
        mine = host.entry(self.command)
        mine["env"] = {"HF_HOME": "/models"}
        write_json(host.config(self.home), {host.key: {settings.SERVER: mine}})
        self.assertEqual({c.action for c in self.plan(["claude-code"])}, {"unchanged"})
        other = self.home / "bin2" / settings.NAME
        other.parent.mkdir()
        other.write_text("x")
        agents.apply(agents.plan(self.home, str(other), ["claude-code"], False, False), self.backups)
        saved = json.loads(host.config(self.home).read_text())[host.key][settings.SERVER]
        self.assertEqual((saved["command"], saved["env"]), (str(other), {"HF_HOME": "/models"}))

    def test_json_style_is_kept_through_setup_and_remove(self):  # P3
        host = agents.HOSTS["gemini"]
        styles = {
            "crlf-compact": b'{"theme":"dark","mcpServers":{"other":{"command":"o"}}}\r\n',
            "tab": b'{\n\t"theme": "dark",\n\t"mcpServers": {\n\t\t"other": {\n\t\t\t"command": "o"\n\t\t}\n\t}\n}\n',
            "escapes": b'{\n  "name": "caf\\u00e9",\n  "mcpServers": {}\n}\n',
            "no-final-newline": b'{\n  "theme": "dark",\n  "mcpServers": {}\n}',
            "crlf-indented": b'{\r\n    "theme": "dark",\r\n    "mcpServers": {}\r\n}\r\n',
        }
        for name, original in styles.items():
            with self.subTest(style=name):
                host.config(self.home).parent.mkdir(parents=True, exist_ok=True)
                host.config(self.home).write_bytes(original)
                agents.apply(self.plan(["gemini"]), self.backups)
                changed = host.config(self.home).read_bytes()
                self.assertEqual(b"\r\n" in changed, b"\r\n" in original)
                self.assertEqual(changed.endswith(b"\n"), original.endswith(b"\n"))
                agents.apply(self.plan(["gemini"], remove=True), self.backups)
                self.assertEqual(host.config(self.home).read_bytes(), original)

    def test_toml_forms_that_cannot_be_edited_are_errors_not_silent_successes(self):  # SET-7
        host = agents.HOSTS["codex"]
        forms = {
            "dotted": '[mcp_servers]\nsemantic-search.command = "x"\nsemantic-search.args = ["--mcp"]\n',
            "inline": '[mcp_servers]\nsemantic-search = { command = "x", args = ["--mcp"] }\n',
            "single-quoted": "[mcp_servers.'semantic-search']\ncommand = 'x'\nargs = ['--mcp']\n",
        }
        for name, text in forms.items():
            with self.subTest(form=name):
                host.config(self.home).parent.mkdir(parents=True, exist_ok=True)
                host.config(self.home).write_text(text)
                removal = self.plan(["codex"], remove=True)
                if name == "single-quoted":
                    self.assertEqual(removal[0].action, "remove")
                    agents.apply(removal, self.backups)
                    self.assertEqual(agents.server_state(host, self.home)[0], "absent")
                else:
                    self.assertEqual(removal[0].action, "error")
                    self.assertEqual(self.plan(["codex"])[0].action, "error")
                    self.assertEqual(host.config(self.home).read_text(), text)

    def test_toml_final_newline_is_restored(self):  # P3
        file = agents.HOSTS["codex"].config(self.home)
        file.parent.mkdir(parents=True, exist_ok=True)
        for before in (b"a = 1", b"a = 1\n", b"a = 1\n\n", b"a = 1\r\n", b"a = 1\r\nb = 2", b"a = 1\n  ", b"a = 1 # note",
                       b"[mcp_servers.other]\ncommand = \"x\""):
            with self.subTest(before=before):
                file.write_bytes(before)
                self.assertFalse(agents.apply(self.plan(["codex"]), self.backups).failed)
                self.assertEqual(agents.server_state(agents.HOSTS["codex"], self.home)[0], "present")
                self.assertEqual(self.plan(["codex"])[0].action, "unchanged")
                self.assertFalse(agents.apply(self.plan(["codex"], remove=True), self.backups).failed)
                self.assertEqual(file.read_bytes(), before)

    def test_toml_remove_keeps_the_newline_before_a_hand_written_entry(self):  # P3
        file = agents.HOSTS["codex"].config(self.home)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b'a = 1\n[mcp_servers.semantic-search]\nargs = ["--mcp"]\ncommand = "x"\n')
        agents.apply(self.plan(["codex"], remove=True), self.backups)
        self.assertEqual(file.read_bytes(), b"a = 1\n")

    def test_toml_remove_keeps_the_comment_of_the_next_table(self):  # SET-7
        host = agents.HOSTS["codex"]
        text = ('[mcp_servers.semantic-search]\ncommand = "x"\nargs = ["--mcp"]\n\n'
                '# the other server, kept\n[mcp_servers.other]\ncommand = "o"\n')
        host.config(self.home).parent.mkdir(parents=True)
        host.config(self.home).write_text(text)
        agents.apply(self.plan(["codex"], remove=True), self.backups)
        self.assertEqual(host.config(self.home).read_text(), '# the other server, kept\n[mcp_servers.other]\ncommand = "o"\n')

    def test_a_toml_update_keeps_the_users_other_keys(self):  # SET-5
        host = agents.HOSTS["codex"]
        old = ('[mcp_servers.semantic-search]\ncommand = "/old/path"\nargs = ["--mcp"]\n'
               'startup_timeout_sec = 30\n\n[mcp_servers.semantic-search.env]\nHF_HOME = "/models"\n')
        host.config(self.home).parent.mkdir(parents=True)
        host.config(self.home).write_text(old)
        agents.apply(self.plan(["codex"]), self.backups)
        import tomllib
        saved = tomllib.loads(host.config(self.home).read_text())["mcp_servers"][settings.SERVER]
        self.assertEqual((saved["command"], saved["startup_timeout_sec"], saved["env"]),
                         (self.command, 30, {"HF_HOME": "/models"}))

    def test_a_failed_rollback_names_the_folder_with_the_original(self):  # SET-4
        write_json(agents.HOSTS["gemini"].config(self.home), {"a": 1})
        changes = self.plan(["gemini", "qwen"])
        calls = []

        def flaky(path, data):
            if calls:
                raise OSError("disk full")
            agents.atomic_write(path, data)
            calls.append(1)

        with unittest.mock.patch.object(agents, "atomic_write", side_effect=OSError("restore refused")):
            report = agents.apply(changes, self.backups, write=lambda p, d: (_ for _ in ()).throw(OSError("x"))
                                  if calls else (calls.append(1), Path(p).parent.mkdir(parents=True, exist_ok=True),
                                                 Path(p).write_bytes(d))[-1])
        note = next(c.note for c in report.changes if c.host == "gemini")
        self.assertIn("ROLLBACK FAILED", note)
        folder = note.rsplit("in ", 1)[1]
        self.assertTrue(folder.endswith("-gemini"))
        self.assertEqual(json.loads((Path(folder) / "original").read_text()), {"a": 1})

    def test_the_session_start_hook_is_silent_when_the_journal_is_corrupt(self):  # HOOK-5
        (self.cache / "journal.db").write_bytes(b"not a database" * 200)
        env = {**os.environ, "HOME": str(self.home), "PYTHONPATH": str(ROOT / "src")}
        done = subprocess.run([sys.executable, "-m", "t3_semantic_search.cli", "hook", "session-start"],
                              input=json.dumps({"cwd": str(self.home)}), text=True, capture_output=True, env=env, timeout=30)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("semantic_search", done.stdout)

    def test_a_locked_journal_does_not_hold_a_search_up(self):  # JRN-3
        import sqlite3
        journal.record("s", "first", [], [], 5, [], 1)
        blocker = sqlite3.connect(self.cache / "journal.db", isolation_level=None)
        blocker.execute("BEGIN EXCLUSIVE")
        try:
            started = time.monotonic()
            journal.record("s", "blocked", [], [], 5, [], 1)
            self.assertLess(time.monotonic() - started, 4)
            self.assertEqual([e.query for e in journal.recent()], ["first"])  # the blocked row was dropped, quietly
        finally:
            blocker.rollback()
            blocker.close()
        journal.record("s", "after", [], [], 5, [], 1)
        self.assertEqual([e.query for e in journal.recent()], ["after", "first"])

    def test_purge_ignores_files_and_folders_that_hold_no_index(self):  # UPG-3
        (self.cache / "index.html").write_text("a page")
        (self.cache / "index-notes").mkdir()
        (self.cache / "index-notes" / "todo.txt").write_text("mine")
        (self.cache / "index-v4" / "abc").mkdir(parents=True)
        (self.cache / "index-v4" / "abc" / "metadata.json").write_text("{}")
        self.assertEqual([t.path.name for t in maintenance.purge_targets("indexes")], ["index-v4"])
        maintenance.purge("indexes")
        self.assertTrue((self.cache / "index.html").exists())
        self.assertTrue((self.cache / "index-notes" / "todo.txt").exists())

    def test_purging_the_journal_keeps_the_file_other_servers_may_have_open(self):  # UPG-3
        journal.record("s", "q", [], [], 5, [], 1)
        maintenance.purge("journal")
        self.assertTrue((self.cache / "journal.db").exists())
        self.assertEqual(journal.recent(), [])
        journal.record("s", "again", [], [], 5, [], 1)
        self.assertEqual(len(journal.recent()), 1)

    def test_a_corrupt_journal_can_be_purged(self):
        (self.cache / "journal.db").write_bytes(b"junk" * 500)
        maintenance.purge("journal")
        self.assertFalse((self.cache / "journal.db").exists())

    def test_model_cache_variable_order_and_partial_downloads(self):  # DOC-3
        first, second = self.home / "first", self.home / "second"
        for hub in (first, second):
            for model in doctor.MODELS:
                (hub / f"models--{model}/snapshots/abc").mkdir(parents=True)
        (second / f"models--{doctor.MODELS[0]}/blobs").mkdir()
        (second / f"models--{doctor.MODELS[0]}/blobs/x.incomplete").write_text("")
        with unittest.mock.patch.dict(os.environ, {"HF_HUB_CACHE": str(first), "HUGGINGFACE_HUB_CACHE": str(second)}):
            self.assertEqual(doctor.hub_cache(), first)
            self.assertTrue(doctor.downloaded(first / f"models--{doctor.MODELS[0]}"))
        self.assertFalse(doctor.downloaded(second / f"models--{doctor.MODELS[0]}"))

    def test_doctor_reads_a_hook_command_with_a_quote_in_its_path(self):  # DOC-6
        odd = self.home / "it's here"
        odd.mkdir()
        command = odd / settings.NAME
        command.write_text("x")
        if sys.platform == "win32":
            self.skipTest("quoting differs on Windows")
        agents.apply(agents.plan(self.home, str(command), ["claude-code"], True, False), self.backups)
        row = {r.name: r for r in doctor.run_checks(self.home, str(command))}["hooks claude-code"]
        self.assertEqual(row.status, doctor.PASS)
        os.remove(command)
        self.assertEqual({r.name: r for r in doctor.run_checks(self.home, str(command))}["hooks claude-code"].status, doctor.FAIL)


class SecondRound(unittest.TestCase):
    """Defects found in the second independent review."""

    def setUp(self):
        self.cache = fresh_cache(self)
        self.home = fake_home(self)
        self.command = command_file(self.home)
        self.backups = self.cache / "backups"

    def plan(self, names, **kw):
        return agents.plan(self.home, self.command, names, kw.get("hooks", False), kw.get("remove", False))

    def test_purging_a_locked_journal_leaves_the_file_alone(self):  # UPG-4
        import sqlite3
        journal.record("s", "q", [], [], 5, [], 1)
        blocker = sqlite3.connect(self.cache / "journal.db", isolation_level=None)
        blocker.execute("BEGIN EXCLUSIVE")
        try:
            with self.assertRaisesRegex(maintenance.PurgeError, "in use by another process"):
                maintenance.purge("journal")
            self.assertTrue((self.cache / "journal.db").exists())
        finally:
            blocker.rollback()
            blocker.close()
        self.assertEqual(len(journal.recent()), 1)  # nothing was lost
        maintenance.purge("journal")
        self.assertEqual(journal.recent(), [])

    def test_numbers_and_duplicate_keys_that_cannot_be_written_back_are_refused(self):  # SET-5
        host = agents.HOSTS["gemini"]
        host.config(self.home).parent.mkdir(parents=True)
        for body in ('{"a": 1e400, "mcpServers": {}}', '{"a": 1, "a": 2, "mcpServers": {}}'):
            with self.subTest(body=body):
                host.config(self.home).write_text(body)
                changes = self.plan(["gemini"])
                self.assertEqual(changes[0].action, "error")
                agents.apply(changes, self.backups)
                self.assertEqual(host.config(self.home).read_text(), body)

    def test_a_large_integer_survives(self):
        host = agents.HOSTS["gemini"]
        host.config(self.home).parent.mkdir(parents=True)
        host.config(self.home).write_text('{"id": 123456789012345678901234567890, "mcpServers": {}}')
        agents.apply(self.plan(["gemini"]), self.backups)
        self.assertIn("123456789012345678901234567890", host.config(self.home).read_text())

    def test_unreadable_and_odd_config_paths_are_reported_not_raised(self):  # SET-5
        gemini, qwen, kiro = (agents.HOSTS[n].config(self.home) for n in ("gemini", "qwen", "kiro"))
        gemini.mkdir(parents=True)  # a folder where the file should be
        qwen.parent.mkdir(parents=True)
        qwen.symlink_to(self.home / "nowhere") if sys.platform != "win32" else None
        changes = {c.host: c for c in self.plan(["gemini", "qwen", "kiro"])}
        self.assertEqual(changes["gemini"].action, "error")
        self.assertIn("folder", changes["gemini"].note)
        if sys.platform != "win32":
            self.assertEqual(changes["qwen"].action, "error")
            self.assertIn("broken link", changes["qwen"].note)
        self.assertEqual(changes["kiro"].action, "add")

    @unittest.skipIf(sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs a user who is refused")
    def test_a_config_that_cannot_be_read_is_an_error(self):  # SET-5
        file = agents.HOSTS["gemini"].config(self.home)
        write_json(file, {"a": 1})
        file.chmod(0)
        self.addCleanup(file.chmod, 0o600)
        self.assertEqual(self.plan(["gemini", "qwen"])[0].action, "error")

    def test_the_same_checks_apply_to_the_hooks_file(self):
        file = self.home / ".claude/settings.json"
        file.mkdir(parents=True)
        changes = agents.plan(self.home, self.command, ["claude-code"], True, False)
        self.assertEqual({c.host: c.action for c in changes}["claude-code hooks"], "error")

    def test_a_toml_command_with_a_trailing_comment_is_updated(self):  # SET-5
        host = agents.HOSTS["codex"]
        host.config(self.home).parent.mkdir(parents=True)
        host.config(self.home).write_text('[mcp_servers.semantic-search]\ncommand = "/old"  # mine\nargs = ["--mcp"]\n')
        agents.apply(self.plan(["codex"]), self.backups)
        self.assertEqual(agents.server_state(host, self.home), ("present", self.command))

    def test_a_multi_line_toml_value_is_refused_not_mangled(self):
        host = agents.HOSTS["codex"]
        host.config(self.home).parent.mkdir(parents=True)
        text = '[mcp_servers.semantic-search]\ncommand = "/old"\nargs = [\n  "--mcp",\n]\n'
        host.config(self.home).write_text(text)
        changes = self.plan(["codex"])
        self.assertEqual(changes[0].action, "error")
        agents.apply(changes, self.backups)
        self.assertEqual(host.config(self.home).read_text(), text)

    def test_index_detection_does_not_walk_deep_trees(self):
        deep = self.cache / "index-v7"
        for level in range(30):
            deep = deep / "d"
        deep.mkdir(parents=True)
        (deep / "metadata.json").write_text("{}")
        self.assertEqual(maintenance.purge_targets("indexes"), [])  # only the depths semble uses count

    def test_indexes_at_the_depths_semble_uses_are_found(self):
        for path in ("index/hash/index-all/metadata.json", "index-v5/hash/metadata.json", "index-v6/metadata.json"):
            file = self.cache / path
            file.parent.mkdir(parents=True)
            file.write_text("{}")
        self.assertEqual([t.path.name for t in maintenance.purge_targets("indexes")], ["index", "index-v5", "index-v6"])
        self.assertEqual(maintenance.indexed_folders(self.cache), 3)


class CommandLine(unittest.TestCase):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch("sys.stdout", out), unittest.mock.patch("sys.stderr", err):
            try:
                code = cli.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def test_version(self):  # CLI-1
        code, out, _ = self.run_main("--version")
        self.assertEqual((code, out.strip()), (0, f"t3-semantic-search {settings.version()}"))

    def test_every_subcommand_has_help(self):  # CLI-3
        for name in ops_cli.SUBCOMMANDS:
            with self.subTest(command=name):
                code, out, _ = self.run_main(name, "--help")
                self.assertEqual(code, 0)
                self.assertIn(f"t3-semantic-search {name}", out)

    def test_the_search_help_lists_the_other_commands(self):
        _, out, _ = self.run_main("--help")
        for name in ("setup", "doctor", "upgrade", "stats", "history", "purge"):
            self.assertIn(name, out)

    def test_pipes_carry_utf8_whatever_the_locale(self):  # CLI-4
        home = fake_home(self)
        big = home / "日本.txt"
        big.write_text("line\n" * 100, encoding="utf-8")
        write_json(home / ".mcp.json", {"mcpServers": {settings.SERVER: {}}})
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "T3_SEMANTIC_SEARCH_HOOK_BYTES": "10",
               "T3_SEMANTIC_SEARCH_CACHE": str(home / "cache")}
        env.pop("PYTHONIOENCODING", None)

        windows_pipes = ("import io, sys\n"  # what Python sets up on a Windows machine with a Western locale
                         "sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding='cp1252')\n"
                         "sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='cp1252')\n")

        def run(code, sent):
            return subprocess.run([sys.executable, "-c", windows_pipes + code], input=sent.encode(), capture_output=True, env=env, timeout=30)

        payload = json.dumps({"tool_name": "Read", "tool_input": {"file_path": str(big)}, "cwd": str(home)},
                             ensure_ascii=False)
        hook = run("from t3_semantic_search import cli; cli.main(['hook', 'pre-tool-use'])", payload)
        self.assertIn("deny", hook.stdout.decode(), hook.stderr)
        # A search over piped text, with a stand-in engine that returns the text it was given.
        search = run("import sys, types\n"
                     "from dataclasses import make_dataclass\n"
                     "Hit = make_dataclass('Hit', ['path', 'start_line', 'end_line', 'score', 'content'])\n"
                     "Engine = type('Engine', (), {'search': lambda self, q, p, text, *rest: [Hit('text', 1, 1, 1.0, text)]})\n"
                     "sys.modules['t3_semantic_search.engine'] = types.SimpleNamespace(Engine=Engine, SearchError=ValueError)\n"
                     "from t3_semantic_search import cli\n"
                     "sys.exit(cli.main(['q', '-']))", "arrow → 日本")
        self.assertEqual(search.returncode, 0, search.stderr)
        self.assertIn("arrow → 日本", search.stdout.decode("utf-8"))

    def test_double_dash_makes_a_subcommand_word_a_query(self):  # CLI-2
        import types
        seen = []

        class FakeEngine:
            def search(self, query, paths, text, top_k, content, wordings):
                seen.append((query, paths))
                return []

        fake = types.SimpleNamespace(Engine=FakeEngine, SearchError=ValueError)
        with unittest.mock.patch.dict(sys.modules, {"t3_semantic_search.engine": fake}), \
                unittest.mock.patch.object(ops_cli, "run", side_effect=AssertionError("ran a subcommand")):
            self.assertEqual(self.run_main("--", "doctor", "x")[0], 0)
            self.assertEqual(self.run_main("--", "-foo", "x")[0], 0)
        self.assertEqual(seen, [("doctor", ["x"]), ("-foo", ["x"])])

    def test_a_query_that_is_not_a_subcommand_still_needs_a_query_or_mcp(self):  # CLI-2
        code, _, err = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("give a query", err)


if __name__ == "__main__":
    unittest.main()
