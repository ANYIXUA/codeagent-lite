import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.tools import ToolRegistry
from codeagent_lite.coding.tools import patch as patch_module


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


class PatchFailureTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self._old_cwd = os.getcwd()
        os.chdir(self.repo)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgsign", "false")

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._tmp.cleanup()

    def git(self, *args):
        proc = subprocess.run(
            ["git", *args], cwd=self.repo, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, check=False)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr.decode("utf-8", "replace"))
        return proc.stdout

    def write(self, rel, content):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="")

    def read_bytes(self, rel):
        return (self.repo / rel).read_bytes()

    def commit_all(self, message="base"):
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def build(self):
        self.handler_calls = []
        base = ToolRegistry(root=str(self.repo), sandbox="workspace-write")
        real_patch = base.handler_for_gateway("apply_patch")

        def counting(arguments):
            self.handler_calls.append(arguments)
            return real_patch(arguments)

        registry = ToolRegistry(
            root=str(self.repo), sandbox="workspace-write",
            handlers={"apply_patch": counting})
        self.ledger = Ledger(max_tool_calls=200, session_id="sess-patch-fail")
        self.approver = StubApprover("once")
        self.audit = RecordingAudit()
        return CodingGateway(
            session_id="sess-patch-fail", ledger=self.ledger,
            registry=registry, root=str(self.repo),
            sandbox="workspace-write", full_auto=False,
            approver=self.approver, audit=self.audit)


class PatchWriteFailure(PatchFailureTestCase):
    # TEST-06-10
    def test_io_failure_returns_patch_write_failed_without_retry_or_rollback_and_git_diff_visible(self):
        self.write("first.txt", "one\n")
        self.write("second.txt", "two\n")
        self.commit_all()
        gateway = self.build()

        real_replace = patch_module.atomic_replace
        attempts = []

        def failing_replace(abs_path, data, *, create=False):
            attempts.append((os.path.basename(abs_path), create))
            if len(attempts) == 2:
                raise OSError("SENTINEL raw io failure text")
            return real_replace(abs_path, data, create=create)

        with patch.object(patch_module, "atomic_replace",
                          side_effect=failing_replace):
            obs = gateway.dispatch(ToolRequest(
                "apply_patch", {"edits": [
                    {"path": "first.txt", "old_text": "one\n",
                     "new_text": "ONE\n"},
                    {"path": "second.txt", "old_text": "two\n",
                     "new_text": "TWO\n"},
                ]}, "call_0"))

        self.assertEqual(obs["status"], "error")
        self.assertEqual(obs["code"], "patch_write_failed")
        self.assertIn("git_diff", json.dumps(obs, ensure_ascii=False))
        rendered = json.dumps(obs, ensure_ascii=False)
        self.assertNotIn("SENTINEL", rendered)
        self.assertNotIn("Traceback", rendered)

        # 两个文件各尝试一次：第二个失败后不重试。
        self.assertEqual(len(attempts), 2)
        self.assertEqual(
            [name for name, _ in attempts].count("second.txt"), 1)
        # 处理器只调用一次；预算按 executing 扣一次；失败不建回执。
        self.assertEqual(len(self.handler_calls), 1)
        self.assertEqual(self.ledger.tool_calls_used, 1)
        self.assertEqual(self.ledger.receipts(), [])
        # 不回滚：第一个文件的部分生效可由只读 git_diff 观察到。
        self.assertEqual(self.read_bytes("first.txt"), b"ONE\n")
        self.assertEqual(self.read_bytes("second.txt"), b"two\n")
        diff_obs = gateway.dispatch(ToolRequest("git_diff", {}, "call_1"))
        self.assertEqual(diff_obs["status"], "ok")
        diff_text = diff_obs["data"]["diff"]
        self.assertIn("ONE", diff_text)
        self.assertNotIn("TWO", diff_text)

    # TEST-06-11
    def test_patch_timeout_attempts_once_and_returns_timeout(self):
        self.write("slow.txt", "before\n")
        self.commit_all()
        for exc in (TimeoutError("SENTINEL timeout text"),
                    subprocess.TimeoutExpired("write", 1)):
            with self.subTest(exc=type(exc).__name__):
                gateway = self.build()
                attempts = []

                def timeout_replace(abs_path, data, *, create=False):
                    attempts.append(os.path.basename(abs_path))
                    raise exc

                with patch.object(patch_module, "atomic_replace",
                                  side_effect=timeout_replace):
                    obs = gateway.dispatch(ToolRequest(
                        "apply_patch", {"edits": [
                            {"path": "slow.txt", "old_text": "before\n",
                             "new_text": "after\n"},
                        ]}, "call_0"))

                self.assertEqual(obs["status"], "error")
                self.assertEqual(obs["code"], "timeout")
                rendered = json.dumps(obs, ensure_ascii=False)
                self.assertNotIn("SENTINEL", rendered)
                self.assertNotIn("Traceback", rendered)
                # 只尝试一次，不自动重试、不回滚，预算按 executing 扣一次。
                self.assertEqual(attempts, ["slow.txt"])
                self.assertEqual(self.read_bytes("slow.txt"), b"before\n")
                self.assertEqual(self.ledger.tool_calls_used, 1)
                self.assertEqual(self.ledger.receipts(), [])
                self.assertEqual(len(self.handler_calls), 1)


if __name__ == "__main__":
    unittest.main()
