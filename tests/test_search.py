"""Behaviour tests. They use the real index and a stand-in re-ranker, so they run in seconds."""
import asyncio
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

CACHE = tempfile.TemporaryDirectory()
os.environ["T3_SEMANTIC_SEARCH_CACHE"] = CACHE.name

import numpy as np  # noqa: E402

from t3_semantic_search import cli, files  # noqa: E402
from t3_semantic_search.engine import MAX_JOINED_CHARS, Engine, Hit, SearchError, extract_lexical_terms, join  # noqa: E402
from t3_semantic_search.chunks import MAX_CHARS  # noqa: E402
from semble.chunking import chunk_source  # noqa: E402


class WordCount:
    """Scores a passage by how many query words it holds."""

    def score(self, query, passages):
        return np.array([sum(word in p.lower() for word in query.lower().split()) for p in passages], dtype=float)


class Chunks(unittest.TestCase):
    def check(self, source, language):
        chunks = chunk_source(source, "f", language)
        self.assertEqual("".join(c.content for c in chunks), source)  # nothing lost, nothing repeated
        self.assertLessEqual(max(len(c.content) for c in chunks), MAX_CHARS)
        lines = source.split("\n")
        for c in chunks:
            self.assertIn(c.content.split("\n")[0], lines[c.start_line - 1])

    def test_asciidoc_keeps_every_line(self):
        self.check("= Title\n\nIntro line.\n\n== One\n" + "Some prose here.\n" * 200 + "\n== Two\n\nident::\n\tStamp it.\n", "asciidoc")

    def test_yaml_keeps_comments(self):
        self.check("# top comment\non:\n  push:\n    # why this branch\n    branches: [main]\n" * 60, "yaml")

    def test_non_ascii_code_keeps_positions(self):
        self.check("".join(f"def f{i}():\n    return 'é漢字 {i}'\n\n" for i in range(150)), "python")

    def test_one_very_long_line_is_split(self):
        self.check("x" * 20000, None)


class Join(unittest.TestCase):
    def test_touching_passages_become_one(self):
        a, b = Hit("f", 1, 3, 1.0, "a\nb\nc\n"), Hit("f", 4, 5, 9.0, "d\ne\n")
        self.assertEqual(join(b, a, 6, 0), Hit("f", 1, 5, 9.0, "a\nb\nc\nd\ne\n"))

    def test_separate_or_long_passages_stay_apart(self):
        a = Hit("f", 1, 3, 1.0, "a\nb\nc\n")
        self.assertIsNone(join(a, Hit("f", 9, 9, 1.0, "z"), 0, 20))
        self.assertIsNone(join(a, Hit("g", 4, 5, 1.0, "z"), 0, 6))
        self.assertIsNone(join(a, Hit("f", 4, 5, 1.0, "z" * MAX_JOINED_CHARS), 0, 6))


class Ranking(unittest.TestCase):
    def test_repeated_and_reversed_blocks_are_source_slices(self):
        for source in ("A" * 750 + "B" * 750 + "C" * 750, "A" * 2250):
            hits = Engine(WordCount()).search("c cc b", text=source)
            self.assertEqual(sum(len(h.content) for h in hits), len(source))
            for hit in hits:
                self.assertIn(hit.content, source)

    def test_whitespace_gap_is_preserved(self):
        source = "A\n" + " " * 2200 + "\nB"
        hits = Engine(WordCount()).search("A B", text=source)
        self.assertEqual(sum(len(h.content) for h in hits), len(source))
        self.assertTrue(all(hit.content in source for hit in hits))

    def test_refill_after_joining(self):
        text = "".join(str(i) + " abc" * 183 + "\n" for i in range(100))
        hits = Engine(WordCount()).search("abc", text=text, top_k=20)
        self.assertEqual(len(hits), 20)
        for h in hits:
            self.assertIn(h.content, text)

    def test_extract_lexical_terms_only_triggers_on_quotes_and_symbols(self):
        self.assertEqual(extract_lexical_terms("where do we refresh expired tokens"), "")
        self.assertEqual(extract_lexical_terms("ignore ___ underscores only"), "")
        self.assertEqual(extract_lexical_terms('find "lock recovery" details'), "lock recovery")
        self.assertEqual(extract_lexical_terms("what calls _plan_hooks or CodeRetriever"), "_plan_hooks CodeRetriever")
        self.assertEqual(extract_lexical_terms("check std::vector and engine.search()"), "std::vector engine.search()")

    def test_first_stage_runs_lexical_pass_only_when_terms_are_extracted(self):
        with unittest.mock.patch("t3_semantic_search.engine._search_sparse", wraps=__import__(
                "t3_semantic_search.engine", fromlist=["_search_sparse"])._search_sparse) as sparse:
            Engine(WordCount()).search("where do we refresh tokens", text="tokens refresh logic here")
            self.assertEqual(sparse.call_count, 1)
            sparse.reset_mock()
            Engine(WordCount()).search('where is "refresh_tokens" called', text="refresh_tokens logic here")
            self.assertEqual(sparse.call_count, 2)


