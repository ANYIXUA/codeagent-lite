import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import cli, diff as diff_module, runtime
from codeagent_lite.coding.audit import MemoryAudit
from codeagent_lite.coding.providers import MockModel


class WriteModel:
    """在第一次模型调用时写入文件，再给出最终答复（测试会话内改动）。"""

    def __init__(self, action, final_message="done"):
        self.action = action
        self.final_message = final_message
        self.calls = []

    def next(self, context, catalog):
        self.calls.append((context, catalog))
        if len(self.calls) == 1 and self.action is not None:
            self.action()
        return self.final_message


class StubApprover:
    def __init__(self):
        self.calls = []

    def ask(self, pending):
        self.calls.append(pending)
        return "once"


class FinalDiffTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test User")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgsign", "false")
        self._old_cwd = os.getcwd()
        os.chdir(self.repo)
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("CODEAGENT_")}
        env["HOME"] = str(self.home)
        env["USERPROFILE"] = str(self.home)
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        self._env = patch.dict(os.environ, env, clear=True)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        os.chdir(self._old_cwd)
        self._tmp.cleanup()

    def git(self, *args):
        proc = subprocess.run(["git", *args], cwd=self.repo,
                              stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, check=False)
        if proc.returncode != 0:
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

    def commit_all(self, message="base"):
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def snapshot(self):
        files = {}
        for path in sorted(self.repo.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(self.repo).as_posix()
            if rel == ".git" or rel.startswith(".git/"):
                continue
            files[rel] = path.read_bytes()
        return files

    def run_cli(self, argv, model):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli, "build_model", return_value=model):
            code = cli.main_entry(argv, io.StringIO(""), out, err, False)
        return code, out.getvalue(), err.getvalue()

    # TEST-04-09 / AC-04 internal capture
    def test_internal_capture_is_readonly_no_approval_no_tool_charge_but_ledger_event(self):
        self.write("notes.txt", "alpha\n")
        self.commit_all()
        before = self.snapshot()
        audit = MemoryAudit("sid-internal")
        approver = StubApprover()
        model = MockModel(script=["readonly answer"])
        result = runtime.run_exec(
            model, "task", str(self.repo), "workspace-write", False,
            approver=approver,
            audit_factory=lambda sid: audit,
        )

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(approver.calls, [])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(result.diff["session"]["files"], [])
        self.assertEqual(result.diff["baseline"]["status"], [])
        capture_events = [
            event for event in result.ledger
            if event.get("stage") == "final_capture"
        ]
        self.assertEqual(len(capture_events), 1)
        self.assertEqual(capture_events[0]["code"], "ok")
        self.assertEqual(capture_events[0]["charge"], 0)
        self.assertFalse(capture_events[0]["executed"])
        self.assertIsNone(capture_events[0]["dispatch_id"])
        self.assertEqual(capture_events[0]["used"], 0)
        self.assertFalse(any(event["executed"] for event in result.ledger))
        self.assertEqual({event["charge"] for event in result.ledger}, {0})
        captured = [record for record in audit.records
                    if record.get("event") == "diff_captured"
                    and record.get("trigger") == "final_capture"]
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["status"], "ok")

    # TEST-15-06
    def test_capture_failure_stops_diff_unavailable_2_not_completed(self):
        self.write("tracked.txt", "base\n")
        self.commit_all()
        audit = MemoryAudit("sid-fail")
        model = MockModel(script=[
            [{"tool": "apply_patch",
              "arguments": {"edits": [
                  {"path": "created.txt", "create_text": "written\n"}]},
              "call_id": "call_0"}],
            "model finished",
        ])
        with patch.object(diff_module, "run_git",
                          side_effect=FileNotFoundError("git")), \
                patch.object(cli, "build_model", return_value=model), \
                patch.object(cli, "build_audit",
                             side_effect=lambda sid: audit):
            out, err = io.StringIO(), io.StringIO()
            code = cli.main_entry(
                ["exec", "--model", "mock", "--full-auto", "--json", "task"],
                io.StringIO(), out, err, False)

        self.assertEqual(code, 2)
        self.assertEqual(err.getvalue(), "")
        data = json.loads(out.getvalue())
        self.assertEqual(data["status"], "stopped")
        self.assertEqual(data["reason"], "diff_unavailable")
        self.assertEqual(data["exit_code"], 2)
        self.assertNotEqual(data["status"], "completed")
        self.assertTrue((self.repo / "created.txt").exists())
        failed = [event for event in data["ledger"]
                  if event.get("stage") == "final_capture"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["code"], "diff_unavailable")
        self.assertFalse(failed[0]["executed"])
        self.assertEqual(failed[0]["charge"], 0)
        captured = [record for record in audit.records
                    if record.get("event") == "diff_captured"
                    and record.get("trigger") == "final_capture"]
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["status"], "error")
        finished = [record for record in audit.records
                    if record.get("event") == "run_finished"]
        self.assertEqual(finished[-1]["status"], "stopped")
        self.assertEqual(finished[-1]["reason"], "diff_unavailable")

    # TEST-15-07
    def test_final_diff_256kib_truncated_and_sensitive_omitted(self):
        self.write("tracked.txt", "base\n")
        self.write(".env", "BASE=1\n")
        self.write("bin.dat", b"\x00BASE_BIN\n")
        self.commit_all()
        (self.repo / ".env").write_text("BASELINE_SECRET_SENTINEL=1\n",
                                        encoding="utf-8")
        big = ("huge line " + "z" * 90 + "\n") * 3500

        def mutate():
            self.write("tracked.txt", big)
            self.write("secret.key", "SESSION_SECRET_SENTINEL\n")
            self.write("session.bin", b"\x00SESSION_BIN_SENTINEL\n")

        model = WriteModel(mutate, "big diff done")
        code, out, err = self.run_cli(
            ["exec", "--model", "mock", "--json", "task"], model)

        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["status"], "completed")
        diff = data["diff"]
        self.assertIs(diff["truncated"], True)
        session = diff["session"]
        self.assertIs(session["truncated"], True)
        self.assertGreater(len(session["diff"].encode("utf-8")), 0)
        self.assertLessEqual(len(session["diff"].encode("utf-8")), 256 * 1024)
        files = {entry["path"]: entry for entry in session["files"]}
        self.assertIn("tracked.txt", files)
        self.assertIn("session.bin", files)
        self.assertNotIn("secret.key", files)
        self.assertNotIn(".env", files)
        total_bytes = sum(
            len(entry.get("diff", "").encode("utf-8"))
            for entry in session["files"])
        self.assertLessEqual(total_bytes, 256 * 1024)
        self.assertIn("Binary files", files["session.bin"]["diff"])
        self.assertEqual(session["omitted_sensitive"], 1)
        baseline = diff["baseline"]
        self.assertNotIn("diff", baseline)
        self.assertEqual(baseline["summary"]["omitted_sensitive"], 1)
        self.assertIn("bin.dat",
                      [entry["path"] for entry in baseline["status"]])
        for sentinel in ("BASELINE_SECRET_SENTINEL", "SESSION_SECRET_SENTINEL",
                         "SESSION_BIN_SENTINEL", "BASE_BIN"):
            self.assertNotIn(sentinel, out)
        self.assertNotIn(".env", out)
        self.assertNotIn("secret.key", out)
        self.assertEqual(len(data["diff"]["baseline"]["hashes"].get(
            "bin.dat", "")), 64)

    # TEST-15-08
    def test_human_stdout_has_final_message_and_two_diff_sections(self):
        self.write("tracked.txt", "base\n")
        self.write("dirty.txt", "base dirty\n")
        self.commit_all()
        self.write("dirty.txt", "baseline dirty line\n")

        def mutate():
            self.write("created.txt", "hello human content\n")

        model = WriteModel(mutate, "final human reply")
        code, out, err = self.run_cli(
            ["exec", "--model", "mock", "task"], model)

        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("final human reply", out)
        self.assertIn("本次会话改动", out)
        self.assertIn("会话开始前已存在的改动", out)
        self.assertIn("created.txt", out)
        self.assertIn("hello human content", out)
        self.assertIn("dirty.txt", out)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("Traceback", out + err)

    # TEST-15-09
    def test_json_diff_baseline_has_status_summary_hashes_without_full_diff(self):
        self.write("tracked.txt", "base\n")
        self.commit_all()
        self.write("tracked.txt", "baseline dirty line\n")
        expected_hash = hashlib.sha256(b"baseline dirty line\n").hexdigest()
        model = MockModel(script=["done"])
        code, out, err = self.run_cli(
            ["exec", "--model", "mock", "--json", "task"], model)

        self.assertEqual(code, 0, err)
        data = json.loads(out)
        diff = data["diff"]
        self.assertEqual(diff["session"]["files"], [])
        self.assertIs(diff["session"]["truncated"], False)
        self.assertEqual(diff["session"]["omitted_sensitive"], 0)
        baseline = diff["baseline"]
        self.assertEqual([entry["path"] for entry in baseline["status"]],
                         ["tracked.txt"])
        self.assertEqual(baseline["hashes"]["tracked.txt"], expected_hash)
        self.assertEqual(set(baseline["summary"]), {
            "files_changed", "added", "removed", "truncated",
            "omitted_sensitive", "digest",
        })
        self.assertEqual(baseline["summary"]["files_changed"], 1)
        self.assertRegex(baseline["summary"]["digest"], r"^[0-9a-f]{64}$")
        self.assertIs(baseline["summary"]["truncated"], False)
        self.assertIs(baseline["truncated"], False)
        self.assertNotIn("diff", baseline)
        self.assertIs(diff["truncated"], False)
        baseline_json = json.dumps(baseline, ensure_ascii=False)
        self.assertNotIn("diff --git", baseline_json)
        self.assertNotIn("baseline dirty line", out)
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["verifier"]["result"], "no_claim")

    # TEST-15-10
    def test_completed_requires_final_reply_and_captured_diff_even_without_writes(self):
        self.write("tracked.txt", "base\n")
        self.commit_all()
        model = MockModel(script=["read only final reply"])
        code, out, err = self.run_cli(
            ["exec", "--model", "mock", "--json", "task"], model)
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["reason"], "completed")
        self.assertEqual(data["final_message"], "read only final reply")
        self.assertEqual(data["diff"]["session"]["files"], [])
        self.assertEqual(data["diff"]["baseline"]["status"], [])
        self.assertTrue(any(event.get("stage") == "final_capture"
                            for event in data["ledger"]))

        with patch.object(diff_module, "capture_final",
                          side_effect=diff_module.DiffCaptureError(
                              "diff_unavailable")):
            code, out, err = self.run_cli(
                ["exec", "--model", "mock", "--json", "task"],
                MockModel(script=["read only final reply"]))
        self.assertEqual(code, 2)
        data = json.loads(out)
        self.assertEqual(data["status"], "stopped")
        self.assertEqual(data["reason"], "diff_unavailable")
        self.assertEqual(data["exit_code"], 2)
        self.assertNotEqual(data["status"], "completed")


if __name__ == "__main__":
    unittest.main()
