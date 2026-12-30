import json
from pathlib import Path
import tempfile
import unittest

from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.tools import ToolRegistry, ToolError, envelope_error, envelope_ok

PATCH_ARGS = {"edits": [{"path": "a.txt", "old_text": "SENTINEL_OLD", "new_text": "y"}]}
PATCH_ARGS_REORDERED = {
    "edits": [{"new_text": "y", "old_text": "SENTINEL_OLD", "path": "a.txt"}]
}
CMD_ARGS = {"command": "python", "args": ["-m", "unittest"]}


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


class SemanticIdempotencyTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = str(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def build(self, *, max_tool_calls=10, audit=None, approver=None, handlers=None):
        self.calls = []
        calls = self.calls
        self.file_changes = 0

        def patch_handler(arguments):
            calls.append(("apply_patch", arguments))
            self.file_changes += 1
            return envelope_ok({
                "files_changed": [{"path": "a.txt", "action": "update"}],
                "file_hashes": {"a.txt": "a" * 64},
                "edits_applied": 1,
            })

        def command_handler(arguments):
            calls.append(("run_command", arguments))
            return envelope_ok({"exit_code": 0, "timed_out": False,
                                "stdout": "", "stderr": ""})

        def ok_handler(name):
            def handler(arguments):
                calls.append((name, arguments))
                return envelope_ok({"ok": True})
            return handler

        built = {
            "apply_patch": patch_handler,
            "run_command": command_handler,
            "list_files": ok_handler("list_files"),
            "read_file": ok_handler("read_file"),
            "search_text": ok_handler("search_text"),
            "git_diff": ok_handler("git_diff"),
        }
        if handlers:
            built.update(handlers)
        registry = ToolRegistry(root=self.root, sandbox="workspace-write",
                                handlers=built)
        ledger = Ledger(max_tool_calls=max_tool_calls, session_id="sess-1")
        gateway = CodingGateway(
            session_id="sess-1", ledger=ledger, registry=registry,
            root=self.root, sandbox="workspace-write", full_auto=False,
            approver=approver if approver is not None else StubApprover("once"),
            audit=audit if audit is not None else RecordingAudit(),
        )
        return gateway, ledger

    def receipts_events(self, audit):
        return [e for e in audit.events if e.get("event") == "side_effect_receipt"]


class ApplyPatchReceipts(SemanticIdempotencyTestCase):
    def test_duplicate_apply_patch_returns_receipt_without_reapproval_reexecute_or_charge_and_file_changed_once(self):
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger = self.build(audit=audit, approver=approver,
                                     max_tool_calls=2)
        first = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(first["status"], "ok")
        self.assertNotIn("replayed", first["data"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.file_changes, 1)
        self.assertEqual(len(approver.calls), 1)
        self.assertEqual(ledger.tool_calls_used, 1)

        second = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_1"))
        self.assertEqual(second["status"], "ok")
        self.assertIs(second["data"]["replayed"], True)
        self.assertEqual(second["data"]["receipt_dispatch_id"], 1)
        self.assertEqual(second["data"]["file_hashes"], {"a.txt": "a" * 64})
        self.assertEqual(second["data"]["files_changed"],
                         [{"path": "a.txt", "action": "update"}])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.file_changes, 1)
        self.assertEqual(len(approver.calls), 1)
        self.assertEqual(ledger.tool_calls_used, 1)
        events = self.receipts_events(audit)
        self.assertTrue(any(e.get("replayed") is True
                            and e.get("tool") == "apply_patch"
                            and e.get("semantic_key")
                            == ledger.semantic_key("apply_patch", PATCH_ARGS)
                            for e in events))

    def test_same_patch_with_reordered_object_keys_hits_same_semantic_receipt(self):
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger = self.build(audit=audit, approver=approver)
        first = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(first["status"], "ok")
        second = gateway.dispatch(
            ToolRequest("apply_patch", PATCH_ARGS_REORDERED, "call_1"))
        self.assertEqual(second["status"], "ok")
        self.assertIs(second["data"]["replayed"], True)
        self.assertEqual(second["data"]["receipt_dispatch_id"], 1)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.file_changes, 1)
        self.assertEqual(len(approver.calls), 1)
        self.assertEqual(ledger.tool_calls_used, 1)

    def test_duplicate_patch_with_new_dispatch_id_still_hits_semantic_receipt(self):
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger = self.build(audit=audit, approver=approver)
        first = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(first["status"], "ok")
        second = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_1"),
                                  dispatch_id=2)
        self.assertEqual(second["status"], "ok")
        self.assertIs(second["data"]["replayed"], True)
        self.assertEqual(second["data"]["receipt_dispatch_id"], 1)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(approver.calls), 1)
        self.assertEqual(ledger.tool_calls_used, 1)
        # 新的 dispatch_id 仍唯一递增。
        self.assertEqual(ledger.allocate_dispatch(), 3)

    def test_failed_apply_patch_records_no_receipt_and_can_retry(self):
        audit = RecordingAudit()
        approver = StubApprover("once")
        state = {"fail": True}
        calls = []

        def flaky_handler(arguments):
            calls.append(("apply_patch", arguments))
            if state["fail"]:
                return envelope_error("patch_conflict")
            return envelope_ok({
                "files_changed": [{"path": "a.txt", "action": "update"}],
                "file_hashes": {"a.txt": "b" * 64},
                "edits_applied": 1,
            })

        gateway, ledger = self.build(audit=audit, approver=approver,
                                     handlers={"apply_patch": flaky_handler})
        failed = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(failed["status"], "error")
        self.assertEqual(failed["code"], "patch_conflict")
        self.assertEqual(ledger.receipts(), [])
        self.assertEqual(self.receipts_events(audit), [])
        self.assertEqual(ledger.tool_calls_used, 1)

        state["fail"] = False
        retried = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_1"))
        self.assertEqual(retried["status"], "ok")
        self.assertNotIn("replayed", retried["data"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(approver.calls), 2)
        self.assertEqual(ledger.tool_calls_used, 2)
        receipts = ledger.receipts()
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]["dispatch_id"], 2)
        events = self.receipts_events(audit)
        self.assertEqual(len(events), 1)
        self.assertIs(events[0]["replayed"], False)

    def test_side_effect_receipt_audit_event_contains_only_safe_fields(self):
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger = self.build(audit=audit, approver=approver)
        gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        gateway.dispatch(ToolRequest("run_command", CMD_ARGS, "call_1"))
        events = self.receipts_events(audit)
        self.assertEqual(len(events), 2)
        patch_event = [e for e in events if e["tool"] == "apply_patch"][0]
        for key in ("tool", "dispatch_id", "semantic_key", "files_changed",
                    "file_hashes", "replayed"):
            self.assertIn(key, patch_event)
        self.assertEqual(patch_event["semantic_key"],
                         ledger.semantic_key("apply_patch", PATCH_ARGS))
        self.assertIs(patch_event["replayed"], False)
        cmd_event = [e for e in events if e["tool"] == "run_command"][0]
        for key in ("tool", "dispatch_id", "semantic_key", "exit_code",
                    "timed_out", "replayed"):
            self.assertIn(key, cmd_event)
        self.assertEqual(cmd_event["exit_code"], 0)
        self.assertIs(cmd_event["timed_out"], False)
        raw = json.dumps(events, ensure_ascii=False)
        self.assertNotIn("SENTINEL_OLD", raw)
        self.assertNotIn("old_text", raw)
        self.assertNotIn("new_text", raw)
        self.assertNotIn("-m", raw.replace("python -m unittest", ""))


