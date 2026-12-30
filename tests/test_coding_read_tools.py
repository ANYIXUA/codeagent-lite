import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.tools import ToolRegistry, envelope_ok
from codeagent_lite.coding.tools.common import byte_size
from codeagent_lite.coding.tools.read import build_read_handlers


def make_link(link, target):
    """创建目录链接：优先符号链接，Windows 无权限时退回目录联接（junction）。"""
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except OSError:
        pass
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                   check=True, capture_output=True)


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


class ReadToolsTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "repo"
        self.root.mkdir()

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

    def build(self, *, sandbox="workspace-write", handlers=None, wrap_count=False):
        self.calls = []
        real = build_read_handlers(str(self.root), sandbox)
        built = {}
        for name, handler in real.items():
            if wrap_count:
                def make(name=name, handler=handler):
                    def wrapped(arguments):
                        self.calls.append((name, arguments))
                        return handler(arguments)
                    return wrapped
                built[name] = make()
            else:
                built[name] = handler
        if handlers:
            built.update(handlers)
        registry = ToolRegistry(root=str(self.root), sandbox=sandbox,
                                handlers=built)
        ledger = Ledger(max_tool_calls=20, session_id="sess-read")
        gateway = CodingGateway(
            session_id="sess-read", ledger=ledger, registry=registry,
            root=str(self.root), sandbox=sandbox, full_auto=False,
            approver=StubApprover("once"), audit=RecordingAudit(),
        )
        return gateway, ledger

    def call(self, tool, arguments, gateway=None):
        if gateway is None:
            gateway, _ = self.build()
        return gateway.dispatch(ToolRequest(tool, arguments, "call_0"))


class ListFiles(ReadToolsTestCase):
    def test_list_files_sorted_hidden_git_excluded_depth_limit_truncated(self):
        self.write(".hidden.txt", "h")
        self.write("b.txt", "b")
        self.write("a.txt", "a")
        self.write("dir/c.txt", "c")
        self.write("dir/sub/d.txt", "d")
        self.write(".git/config", "git")
        gateway, _ = self.build()

        obs = self.call("list_files", {}, gateway)
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["code"], "ok")
        entries = obs["data"]["entries"]
        self.assertEqual([e["path"] for e in entries],
                         [".hidden.txt", "a.txt", "b.txt", "dir/"])
        self.assertEqual([e["type"] for e in entries],
                         ["file", "file", "file", "dir"])
        self.assertIs(obs["data"]["truncated"], False)
        self.assertEqual(self.call("list_files", {}, gateway), obs)

        depth2 = self.call("list_files", {"depth": 2}, gateway)
        paths = [e["path"] for e in depth2["data"]["entries"]]
        self.assertEqual(paths, [".hidden.txt", "a.txt", "b.txt", "dir/",
                                 "dir/c.txt", "dir/sub/"])
        self.assertFalse(any(".git" in path for path in paths))

        sub = self.call("list_files", {"path": "dir", "depth": 1}, gateway)
        self.assertEqual([e["path"] for e in sub["data"]["entries"]],
                         ["dir/c.txt", "dir/sub/"])

        limited = self.call("list_files", {"limit": 2}, gateway)
        self.assertEqual([e["path"] for e in limited["data"]["entries"]],
                         [".hidden.txt", "a.txt"])
        self.assertIs(limited["data"]["truncated"], True)

    def test_list_files_skips_sensitive_and_does_not_follow_symlink(self):
        self.write(".env", "SECRET=1")
        self.write(".env.example", "EXAMPLE=1")
        self.write("key.pem", "pem")
        self.write(".ssh/config", "ssh")
        self.write("normal.txt", "ok")
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("OUTSIDE_SECRET", encoding="utf-8")
        self.write("inner/target.txt", "inner")
        make_link(self.root / "link_out", outside)
        make_link(self.root / "link_in", self.root / "inner")
        gateway, _ = self.build()

        obs = self.call("list_files", {"depth": 3}, gateway)
        self.assertEqual(obs["status"], "ok")
        entries = {e["path"]: e["type"] for e in obs["data"]["entries"]}
        self.assertNotIn(".env", entries)
        self.assertNotIn("key.pem", entries)
        self.assertNotIn(".ssh/", entries)
        self.assertIn(".env.example", entries)
        self.assertIn("normal.txt", entries)
        self.assertEqual(entries.get("link_out"), "symlink")
        self.assertEqual(entries.get("link_in"), "symlink")
        # 不跟随链接到目标：不出现目标下的文件路径或内容。
        self.assertFalse(any("secret.txt" in path for path in entries))
        self.assertFalse(any(path.startswith("link_in/") for path in entries))
        self.assertNotIn("OUTSIDE_SECRET", json.dumps(obs, ensure_ascii=False))

        # .env.example 仍可读；.env 拒绝。
        ok = self.call("read_file", {"path": ".env.example"}, gateway)
        self.assertEqual(ok["status"], "ok")
        denied = self.call("read_file", {"path": ".env"}, gateway)
        self.assertEqual(denied["code"], "sensitive_file_denied")


