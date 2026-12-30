import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import diff as diff_module
from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.tools import ToolRegistry
from codeagent_lite.coding.tools.common import byte_size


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


class GitDiffTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test User")
        self.git("config", "core.autocrlf", "false")

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args, input_bytes=None, check=True):
        proc = subprocess.run(["git", *args], cwd=self.repo,
                              input=input_bytes, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, check=False)
        if check and proc.returncode != 0:
            raise AssertionError(proc.stderr.decode("utf-8", "replace"))
        return proc.stdout

    def write(self, rel, content):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8", newline="")
        return path

    def build(self, root=None):
        root = str(root or self.repo)
        registry = ToolRegistry(root=root, sandbox="workspace-write")
        ledger = Ledger(max_tool_calls=20, session_id="sess-diff")
        gateway = CodingGateway(
            session_id="sess-diff", ledger=ledger, registry=registry,
            root=root, sandbox="workspace-write", full_auto=False,
            approver=StubApprover("once"), audit=RecordingAudit(),
        )
        return gateway

    def diff(self, gateway, **arguments):
        return gateway.dispatch(ToolRequest("git_diff", arguments, "call_0"))


class GitDiff(GitDiffTestCase):
    def test_default_diff_contains_staged_unstaged_and_untracked_content(self):
        self.write("a.txt", "base\n")
        self.write("s.txt", "s0\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.write("a.txt", "base\nunstaged change\n")
        self.write("s.txt", "s1 staged\n")
        self.git("add", "s.txt")
        self.write("u.txt", "untracked content\n")
        gateway = self.build()

        obs = self.diff(gateway)
        self.assertEqual(obs["status"], "ok")
        data = obs["data"]
        diff_text = data["diff"]
        self.assertIn("unstaged change", diff_text)
        self.assertIn("s1 staged", diff_text)
        self.assertIn("untracked content", diff_text)
        self.assertIn("a.txt", diff_text)
        self.assertIn("s.txt", diff_text)
        self.assertIn("u.txt", diff_text)
        self.assertEqual(data["files_changed"], ["a.txt", "s.txt", "u.txt"])
        self.assertEqual(data["omitted_sensitive"], 0)
        self.assertIs(data["truncated"], False)
        self.assertLessEqual(byte_size(obs), 32 * 1024)

    def test_staged_only_excludes_untracked_and_path_filter(self):
        self.write("s.txt", "s0\n")
        self.write("src/x.txt", "x0\n")
        self.write("other/y.txt", "y0\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.write("s.txt", "s1 staged\n")
        self.git("add", "s.txt")
        self.write("s.txt", "s1 staged\ns2 unstaged\n")
        self.write("src/x.txt", "x1\n")
        self.write("other/y.txt", "y1\n")
        self.write("u.txt", "untracked\n")
        gateway = self.build()

        staged = self.diff(gateway, staged=True)
        self.assertEqual(staged["status"], "ok")
        self.assertIn("s1 staged", staged["data"]["diff"])
        self.assertNotIn("s2 unstaged", staged["data"]["diff"])
        self.assertNotIn("untracked", staged["data"]["diff"])
        self.assertEqual(staged["data"]["files_changed"], ["s.txt"])

        filtered = self.diff(gateway, path="src")
        self.assertEqual(filtered["status"], "ok")
        self.assertIn("src/x.txt", filtered["data"]["diff"])
        self.assertNotIn("other/y.txt", filtered["data"]["diff"])
        self.assertNotIn("u.txt", filtered["data"]["diff"])
        self.assertEqual(filtered["data"]["files_changed"], ["src/x.txt"])

        one_file = self.diff(gateway, path="src/x.txt")
        self.assertEqual(one_file["data"]["files_changed"], ["src/x.txt"])

    def test_empty_repo_uses_empty_tree(self):
        self.write("tracked.txt", "tracked content\n")
        self.git("add", "tracked.txt")
        self.write("untracked.txt", "untracked content\n")
        self.assertNotEqual(
            subprocess.run(["git", "rev-parse", "--verify", "HEAD"],
                           cwd=self.repo, capture_output=True).returncode, 0)
        gateway = self.build()

        obs = self.diff(gateway)
        self.assertEqual(obs["status"], "ok")
        self.assertNotEqual(obs["code"], "not_a_repo")
        self.assertIn("tracked content", obs["data"]["diff"])
        self.assertIn("untracked content", obs["data"]["diff"])
        self.assertEqual(obs["data"]["files_changed"],
                         ["tracked.txt", "untracked.txt"])
        again = self.diff(gateway)
        self.assertEqual(again, obs)

        staged = self.diff(gateway, staged=True)
        self.assertIn("tracked content", staged["data"]["diff"])
        self.assertNotIn("untracked content", staged["data"]["diff"])
        self.assertEqual(staged["data"]["files_changed"], ["tracked.txt"])

    def test_sensitive_segments_omitted_and_counted_with_case_variants(self):
        paths = [".ENV", ".env.local", "key.pem", "id_rsa",
                 ".ssh/config", ".env.example"]
        for rel in paths:
            self.write(rel, f"BASE_{rel}\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        secrets = {}
        for rel in paths:
            value = f"SECRET_{rel}_VALUE"
            secrets[rel] = value
            self.write(rel, f"CHANGED_{value}\n")
        gateway = self.build()

        obs = self.diff(gateway)
        self.assertEqual(obs["status"], "ok")
        raw = json.dumps(obs, ensure_ascii=False)
        for rel in (".ENV", ".env.local", "key.pem", "id_rsa",
                    ".ssh/config"):
            self.assertNotIn(secrets[rel], raw)
            self.assertNotIn(f"CHANGED_{secrets[rel]}", obs["data"]["diff"])
        self.assertIn(".env.example", obs["data"]["files_changed"])
        self.assertIn("CHANGED_SECRET_.env.example_VALUE",
                      obs["data"]["diff"])
        self.assertEqual(obs["data"]["omitted_sensitive"], 5)
        self.assertEqual(obs["data"]["files_changed"], [".env.example"])

    def test_binary_file_is_summary_not_body(self):
        self.write("bin.dat", b"\x00\x01BINBODY\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.write("bin.dat", b"\x00\x02NEWBINBODY\n")
        self.write("untracked.bin", b"\x00UNTRACKEDBIN\n")
        gateway = self.build()

        obs = self.diff(gateway)
        self.assertEqual(obs["status"], "ok")
        text = obs["data"]["diff"]
        self.assertIn("bin.dat", text)
        self.assertIn("untracked.bin", text)
        self.assertIn("Binary files", text)
        self.assertNotIn("NEWBINBODY", text)
        self.assertNotIn("UNTRACKEDBIN", text)
        self.assertEqual(obs["data"]["files_changed"],
                         ["bin.dat", "untracked.bin"])
        json.dumps(obs, ensure_ascii=False).encode("utf-8").decode("utf-8")

    def test_external_diff_textconv_and_pager_disabled(self):
        self.write("a.txt", "base\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        marker = self.base / "stub_called.txt"
        stub = self.base / "stub.py"
        stub.write_text(
            "import pathlib, sys\n"
            f"pathlib.Path({str(marker)!r}).write_text('called')\n"
            "sys.stdout.write('')\n",
            encoding="utf-8")
        command = f'"{os.sys.executable}" "{stub}"'
        self.git("config", "diff.external", command)
        self.git("config", "diff.mydriver.textconv", command)
        self.git("config", "core.pager", command)
        self.write(".gitattributes", "*.txt diff=mydriver\n")
        self.git("add", ".gitattributes")
        self.git("commit", "-qm", "attrs")
        self.write("a.txt", "base\nchanged text\n")
        gateway = self.build()

        with patch.dict(os.environ, {"GIT_PAGER": command,
                                     "GIT_EXTERNAL_DIFF": command}):
            obs = self.diff(gateway)
        self.assertEqual(obs["status"], "ok")
        self.assertIn("changed text", obs["data"]["diff"])
        self.assertFalse(marker.exists())

    def test_diff_observation_cap_32kib_with_envelope(self):
        self.write("big.txt", "base\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        added = "".join(f"added line {i:05d} {'z' * 30}\n" for i in range(3000))
        self.write("big.txt", "base\n" + added)
        gateway = self.build()

        obs = self.diff(gateway)
        self.assertEqual(obs["status"], "ok")
        data = obs["data"]
        self.assertIs(data["truncated"], True)
        self.assertLessEqual(byte_size(obs), 32 * 1024)
        self.assertLessEqual(len(data["diff"].encode("utf-8")), 32 * 1024)
        self.assertEqual(data["omitted_sensitive"], 0)
        self.assertEqual(data["files_changed"], ["big.txt"])

    def test_not_repo_git_unavailable_timeout_stable_errors(self):
        plain = self.base / "plain"
        plain.mkdir()
        gateway = self.build(root=plain)
        obs = self.diff(gateway)
        self.assertEqual(obs["status"], "error")
        self.assertEqual(obs["code"], "not_a_repo")

        self.write("a.txt", "base\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        gateway = self.build()
        with patch.object(diff_module, "run_git",
                          side_effect=FileNotFoundError("git")) as mocked:
            obs = self.diff(gateway)
        self.assertEqual(obs["status"], "error")
        self.assertEqual(obs["code"], "git_unavailable")
        self.assertEqual(mocked.call_count, 1)
        self.assertNotIn("Traceback", json.dumps(obs))

        with patch.object(diff_module, "run_git",
                          side_effect=subprocess.TimeoutExpired("git", 1)) as mocked:
            obs = self.diff(gateway)
        self.assertEqual(obs["status"], "error")
        self.assertEqual(obs["code"], "timeout")
        self.assertEqual(mocked.call_count, 1)

    def test_diff_does_not_modify_index_or_worktree(self):
        self.write("a.txt", "a0\n")
        self.write("b.txt", "b0\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.write("a.txt", "a1\n")
        self.git("add", "a.txt")
        self.write("b.txt", "b1\n")
        self.write("u.txt", "u\n")
        index_before = self.git("ls-files", "--stage")
        staged_before = self.git("diff", "--cached", "--name-status")
        files_before = {rel: ((self.repo / rel).read_bytes(),
                              (self.repo / rel).stat().st_mtime_ns)
                        for rel in ("a.txt", "b.txt", "u.txt")}
        gateway = self.build()

        for arguments in ({}, {"staged": True}, {"path": "a.txt"}):
            obs = self.diff(gateway, **arguments)
            self.assertEqual(obs["status"], "ok")

        self.assertEqual(self.git("ls-files", "--stage"), index_before)
        self.assertEqual(self.git("diff", "--cached", "--name-status"),
                         staged_before)
        for rel, (content, mtime) in files_before.items():
            path = self.repo / rel
            self.assertEqual(path.read_bytes(), content)
            self.assertEqual(path.stat().st_mtime_ns, mtime)

    def test_diff_sensitive_symlink_targets_omitted(self):
        self.write("a.txt", "a0\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        sha = self.git("hash-object", "-w", "--stdin",
                       input_bytes=b".env").decode().strip()
        self.git("update-index", "--add", "--cacheinfo", f"120000,{sha},leak")
        self.git("commit", "-qm", "add-symlink")
        sha2 = self.git("hash-object", "-w", "--stdin",
                        input_bytes=b"../outside/secret.txt").decode().strip()
        self.git("update-index", "--add", "--cacheinfo",
                 f"120000,{sha2},leak2")
        self.write("a.txt", "a1 changed\n")
        gateway = self.build()

        default = self.diff(gateway)
        self.assertEqual(default["status"], "ok")
        raw = json.dumps(default, ensure_ascii=False)
        self.assertNotIn(".env", raw)
        self.assertNotIn("outside", raw)
        self.assertEqual(default["data"]["omitted_sensitive"], 1)
        self.assertEqual(default["data"]["files_changed"], ["a.txt"])

        staged = self.diff(gateway, staged=True)
        self.assertEqual(staged["status"], "ok")
        raw_staged = json.dumps(staged, ensure_ascii=False)
        self.assertNotIn("outside", raw_staged)
        self.assertNotIn(".env", raw_staged)
        self.assertEqual(staged["data"]["omitted_sensitive"], 1)


if __name__ == "__main__":
    unittest.main()