class Kinds(unittest.TestCase):
    def test_kinds(self):
        for path, want in {"docs/guide.md": "docs", "SubmittingPatches": "docs", "src/app.ts": "source",
                           "src/app.test.ts": "secondary", "pkg/app_test.go": "secondary", "vendor/x/y.go": "secondary",
                           "src/latest.py": "source", "src/contest/a.py": "source"}.items():
            self.assertEqual(files.kind(path), want, path)


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / "NOTES").write_text("The walrus committee meets on Tuesdays.\n")
        (self.root / "rules.weird").write_text("The heron quota is seven per pond.\n")
        (self.root / "data.json").write_text('{"walrus": "heron"}\n')
        (self.root / "blob").write_bytes(b"walrus heron\0\0\1")
        (self.root / ".gitignore").write_text("secret.txt\n")
        (self.root / "secret.txt").write_text("The walrus password.\n")
        self.engine = Engine(WordCount())

    def names(self, query, **kwargs):
        return [Path(h.path).name for h in self.engine.search(query, [str(self.root)], top_k=10, **kwargs)]

    def test_switching_content_type_reuses_the_loaded_index(self):
        from t3_semantic_search import engine
        (self.root / "app.py").write_text("walrus = 'committee'\n")
        for content in ("code", "all"):
            self.names("walrus", content=content)
        with unittest.mock.patch.object(engine.SembleIndex, "load_from_disk",
                                        wraps=engine.SembleIndex.load_from_disk) as load:
            for content in ("code", "all", "code"):
                self.names("walrus", content=content)
        self.assertEqual(load.call_count, 0)
        (self.root / "app.py").write_text("heron = 'quota'\n")  # an outdated index is still dropped
        self.assertEqual(self.names("heron", content="code"), ["app.py"])
        self.assertEqual(len(self.engine._indexes), 2)

    def test_any_text_file_is_found_but_not_data_binary_or_ignored(self):
        found = self.names("walrus heron")
        self.assertLessEqual({"NOTES", "rules.weird"}, set(found))
        self.assertFalse({"data.json", "blob", "secret.txt"} & set(found))

    def test_preserved_timestamps_and_binary_transitions(self):
        path = self.root / "example.py"
        path.write_bytes(b"red")
        stamp = path.stat().st_mtime_ns
        for data in (b"red", b"tan", b"a\0b", b"a" * 140000 + b"\0", b"new"):
            path.write_bytes(data)
            os.utime(path, ns=(stamp, stamp))
            if b"\0" in data:
                self.assertNotIn(path.name, self.names("example"))
                with self.assertRaisesRegex(SearchError, "binary"):
                    self.engine.search("example", [str(path)])
            else:
                for target in (path, self.root):
                    hits = self.engine.search("example", [str(target)])
                    self.assertEqual([h.content for h in hits if h.path == str(path)], [data.decode()])

    def test_atomic_replacement_with_original_timestamp(self):
        path = self.root / "NOTES"
        original = path.stat()
        self.engine.search("walrus", [str(self.root), str(path)])
        replacement = self.root / "replacement"
        replacement.write_bytes(path.read_bytes().replace(b"walrus", b"parrot"))
        os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
        replacement.replace(path)
        for target in (self.root, path):
            hit = self.engine.search("parrot", [str(target)])[0]
            self.assertIn("parrot", hit.content)
            self.assertNotIn("walrus", hit.content)

    def test_empty_stdin_does_not_fall_back_to_cwd(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        for stream in ("", "   "):
            with unittest.mock.patch("sys.stdin", io.StringIO(stream)), redirect_stderr(io.StringIO()), \
                    unittest.mock.patch.object(Engine, "_folder", side_effect=AssertionError):
                self.assertEqual(cli.main(["x", "-"]), 1)
            with unittest.mock.patch("sys.stdin", io.StringIO(stream)), redirect_stdout(io.StringIO()) as output, \
                    unittest.mock.patch("t3_semantic_search.engine.Engine", return_value=self.engine):
                self.assertEqual(cli.main(["x", "-", str(self.root / "NOTES")]), 0)
                self.assertIn("walrus", output.getvalue())

    def test_idle_cleanup_drops_cached_models(self):
        import gc
        import weakref
        from semble.index.dense import load_model
        from semble.index.sparse_index import load_sparse_model
        self.names("walrus")
        refs = weakref.ref(load_model()[0]), weakref.ref(load_sparse_model())
        self.engine.release_if_idle(-1)
        gc.collect()
        self.assertTrue(all(ref() is None for ref in refs))

    def test_releasing_one_engine_keeps_the_other_usable(self):
        from concurrent.futures import ThreadPoolExecutor
        other = Engine(WordCount())
        other.search("walrus", [str(self.root)])
        self.names("walrus")
        with ThreadPoolExecutor(max_workers=2) as workers:
            search = workers.submit(other.search, "walrus", [str(self.root)])
            workers.submit(self.engine.release_if_idle, -1).result()
            self.assertIn("walrus", search.result()[0].content)
        self.assertIn("walrus", other.search("walrus", [str(self.root)])[0].content)

    def test_changes_are_seen_by_the_next_search(self):
        self.names("walrus")
        (self.root / "new.md").write_text("The pelican budget doubled.\n")
        self.assertEqual(self.names("pelican budget")[0], "new.md")
        (self.root / "new.md").unlink()
        self.assertNotIn("new.md", self.names("pelican budget"))

    def test_a_data_file_can_be_searched_directly(self):
        self.assertEqual(self.engine.search("walrus", [str(self.root / "data.json")])[0].path, str(self.root / "data.json"))

    def test_pasted_text_and_files_together(self):
        hits = self.engine.search("walrus pelican", [str(self.root / "NOTES")], "One line.\nA pelican lands.\n")
        self.assertEqual({h.path for h in hits}, {"text", str(self.root / "NOTES")})

    def test_still_works_after_memory_was_freed(self):
        self.names("walrus")
        self.engine.release_if_idle(-1)
        self.engine._reranker = WordCount()
        self.assertIn("NOTES", self.names("walrus"))

    def test_bad_requests_say_why(self):
        for args, reason in [((" ", [str(self.root)]), "empty"), (("x",), "path"), (("x", ["/no/such"]), "does not exist"),
                             (("x", [str(self.root / "blob")]), "binary")]:
            with self.assertRaisesRegex(SearchError, reason):
                self.engine.search(*args)


class Mcp(unittest.TestCase):
    def test_the_installed_server_answers_over_stdio(self):
        from mcp import Client, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def run():
            server = StdioServerParameters(command=sys.executable, args=["-m", "t3_semantic_search.cli", "--mcp"],
                                           env={**os.environ})
            async with Client(stdio_client(server)) as client:
                tools = [t.name for t in (await client.list_tools()).tools]
                good = await client.call_tool("semantic_search", {
                    "query": "when does the group get together", "wordings": ["meets on"],
                    "text": "Budget is fixed.\n" * 80 + "The committee meets on Tuesdays.\n" + "Lunch is free.\n" * 80})
                bad = await client.call_tool("semantic_search", {"query": "x", "paths": ["relative/dir"]})
                return tools, good, bad

        tools, good, bad = asyncio.run(run())
        self.assertEqual(tools, ["semantic_search", "search_history", "doctor", "stats", "purge"])
        self.assertIn("meets on Tuesdays", good.content[0].text)
        self.assertTrue(bad.is_error)
        self.assertIn("absolute", bad.content[0].text)

    def test_retry_shares_work_and_consumes_result_or_error(self):
        import threading
        from mcp import Client
        from t3_semantic_search import server

        class Slow(Engine):
            calls = 0

            def search(self, query, *args):
                self.calls += 1
                ready.wait(5)
                if query == "fail":
                    raise SearchError("fixture failure")
                return [Hit("text", 1, 1, 1, "done")]

        async def run():
            engine = Slow()
            async with Client(server.create_server(engine)) as client:
                async def call(query):
                    return await client.call_tool("semantic_search", {"query": query, "text": "y"})

                for i, query in enumerate(("ok", "fail")):
                    ready.clear()
                    first, second = await asyncio.gather(call(query), call(query))
                    for reply in (first, second):
                        self.assertIn("Call again", reply.content[0].text)
                    ready.set()
                    await asyncio.sleep(.05)
                    reply = await call(query)
                    self.assertIn("done" if i == 0 else "fixture failure", reply.content[0].text)
                    self.assertEqual(reply.is_error, bool(i))
                    self.assertEqual(engine.calls, i + 1)
                await call("ok")
                self.assertEqual(engine.calls, 3)

        ready = threading.Event()
        with unittest.mock.patch.object(server, "WAIT_SECONDS", .1):
            asyncio.run(run())

    def test_unclaimed_results_expire_and_queue_is_bounded(self):
        import threading
        from mcp import Client
        from t3_semantic_search import server

        ready = threading.Event()
        engine = unittest.mock.Mock()

        def search(*args):
            ready.wait(5)
            return []

        engine.search.side_effect = search

        async def run():
            async with Client(server.create_server(engine)) as client:
                async def call(query):
                    return await client.call_tool("semantic_search", {"query": query, "text": "y"})

                self.assertIn("Call again", (await call("x")).content[0].text)
                self.assertIn("queue is full", (await call("z")).content[0].text)
                ready.set()
                await asyncio.sleep(.25)
                self.assertIn("No passages", (await call("x")).content[0].text)
                self.assertEqual(engine.search.call_count, 2)

        with unittest.mock.patch.multiple(server, WAIT_SECONDS=.1, RETRY_SECONDS=.05, MAX_JOBS=1):
            asyncio.run(run())

    def test_native_absolute_paths_only(self):
        from mcp import Client
        from t3_semantic_search import server

        async def run():
            engine = unittest.mock.Mock()
            async with Client(server.create_server(engine)) as client:
                for name in ["~unknown-user-for-test/file", "relative", "C:/file" if os.name != "nt" else "/file"]:
                    reply = await client.call_tool("semantic_search", {"query": "x", "paths": [name]})
                    self.assertTrue(reply.is_error)
                    self.assertIn("absolute", reply.content[0].text)
            engine.search.assert_not_called()

        asyncio.run(run())


class Benchmarks(unittest.TestCase):
    def test_custom_models_and_reruns_preserve_previous_results(self):
        import json
        import runpy
        with unittest.mock.patch.object(sys, "path", sys.path.copy()), unittest.mock.patch.object(
                sys, "dont_write_bytecode", True):
            bench = runpy.run_path(str(Path(__file__).resolve().parents[1] / "evals/local/bench.py"))
        with tempfile.TemporaryDirectory() as folder:
            saved = []
            for run, file in enumerate(("a.onnx", "b.onnx", "a.onnx")):
                name = bench["variant_name"]("32m", "cpu", file)
                saved.append(bench["save_run"](Path(folder), {"name": name, "set": "tune1", "run": run}))
            self.assertEqual(len(set(saved)), 3)
            records = [json.loads(p.read_text()) for p in saved]
            self.assertNotEqual(records[0]["name"], records[1]["name"])
            self.assertEqual([r["run"] for r in records], [0, 1, 2])


class OnnxFile(unittest.TestCase):
    def test_int8_only_with_vnni_and_the_setting_wins(self):
        from t3_semantic_search import rerank

        real = rerank.has_vnni
        self.addCleanup(setattr, rerank, "has_vnni", real)
        with unittest.mock.patch.dict(os.environ, {"T3_SEMANTIC_SEARCH_ONNX": ""}):
            rerank.has_vnni = lambda: True
            self.assertEqual(rerank.onnx_file(), "onnx/model_qint8_avx512_vnni.onnx")
            rerank.has_vnni = lambda: False
            self.assertEqual(rerank.onnx_file(), "onnx/model.onnx")
        with unittest.mock.patch.dict(os.environ, {"T3_SEMANTIC_SEARCH_ONNX": "onnx/model_O2.onnx"}):
            self.assertEqual(rerank.onnx_file(), "onnx/model_O2.onnx")


if __name__ == "__main__":
    unittest.main()