class ReadFile(ReadToolsTestCase):
    def test_read_file_default_32kib_and_1000_lines_first_wins(self):
        lines = "".join(f"line {i:04d}\n" for i in range(1200))
        self.write("big.txt", lines)
        self.write("long.txt", "x" * 40000 + "\n")
        gateway, _ = self.build()

        obs = self.call("read_file", {"path": "big.txt"}, gateway)
        self.assertEqual(obs["status"], "ok")
        data = obs["data"]
        self.assertEqual(data["path"], "big.txt")
        self.assertEqual(data["start_line"], 1)
        self.assertEqual(data["end_line"], 1000)
        self.assertEqual(data["total_lines"], 1200)
        self.assertIs(data["truncated"], True)
        self.assertEqual(data["content"], "".join(
            f"line {i:04d}\n" for i in range(1000)))
        self.assertLessEqual(byte_size(obs), 32 * 1024)

        long_obs = self.call("read_file", {"path": "long.txt"}, gateway)
        self.assertEqual(long_obs["status"], "ok")
        long_data = long_obs["data"]
        self.assertEqual(long_data["start_line"], 1)
        self.assertEqual(long_data["end_line"], 1)
        self.assertEqual(long_data["total_lines"], 1)
        self.assertIs(long_data["truncated"], True)
        self.assertLessEqual(byte_size(long_obs), 32 * 1024)
        self.assertLessEqual(len(long_data["content"].encode("utf-8")), 32 * 1024)

    def test_read_file_range_and_original_newlines_preserved(self):
        lf_path = self.write("lf.txt", "one\ntwo\nthree\n")
        crlf_path = self.write("crlf.txt", "one\r\ntwo\r\nthree\r\n")
        gateway, _ = self.build()

        obs = self.call("read_file", {"path": "lf.txt", "start_line": 2,
                                      "end_line": 3}, gateway)
        data = obs["data"]
        self.assertEqual(data["start_line"], 2)
        self.assertEqual(data["end_line"], 3)
        self.assertEqual(data["total_lines"], 3)
        self.assertEqual(data["content"], "two\nthree\n")
        self.assertIs(data["truncated"], False)

        obs = self.call("read_file", {"path": "crlf.txt", "start_line": 2,
                                      "end_line": 2}, gateway)
        data = obs["data"]
        self.assertEqual(data["content"], "two\r\n")
        self.assertIn("\r\n", data["content"])
        self.assertEqual(data["total_lines"], 3)
        self.assertEqual(lf_path.read_bytes(), b"one\ntwo\nthree\n")
        self.assertEqual(crlf_path.read_bytes(), b"one\r\ntwo\r\nthree\r\n")

    def test_read_file_binary_large_invalid_range_errors_and_explicit_small_range(self):
        self.write("bin.dat", b"\x00\x01abc")
        big = "".join(f"{i:09d}\n" for i in range(120000))
        self.assertGreater(len(big.encode("utf-8")), 1024 * 1024)
        self.write("big.txt", big)
        self.write("small.txt", "a\nb\nc\n")
        self.write("subdir/x.txt", "x")
        gateway, _ = self.build()

        binary = self.call("read_file", {"path": "bin.dat"}, gateway)
        self.assertEqual(binary["status"], "error")
        self.assertEqual(binary["code"], "binary_file")

        too_large = self.call("read_file", {"path": "big.txt"}, gateway)
        self.assertEqual(too_large["status"], "error")
        self.assertEqual(too_large["code"], "file_too_large")

        small_range = self.call("read_file", {"path": "big.txt",
                                              "start_line": 1, "end_line": 3},
                                gateway)
        self.assertEqual(small_range["status"], "ok")
        self.assertEqual(small_range["data"]["content"],
                         "000000000\n000000001\n000000002\n")
        self.assertEqual(small_range["data"]["total_lines"], 120000)

        reverse = self.call("read_file", {"path": "small.txt",
                                          "start_line": 3, "end_line": 2},
                            gateway)
        self.assertEqual(reverse["status"], "error")
        self.assertEqual(reverse["code"], "invalid_range")

        out_of_range = self.call("read_file", {"path": "small.txt",
                                               "start_line": 9},
                                 gateway)
        self.assertEqual(out_of_range["status"], "error")
        self.assertEqual(out_of_range["code"], "invalid_range")

        end_out = self.call("read_file", {"path": "small.txt",
                                          "start_line": 1, "end_line": 9},
                            gateway)
        self.assertEqual(end_out["status"], "error")
        self.assertEqual(end_out["code"], "invalid_range")

        missing = self.call("read_file", {"path": "missing.txt"}, gateway)
        self.assertEqual(missing["status"], "error")
        self.assertEqual(missing["code"], "file_not_found")

        directory = self.call("read_file", {"path": "subdir"}, gateway)
        self.assertEqual(directory["status"], "error")
        self.assertEqual(directory["code"], "not_a_file")
        self.assertNotIn("Traceback", json.dumps(binary))

    def test_read_tools_observation_serialized_not_over_32kib_and_envelope_truncation(self):
        for i in range(400):
            self.write(f"d/{i:03d}-{'n' * 80}.txt", "x")
        self.write("huge.txt", "y" * 100000)
        gateway, _ = self.build()

        listing = self.call("list_files", {"path": "d", "limit": 500}, gateway)
        self.assertEqual(listing["status"], "ok")
        self.assertIs(listing["data"]["truncated"], True)
        self.assertLessEqual(byte_size(listing), 32 * 1024)
        json.loads(json.dumps(listing, ensure_ascii=False).encode("utf-8")
                   .decode("utf-8"))

        reading = self.call("read_file", {"path": "huge.txt"}, gateway)
        self.assertEqual(reading["status"], "ok")
        self.assertIs(reading["data"]["truncated"], True)
        self.assertLessEqual(byte_size(reading), 32 * 1024)
        reading["data"]["content"].encode("utf-8")

        missing = self.call("read_file", {"path": "nope.txt"}, gateway)
        self.assertEqual(missing["status"], "error")
        self.assertEqual(missing["code"], "file_not_found")
        self.assertEqual(set(missing), {"status", "code", "data"})

    def test_read_tools_invalid_path_or_sensitive_rejected_before_handler(self):
        self.write(".env", "SECRET=1")
        self.write("a.txt", "a")
        gateway, ledger = self.build(wrap_count=True)
        cases = [
            ("list_files", {"path": "a\x00b"}, "invalid_arguments"),
            ("list_files", {"path": "/etc"}, "out_of_scope"),
            ("list_files", {"path": "../escape"}, "out_of_scope"),
            ("list_files", {"path": ".env"}, "sensitive_file_denied"),
            ("read_file", {"path": "a\x00b"}, "invalid_arguments"),
            ("read_file", {"path": ""}, "invalid_arguments"),
            ("read_file", {"path": "/etc/passwd"}, "out_of_scope"),
            ("read_file", {"path": "../outside.txt"}, "out_of_scope"),
            ("read_file", {"path": ".env"}, "sensitive_file_denied"),
            ("search_text", {"query": "x", "path": "a\x00b"}, "invalid_arguments"),
            ("search_text", {"query": "x", "path": "../escape"}, "out_of_scope"),
            ("search_text", {"query": "x", "path": ".env"}, "sensitive_file_denied"),
        ]
        for tool, arguments, expected in cases:
            with self.subTest(tool=tool, arguments=arguments):
                obs = self.call(tool, arguments, gateway)
                self.assertEqual(obs["status"], "error")
                self.assertEqual(obs["code"], expected)
        self.assertEqual(self.calls, [])
        self.assertEqual(ledger.tool_calls_used, 0)

    def test_read_tools_reject_case_variants_symlink_escape_git_paths_and_glob_escape(self):
        self.write(".ENV", "SECRET=1")
        self.write(".env.local", "SECRET=2")
        self.write("key.PEM", "pem")
        self.write("id_rsa", "key")
        self.write(".SSH/config", "ssh")
        self.write("sub/.git/config", "git")
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("OUTSIDE_SECRET", encoding="utf-8")
        make_link(self.root / "escape", outside)
        gateway, ledger = self.build(wrap_count=True)
        sensitive_paths = [".ENV", ".env.local", "key.PEM", "id_rsa",
                           ".SSH/config", "sub/.git/config"]
        for path in sensitive_paths:
            for tool, arguments in (
                ("list_files", {"path": path}),
                ("read_file", {"path": path}),
                ("search_text", {"query": "x", "path": path}),
            ):
                with self.subTest(tool=tool, path=path):
                    obs = self.call(tool, arguments, gateway)
                    self.assertEqual(obs["status"], "error")
                    self.assertEqual(obs["code"], "sensitive_file_denied")
        for tool, arguments in (
            ("list_files", {"path": "escape"}),
            ("read_file", {"path": "escape/secret.txt"}),
            ("search_text", {"query": "x", "path": "escape/secret.txt"}),
            ("search_text", {"query": "x", "glob": "../*.py"}),
            ("search_text", {"query": "x", "glob": "/etc/*"}),
            ("search_text", {"query": "x", "glob": ".env"}),
        ):
            with self.subTest(tool=tool, arguments=arguments):
                obs = self.call(tool, arguments, gateway)
                self.assertEqual(obs["status"], "error")
                self.assertIn(obs["code"],
                              ("out_of_scope", "sensitive_file_denied"))
        self.assertEqual(self.calls, [])
        self.assertEqual(ledger.tool_calls_used, 0)


if __name__ == "__main__":
    unittest.main()
