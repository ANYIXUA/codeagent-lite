import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import diff as diff_module, runtime
from codeagent_lite.coding.audit import (
    AuditWriter,
    MemoryAudit,
    read_records,
    verify_chain,
)
from codeagent_lite.coding.output import json_object, render_human, render_json
from codeagent_lite.coding.providers import MockModel
from codeagent_lite.coding.tools import ToolRegistry, envelope_ok

PATCH_ARGS = {"edits": [{"path": "a.txt", "old_text": "x",
                         "new_text": "y"}]}
CMD_ARGS = {"command": "python", "args": ["-m", "unittest"]}
GIT_STATUS_ARGS = {"command": "git", "args": ["status"]}


class VerifierTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test User")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgsign", "false")
        self.write("a.txt", "x\n")
        self.commit_all()

    def tearDown(self):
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

    def commit_all(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "base")

    def command_handler(self, exit_code=0, timed_out=False):
        calls = []

        def handler(arguments):
            calls.append(arguments)
            return envelope_ok({
                "exit_code": exit_code,
                "timed_out": timed_out,
                "stdout": "",
                "stderr": "",
            })
        handler.calls = calls
        return handler

    def run_runtime(self, script, *, handlers=None, audit=None,
                    full_auto=True, sandbox="workspace-write"):
        audit = audit if audit is not None else MemoryAudit("sid-verifier")
        registry = ToolRegistry(root=str(self.repo), sandbox=sandbox,
                                handlers=handlers or {})
        model = MockModel(script=script)
        result = runtime.run_exec(
            model, "task", str(self.repo), sandbox, full_auto,
            approver=None,
            audit_factory=lambda sid: audit,
            registry=registry,
        )
        return result, model, audit

    def assert_verifier_event(self, audit):
        events = [record for record in audit.records
                  if record.get("event") == "verifier_result"]
        self.assertEqual(len(events), 1)
        return events[0]

    # TEST-23-01
    def test_no_completion_claim_completed_semantics_unchanged(self):
        result, model, audit = self.run_runtime(["已完成查看"])
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.reason, "completed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.verifier["result"], "no_claim")
        self.assertFalse(result.verifier["claim"])
        self.assertEqual(result.verifier["missing_evidence"], [])
        event = self.assert_verifier_event(audit)
        self.assertEqual(event["result"], "no_claim")
        self.assertEqual(len(model.calls), 1)
        self.assertTrue(any(record.get("event") == "diff_captured"
                            and record.get("trigger") == "final_capture"
                            and record.get("status") == "ok"
                            for record in audit.records))

    # TEST-23-02
    def test_claim_with_patch_then_passing_test_and_captured_diff_completes(self):
        cmd = self.command_handler(exit_code=0)
        script = [
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            [{"tool": "run_command", "arguments": CMD_ARGS,
              "call_id": "call_1"}],
            "已修复",
        ]
        result, model, audit = self.run_runtime(
            script, handlers={"run_command": cmd})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.reason, "completed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.final_message, "已修复")
        self.assertTrue(result.verifier["claim"])
        self.assertEqual(result.verifier["result"], "verified")
        self.assertEqual(result.verifier["missing_evidence"], [])
        self.assertEqual(result.verifier["last_patch_dispatch_id"], 1)
        self.assertEqual(result.verifier["last_test_dispatch_id"], 2)
        self.assertEqual(result.verifier["last_test_exit_code"], 0)
        self.assertTrue(result.verifier["diff_captured"])
        event = self.assert_verifier_event(audit)
        self.assertEqual(event["result"], "verified")
        captured = [record for record in audit.records
                    if record.get("event") == "diff_captured"
                    and record.get("trigger") == "final_capture"]
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["status"], "ok")
        patch_finished = [
            record for record in audit.records
            if record.get("event") == "tool_finished"
            and record.get("tool") == "apply_patch"
        ][0]
        test_finished = [
            record for record in audit.records
            if record.get("event") == "tool_finished"
            and record.get("tool") == "run_command"
        ][0]
        self.assertLess(patch_finished["seq"], test_finished["seq"])
        self.assertEqual(len(model.calls), 3)
        data = json.loads(render_json(result))
        self.assertEqual(data["verifier"]["result"], "verified")

    # TEST-23-03
    def test_claim_without_run_command_stops_unverified_2_and_lists_missing_evidence(self):
        result, model, audit = self.run_runtime(["tests pass"])
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.reason, "unverified")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.final_message, "tests pass")
        self.assertTrue(result.verifier["claim"])
        self.assertEqual(result.verifier["result"], "unverified")
        self.assertIn("missing_test_pass",
                      result.verifier["missing_evidence"])
        self.assertTrue(result.verifier["diff_captured"])
        event = self.assert_verifier_event(audit)
        self.assertEqual(event["result"], "unverified")
        self.assertIn("missing_test_pass", event["missing_evidence"])
        data = json.loads(render_json(result))
        self.assertEqual(data["verifier"]["result"], "unverified")
        self.assertIn("missing_test_pass",
                      data["verifier"]["missing_evidence"])
        human = render_human(result)
        self.assertIn("missing_test_pass", human)
        self.assertNotIn("completed", human)
        self.assertEqual(len(model.calls), 1)

    # TEST-23-04
    def test_claim_with_last_test_failed_stops_unverified_2(self):
        cmd = self.command_handler(exit_code=1)
        script = [
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            [{"tool": "run_command", "arguments": CMD_ARGS,
              "call_id": "call_1"}],
            "测试通过",
        ]
        result, _, audit = self.run_runtime(
            script, handlers={"run_command": cmd})
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.reason, "unverified")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.verifier["result"], "unverified")
        self.assertIn("last_test_failed",
                      result.verifier["missing_evidence"])
        self.assertEqual(result.verifier["last_test_exit_code"], 1)
        event = self.assert_verifier_event(audit)
        self.assertIn("last_test_failed", event["missing_evidence"])
        human = render_human(result)
        self.assertIn("last_test_failed", human)
        self.assertNotIn("completed", human)

    # TEST-23-05
    def test_claim_with_passing_test_before_last_patch_stops_unverified_2(self):
        cmd = self.command_handler(exit_code=0)
        script = [
            [{"tool": "run_command", "arguments": CMD_ARGS,
              "call_id": "call_0"}],
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_1"}],
            "已修复",
        ]
        result, _, audit = self.run_runtime(
            script, handlers={"run_command": cmd})
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.reason, "unverified")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.verifier["result"], "unverified")
        self.assertIn("missing_test_pass",
                      result.verifier["missing_evidence"])
        self.assertEqual(result.verifier["last_patch_dispatch_id"], 2)
        event = self.assert_verifier_event(audit)
        self.assertIn("missing_test_pass", event["missing_evidence"])

    # TEST-23-06
    def test_claim_with_git_status_exit_zero_is_not_test_evidence(self):
        cmd = self.command_handler(exit_code=0)
        script = [
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            [{"tool": "run_command", "arguments": GIT_STATUS_ARGS,
              "call_id": "call_1"}],
            "tests pass",
        ]
        result, _, audit = self.run_runtime(
            script, handlers={"run_command": cmd})
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.reason, "unverified")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.verifier["result"], "unverified")
        self.assertIn("missing_test_pass",
                      result.verifier["missing_evidence"])
        self.assertIsNone(result.verifier["last_test_dispatch_id"])
        self.assertIsNone(result.verifier["last_test_exit_code"])
        event = self.assert_verifier_event(audit)
        self.assertIn("missing_test_pass", event["missing_evidence"])

    # TEST-23-07
    def test_claim_patterns_chinese_english_case_insensitive_detected(self):
        cases = [
            ("测试通过", True),
            ("测试全部通过", True),
            ("已修复", True),
            ("tests pass", True),
            ("ALL TESTS PASS", True),
            ("nothing claimed here", False),
        ]
        for message, expected_claim in cases:
            with self.subTest(message=message):
                audit = MemoryAudit("sid-claim")
                result, _, _ = self.run_runtime([message], audit=audit)
                self.assertEqual(result.verifier["claim"], expected_claim)
                event = self.assert_verifier_event(audit)
                self.assertEqual(event["claim"], expected_claim)
                if expected_claim:
                    self.assertEqual(result.verifier["result"], "unverified")
                    self.assertEqual(result.status, "stopped")
                    self.assertEqual(result.exit_code, 2)
                else:
                    self.assertEqual(result.verifier["result"], "no_claim")
                    self.assertEqual(result.status, "completed")
                    self.assertEqual(result.exit_code, 0)

    # TEST-23-08
    def test_verifier_result_audit_event_recorded_for_no_claim_verified_unverified(self):
        audit_dir = self.tmp / "audit"
        sentinel_env = {"CODEAGENT_LITE_MODEL_API_KEY": "SENTINEL_API_KEY"}
        with patch.dict(os.environ, sentinel_env):
            # no_claim
            writer1 = AuditWriter(audit_dir / "s1.jsonl", "sid-1")
            result1, _, _ = self.run_runtime(
                ["plain reply"], audit=writer1)
            self.assertEqual(result1.verifier["result"], "no_claim")

            # verified（使用带哨兵的补丁正文，确认不进审计）
            self.write("a.txt", "SENTINEL_OLD_BODY\n")
            patch_sentinel = {"edits": [{
                "path": "a.txt",
                "old_text": "SENTINEL_OLD_BODY\n",
                "new_text": "SENTINEL_NEW_BODY\n",
            }]}
            cmd = self.command_handler(exit_code=0)
            writer2 = AuditWriter(audit_dir / "s2.jsonl", "sid-2")
            result2, _, _ = self.run_runtime(
                [
                    [{"tool": "apply_patch", "arguments": patch_sentinel,
                      "call_id": "call_0"}],
                    [{"tool": "run_command", "arguments": CMD_ARGS,
                      "call_id": "call_1"}],
                    "tests pass SENTINEL_REPLY",
                ],
                handlers={"run_command": cmd}, audit=writer2)
            self.assertEqual(result2.verifier["result"], "verified")

            # unverified
            writer3 = AuditWriter(audit_dir / "s3.jsonl", "sid-3")
            result3, _, _ = self.run_runtime(
                ["已修复 SENTINEL_REPLY"], audit=writer3)
            self.assertEqual(result3.verifier["result"], "unverified")

        expected = [("s1", "no_claim"), ("s2", "verified"),
                    ("s3", "unverified")]
        for label, value in expected:
            path = audit_dir / f"{label}.jsonl"
            records = read_records(path)
            self.assertTrue(verify_chain(records).valid)
            verifier_events = [record for record in records
                               if record.get("event") == "verifier_result"]
            self.assertEqual(len(verifier_events), 1)
            event = verifier_events[0]
            for key in ("claim", "result", "missing_evidence",
                        "last_patch_dispatch_id", "last_test_dispatch_id",
                        "last_test_exit_code", "diff_captured"):
                self.assertIn(key, event)
            self.assertEqual(event["result"], value)
            raw = path.read_text(encoding="utf-8")
            for sentinel in ("SENTINEL_API_KEY", "SENTINEL_REPLY",
                             "SENTINEL_OLD_BODY", "SENTINEL_NEW_BODY",
                             "old_text", "new_text"):
                self.assertNotIn(sentinel, raw)

    # TEST-23-09
    def test_diff_capture_failure_precedes_verifier_and_stops_diff_unavailable_2(self):
        with patch.object(diff_module, "capture_final",
                          side_effect=diff_module.DiffCaptureError(
                              "diff_unavailable")):
            result, _, audit = self.run_runtime(["tests pass"])
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.reason, "diff_unavailable")
        self.assertEqual(result.exit_code, 2)
        self.assertNotEqual(result.reason, "unverified")
        self.assertIsNotNone(result.verifier)
        self.assertNotEqual(result.verifier["result"], "verified")
        self.assertIn("diff_not_captured",
                      result.verifier["missing_evidence"])
        captured = [record for record in audit.records
                    if record.get("event") == "diff_captured"
                    and record.get("trigger") == "final_capture"]
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["status"], "error")
        finished = [record for record in audit.records
                    if record.get("event") == "run_finished"]
        self.assertEqual(finished[-1]["status"], "stopped")
        self.assertEqual(finished[-1]["reason"], "diff_unavailable")

    # TEST-23-10
    def test_verifier_is_rule_based_no_extra_model_call(self):
        result_no_claim, model_no_claim, _ = self.run_runtime(["nothing"])
        self.assertEqual(len(model_no_claim.calls), 1)
        self.assertEqual(result_no_claim.verifier["result"], "no_claim")
        self.assertIn("verifier", json_object(result_no_claim))

        cmd = self.command_handler(exit_code=0)
        script = [
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            [{"tool": "run_command", "arguments": CMD_ARGS,
              "call_id": "call_1"}],
            "tests pass",
        ]
        result_verified, model_verified, _ = self.run_runtime(
            script, handlers={"run_command": cmd})
        self.assertEqual(len(model_verified.calls), 3)
        self.assertEqual(result_verified.verifier["result"], "verified")
        self.assertEqual(json_object(result_verified)["verifier"]["result"],
                         "verified")
        self.assertIn("no_claim", render_human(result_no_claim) + json.dumps(
            json_object(result_no_claim), ensure_ascii=False))

    # TEST-23-11
    def test_claim_without_patch_requires_passing_test_after_run_start(self):
        cmd = self.command_handler(exit_code=0)
        script = [
            [{"tool": "run_command", "arguments": CMD_ARGS,
              "call_id": "call_0"}],
            "tests pass",
        ]
        result, _, audit = self.run_runtime(
            script, handlers={"run_command": cmd})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.reason, "completed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.verifier["result"], "verified")
        self.assertIsNone(result.verifier["last_patch_dispatch_id"])
        self.assertEqual(result.verifier["last_test_dispatch_id"], 1)
        self.assertEqual(result.verifier["last_test_exit_code"], 0)
        self.assertTrue(result.verifier["diff_captured"])
        event = self.assert_verifier_event(audit)
        self.assertEqual(event["result"], "verified")
        run_started = [record for record in audit.records
                       if record.get("event") == "run_started"][0]
        test_finished = [
            record for record in audit.records
            if record.get("event") == "tool_finished"
            and record.get("tool") == "run_command"
        ][0]
        self.assertLess(run_started["seq"], test_finished["seq"])


if __name__ == "__main__":
    unittest.main()
