"""The MCP side of the operations layer (SPEC.md, MCP-1 to MCP-4, JRN-8, UPG-4). Needs the full install."""
import asyncio
import io
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

CACHE = tempfile.TemporaryDirectory()
os.environ["T3_SEMANTIC_SEARCH_CACHE"] = CACHE.name

import numpy as np  # noqa: E402
from mcp import Client  # noqa: E402

from t3_semantic_search import cli, journal, server  # noqa: E402
from t3_semantic_search.engine import Engine  # noqa: E402

NEW_TOOLS = ["search_history", "doctor", "stats", "purge"]


class WordCount:
    def score(self, query, passages):
        return np.array([sum(w in p.lower() for w in query.lower().split()) for p in passages], dtype=float)


class Tools(unittest.TestCase):
    def setUp(self):
        self.cache = Path(CACHE.name)
        for old in self.cache.glob("journal.db*"):
            old.unlink()
        self.engine = Engine(WordCount())

    def call(self, *calls):
        async def run():
            async with Client(server.create_server(self.engine)) as client:
                return [await client.call_tool(name, args) for name, args in calls]
        return asyncio.run(run())

    def test_tool_surface_and_budget(self):  # MCP-1, MCP-2, MCP-4
        async def run():
            async with Client(server.create_server(self.engine)) as client:
                return (await client.list_tools()).tools
        tools = asyncio.run(run())
        self.assertEqual([t.name for t in tools], ["semantic_search", *NEW_TOOLS])
        self.assertLess(sum(len(t.description or "") for t in tools if t.name in NEW_TOOLS), 1200)
        search = tools[0].input_schema["properties"]
        self.assertEqual(set(search), {"query", "wordings", "paths", "text", "top_k", "content"})

    def test_instructions_mention_history(self):  # MCP-3
        self.assertIn("search_history", server.INSTRUCTIONS)

    def test_a_search_is_remembered_and_listed(self):  # JRN-1, JRN-4, JRN-8
        text = "Budget is fixed.\n" * 20 + "The committee meets on Tuesdays.\n" + "Lunch is free.\n" * 20
        search, history, everything = self.call(
            ("semantic_search", {"query": "committee meets", "text": text}),
            ("search_history", {}), ("search_history", {"session": "all", "limit": 5}))
        self.assertIn("meets on Tuesdays", search.content[0].text)
        self.assertIn("committee meets", history.content[0].text)
        self.assertIn("text:", history.content[0].text)
        self.assertIn("committee meets", everything.content[0].text)
        self.assertNotIn("meets on Tuesdays", history.content[0].text)  # locations only
        entry = journal.recent(1)[0]
        self.assertEqual((len(entry.session), entry.hits > 0), (8, True))

    def test_another_session_is_not_in_current_scope(self):
        journal.record("someone-else", "elsewhere", [], [], 5, [], 1)
        current, everything = self.call(("search_history", {}), ("search_history", {"session": "all"}))
        self.assertNotIn("elsewhere", current.content[0].text)
        self.assertIn("elsewhere", everything.content[0].text)

    def test_a_failed_search_is_not_recorded(self):
        bad = self.call(("semantic_search", {"query": "x", "paths": ["/no/such/folder"]}))[0]
        self.assertTrue(bad.is_error)
        self.assertEqual(journal.recent(), [])

    def test_purge_describes_until_confirmed(self):  # UPG-4
        (self.cache / "index-v9").mkdir(exist_ok=True)
        (self.cache / "index-v9" / "metadata.json").write_text("{}")
        first, second = self.call(("purge", {}), ("purge", {"confirm": True}))
        self.assertIn("confirm=true", first.content[0].text)
        self.assertIn("Would delete", first.content[0].text)
        self.assertIn("Deleted", second.content[0].text)
        self.assertFalse((self.cache / "index-v9").exists())

    def test_purge_unconfirmed_deletes_nothing(self):
        (self.cache / "index-v8").mkdir(exist_ok=True)
        (self.cache / "index-v8" / "metadata.json").write_text("{}")
        self.call(("purge", {}))
        self.assertTrue((self.cache / "index-v8").exists())
        (self.cache / "index-v8" / "metadata.json").unlink()
        (self.cache / "index-v8").rmdir()

    def test_purge_does_not_wait_forever_for_a_running_search(self):
        import threading
        (self.cache / "index-v7").mkdir(exist_ok=True)
        (self.cache / "index-v7" / "metadata.json").write_text("{}")
        held, release = threading.Event(), threading.Event()

        def hold():
            with self.engine._lock:
                held.set()
                release.wait(10)

        thread = threading.Thread(target=hold)
        thread.start()
        held.wait(5)
        try:
            with unittest.mock.patch.object(server, "PURGE_WAIT_SECONDS", 0.2):
                text = self.call(("purge", {"confirm": True}))[0].content[0].text
        finally:
            release.set()
            thread.join()
        self.assertIn("still running", text)
        self.assertTrue((self.cache / "index-v7").exists())
        (self.cache / "index-v7" / "metadata.json").unlink()
        (self.cache / "index-v7").rmdir()

    def test_the_agent_tool_cannot_delete_the_journal(self):
        journal.record("s", "keep me", [], [], 5, [], 1)
        bad = self.call(("purge", {"what": "journal", "confirm": True}))[0]
        self.assertTrue(bad.is_error or "keep me" in journal.describe(journal.recent()))
        self.assertEqual(len(journal.recent()), 1)

    def test_stats_and_doctor_answer(self):
        stats, doctor = self.call(("stats", {}), ("doctor", {}))
        self.assertIn("searches:", stats.content[0].text)
        self.assertIn("| Check | Status |", doctor.content[0].text)

    def test_the_command_line_records_its_searches(self):  # JRN-1, JRN-4
        with unittest.mock.patch("sys.stdin", io.StringIO("The committee meets on Tuesdays.\n")), \
                unittest.mock.patch("sys.stdout", io.StringIO()), \
                unittest.mock.patch("t3_semantic_search.engine.Engine", return_value=self.engine):
            self.assertEqual(cli.main(["committee", "-", "-w", "meets"]), 0)
        entry = journal.recent(1)[0]
        self.assertEqual((entry.session, entry.query, entry.wordings), ("cli", "committee", ["meets"]))

    def test_the_command_line_records_absolute_paths(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / "a.txt").write_text("The committee meets on Tuesdays.\n")
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(folder.name)
        with unittest.mock.patch("sys.stdout", io.StringIO()), \
                unittest.mock.patch("t3_semantic_search.engine.Engine", return_value=self.engine):
            self.assertEqual(cli.main(["committee", "."]), 0)
        self.assertEqual(journal.recent(1)[0].paths, [str(Path(folder.name).resolve())])
        self.assertEqual(journal.count_under(str(Path(folder.name).resolve())), 1)


if __name__ == "__main__":
    unittest.main()
