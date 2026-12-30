import json
from pathlib import Path
import tempfile
import unittest

from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.tools import ToolRegistry
from codeagent_lite.coding.tools.common import byte_size
from codeagent_lite.coding.tools.read import build_read_handlers


class RecordingAudit:
    def __init__(self):
        self.events = []

    def append(self, event):
        record = dict(event)
        self.events.append(record)
        return record


class StubApprover:
    def __init__(self, choice="once"):
        self.choice = choice
        self.calls = []

    def ask(self, pending):
        self.calls.append(pending)
        return self.choice


class SearchTextTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel, content):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8", newline="")
        return path

    def build(self):
        handlers = build_read_handlers(str(self.root), "workspace-write")
        registry = ToolRegistry(root=str(self.root), sandbox="workspace-write",
                                handlers=handlers)
        ledger = Ledger(max_tool_calls=20, session_id="sess-search")
        gateway = CodingGateway(
            session_id="sess-search", ledger=ledger, registry=registry,
            root=str(self.root), sandbox="workspace-write", full_auto=False,
            approver=StubApprover("once"), audit=RecordingAudit(),
        )
        return gateway

    def search(self, gateway, **arguments):
        return gateway.dispatch(
            ToolRequest("search_text", arguments, "call_0"))


class SearchText(SearchTextTestCase):
    def test_search_text_literal_case_sensitive_sorted_line_column(self):
        self.write("b.txt", "alpha beta\nBeta alpha alpha\n")
        self.write("a.txt", "alpha\n")
        self.write("regex.txt", "axp\na.p\n")
        gateway = self.build()

        obs = self.search(gateway, query="alpha")
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["code"], "ok")
        matches = obs["data"]["matches"]
        self.assertEqual(
            [(m["path"], m["line"], m["column"]) for m in matches],
            [("a.txt", 1, 1), ("b.txt", 1, 1), ("b.txt", 2, 6),
             ("b.txt", 2, 12)])
        self.assertEqual(matches[0]["text"], "alpha")
        self.assertEqual(matches[1]["text"], "alpha beta")
        self.assertEqual(matches[2]["text"], "Beta alpha alpha")
        self.assertIs(obs["data"]["truncated"], False)

        upper = self.search(gateway, query="ALPHA")
        self.assertEqual(upper["data"]["matches"], [])

        literal = self.search(gateway, query="a.p")
        self.assertEqual([(m["path"], m["line"], m["column"])
                          for m in literal["data"]["matches"]],
                         [("regex.txt", 2, 1)])

    def test_search_text_path_glob_max_results_and_glob_escape_errors(self):
        for rel in ("src/a.py", "src/b.txt", "src/sub/c.py", "docs/d.md"):
            self.write(rel, "needle here\n")
        gateway = self.build()

        scoped = self.search(gateway, query="needle", path="src")
        self.assertEqual([m["path"] for m in scoped["data"]["matches"]],
                         ["src/a.py", "src/b.txt", "src/sub/c.py"])

        py_only = self.search(gateway, query="needle", path="src", glob="*.py")
        self.assertEqual([m["path"] for m in py_only["data"]["matches"]],
                         ["src/a.py", "src/sub/c.py"])

        nested = self.search(gateway, query="needle", glob="src/sub/*.py")
        self.assertEqual([m["path"] for m in nested["data"]["matches"]],
                         ["src/sub/c.py"])

        limited = self.search(gateway, query="needle", max_results=1)
        self.assertEqual(len(limited["data"]["matches"]), 1)
        self.assertIs(limited["data"]["truncated"], True)
        self.assertEqual(limited["data"]["matches"][0]["path"], "docs/d.md")

        all_matches = self.search(gateway, query="needle", max_results=10)
        self.assertEqual(len(all_matches["data"]["matches"]), 4)
        self.assertIs(all_matches["data"]["truncated"], False)

        for arguments, expected in (
            ({"query": ""}, "invalid_query"),
            ({"query": "x" * 201}, "invalid_query"),
            ({"query": "x", "glob": "[abc"}, "invalid_glob"),
            ({"query": "x", "glob": "../*.py"}, "out_of_scope"),
            ({"query": "x", "glob": "/etc/*"}, "out_of_scope"),
            ({"query": "x", "glob": ".env"}, "sensitive_file_denied"),
        ):
            with self.subTest(arguments=arguments):
                obs = self.search(gateway, **arguments)
                self.assertEqual(obs["status"], "error")
                self.assertEqual(obs["code"], expected)

    def test_search_text_skips_binary_sensitive_git_large_and_5000_file_limit(self):
        self.write("normal.txt", "needle normal\n")
        self.write("bin.dat", b"\x00needle binary\n")
        self.write(".env", "needle secret\n")
        self.write(".git/config", "needle git\n")
        self.write("big.txt", "needle\n" + "x" * (1024 * 1024 + 10))
        gateway = self.build()

        obs = self.search(gateway, query="needle")
        self.assertEqual(obs["status"], "ok")
        self.assertEqual([m["path"] for m in obs["data"]["matches"]],
                         ["normal.txt"])
        raw = json.dumps(obs, ensure_ascii=False)
        self.assertNotIn("binary", raw)
        self.assertNotIn("secret", raw)
        self.assertNotIn("git", raw)

        # 5000 文件上限：第 5001 个文件里的匹配不再扫描并标记截断。
        for i in range(5000):
            self.write(f"many/f{i:04d}.txt", "x")
        self.write("many/f5000.txt", "MAGIC")
        limited = self.search(gateway, query="MAGIC", path="many")
        self.assertEqual(limited["status"], "ok")
        self.assertEqual(limited["data"]["matches"], [])
        self.assertIs(limited["data"]["truncated"], True)

    def test_search_text_line_text_500_chars_and_observation_cap(self):
        self.write("long.txt", "needle" + "x" * 1200 + "\n")
        lines = "".join("needle " + ("y" * 400) + "\n" for _ in range(200))
        self.write("many.txt", lines)
        gateway = self.build()

        obs = self.search(gateway, query="needle", path="long.txt")
        match = obs["data"]["matches"][0]
        self.assertEqual(len(match["text"]), 500)
        self.assertTrue(match["text"].startswith("needle"))

        capped = self.search(gateway, query="needle", path="many.txt",
                             max_results=200)
        self.assertEqual(capped["status"], "ok")
        self.assertIs(capped["data"]["truncated"], True)
        self.assertLessEqual(byte_size(capped), 32 * 1024)
        self.assertGreater(len(capped["data"]["matches"]), 0)
        for match in capped["data"]["matches"]:
            self.assertLessEqual(len(match["text"]), 500)

    def test_env_examples_allowed_in_read_tools(self):
        self.write(".env.example", "needle example\n")
        self.write(".env.sample", "needle sample\n")
        self.write(".env", "needle secret\n")
        self.write(".env.local", "needle local\n")
        gateway = self.build()

        listing = gateway.dispatch(ToolRequest("list_files", {}, "call_0"))
        paths = [e["path"] for e in listing["data"]["entries"]]
        self.assertIn(".env.example", paths)
        self.assertIn(".env.sample", paths)
        self.assertNotIn(".env", paths)
        self.assertNotIn(".env.local", paths)

        for rel in (".env.example", ".env.sample"):
            obs = gateway.dispatch(ToolRequest("read_file", {"path": rel}, "call_0"))
            self.assertEqual(obs["status"], "ok")
            self.assertIn("needle", obs["data"]["content"])
        for rel in (".env", ".env.local"):
            obs = gateway.dispatch(ToolRequest("read_file", {"path": rel}, "call_0"))
            self.assertEqual(obs["code"], "sensitive_file_denied")

        found = self.search(gateway, query="needle")
        self.assertEqual([m["path"] for m in found["data"]["matches"]],
                         [".env.example", ".env.sample"])

    def test_binary_detection_nul_or_invalid_utf8(self):
        self.write("nul_head.bin", b"abc\x00needle\n")
        self.write("invalid_utf8.bin", b"\xff\xfe need needle\n")
        self.write("nul_late.txt", b"a" * 9000 + b"\x00needle\n")
        gateway = self.build()

        for rel in ("nul_head.bin", "invalid_utf8.bin"):
            obs = gateway.dispatch(ToolRequest("read_file", {"path": rel}, "call_0"))
            self.assertEqual(obs["status"], "error")
            self.assertEqual(obs["code"], "binary_file")
        late = gateway.dispatch(ToolRequest("read_file", {"path": "nul_late.txt"},
                                            "call_0"))
        self.assertEqual(late["status"], "ok")
        self.assertIn("needle", late["data"]["content"])

        found = self.search(gateway, query="needle")
        self.assertEqual([m["path"] for m in found["data"]["matches"]],
                         ["nul_late.txt"])


if __name__ == "__main__":
    unittest.main()