class RunCommandReceipts(SemanticIdempotencyTestCase):
    def test_run_command_records_receipt_but_never_short_circuits_rerun(self):
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger = self.build(audit=audit, approver=approver)
        first = gateway.dispatch(ToolRequest("run_command", CMD_ARGS, "call_0"))
        self.assertEqual(first["status"], "ok")
        self.assertEqual(len(self.calls), 1)
        second = gateway.dispatch(ToolRequest("run_command", CMD_ARGS, "call_1"))
        self.assertEqual(second["status"], "ok")
        self.assertNotIn("replayed", second["data"])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(approver.calls), 2)
        self.assertEqual(ledger.tool_calls_used, 2)
        events = self.receipts_events(audit)
        self.assertEqual(len(events), 2)
        for event in events:
            self.assertEqual(event["tool"], "run_command")
            self.assertEqual(event["exit_code"], 0)
            self.assertIs(event["timed_out"], False)
            self.assertIs(event["replayed"], False)
            self.assertEqual(event["semantic_key"],
                             ledger.semantic_key("run_command", CMD_ARGS))
        receipts = ledger.receipts()
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]["tool"], "run_command")
        self.assertEqual(receipts[0]["dispatch_id"], 2)


class ReadonlyReceipts(SemanticIdempotencyTestCase):
    def test_readonly_tools_create_no_side_effect_receipt(self):
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger = self.build(audit=audit, approver=approver)
        requests = [
            ToolRequest("list_files", {}, "call_0"),
            ToolRequest("read_file", {"path": "a.txt"}, "call_1"),
            ToolRequest("search_text", {"query": "x"}, "call_2"),
            ToolRequest("git_diff", {}, "call_3"),
        ]
        for request in requests:
            observation = gateway.dispatch(request)
            self.assertEqual(observation["status"], "ok")
        self.assertEqual(ledger.receipts(), [])
        self.assertEqual(self.receipts_events(audit), [])
        self.assertEqual(len(approver.calls), 0)
        self.assertEqual(ledger.tool_calls_used, 4)
        # 重复只读调用按普通执行规则再次执行并扣费。
        again = gateway.dispatch(ToolRequest("read_file", {"path": "a.txt"}, "call_4"))
        self.assertEqual(again["status"], "ok")
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(ledger.tool_calls_used, 5)


if __name__ == "__main__":
    unittest.main()
