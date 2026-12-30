import os
from pathlib import Path
import tempfile
import unittest

from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.tools import ToolRegistry, ToolError, envelope_ok
from codeagent_lite.coding.tools.common import envelope_error


class RecordingAudit:
    def __init__(self):
        self.events = []

    def append(self, event):
        record = dict(event)
        self.events.append(record)
        return record


class StubApprover:
    def __init__(self, choice="once", callback=None):
        self.choice = choice
        self.callback = callback
        self.calls = []

    def ask(self, pending):
        self.calls.append(pending)
        if self.callback is not None:
            return self.callback(pending)
        return self.choice


class GatewayTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = str(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def build(self, *, sandbox="workspace-write", max_tool_calls=10, audit=None,
              approver=None, handlers=None, calls=None, full_auto=False):
        self.calls = [] if calls is None else calls
        built = {}
        for name in ("list_files", "read_file", "search_text", "apply_patch",
                     "run_command", "git_diff"):
            if handlers and name in handlers:
                built[name] = handlers[name]
            else:
                built[name] = self._ok_handler(name)
        registry = ToolRegistry(root=self.root, sandbox=sandbox, handlers=built)
        ledger = Ledger(max_tool_calls=max_tool_calls, session_id="sess-1")
        gateway = CodingGateway(
            session_id="sess-1", ledger=ledger, registry=registry,
            root=self.root, sandbox=sandbox, full_auto=full_auto,
            approver=approver, audit=audit if audit is not None else RecordingAudit(),
        )
        return gateway, ledger, registry

    def _ok_handler(self, name):
        calls = self.calls

        def handler(arguments):
            calls.append((name, arguments))
            return envelope_ok({"ok": True})
        return handler

    def stages(self, audit):
        return [event["stage"] for event in audit.events
                if event.get("event") == "gateway_decision"]

    def decisions(self, audit):
        return [(event["stage"], event["result"], event["code"])
                for event in audit.events if event.get("event") == "gateway_decision"]


PATCH_ARGS = {"edits": [{"path": "a.txt", "old_text": "x", "new_text": "y"}]}


class PipelineOrder(GatewayTestCase):
    def test_pipeline_order_with_counting_handlers(self):
        # 权限阶段拒绝：read-only 下 apply_patch 恒拒绝，不进入后续阶段。
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger, _ = self.build(sandbox="read-only", audit=audit,
                                        approver=approver)
        obs = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(obs["code"], "sandbox_denied")
        self.assertEqual(self.stages(audit), ["permission"])
        self.assertEqual(self.calls, [])
        self.assertEqual(approver.calls, [])
        self.assertEqual(ledger.tool_calls_used, 0)

        # Schema 阶段拒绝。
        audit = RecordingAudit()
        gateway, ledger, _ = self.build(audit=audit, approver=StubApprover())
        obs = gateway.dispatch(ToolRequest("read_file", {}, "call_0"))
        self.assertEqual(obs["code"], "invalid_arguments")
        self.assertEqual(self.stages(audit), ["permission", "schema"])
        self.assertEqual(self.calls, [])
        self.assertEqual(ledger.tool_calls_used, 0)

        # 幂等阶段语义键命中：不进入预算/审批/执行。
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger, _ = self.build(audit=audit, approver=approver)
        ledger.store_receipt(tool="apply_patch", arguments=PATCH_ARGS,
                             dispatch_id=99, files_changed=[{"path": "a.txt",
                                                             "action": "update"}],
                             file_hashes={"a.txt": "h"})
        obs = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(obs["status"], "ok")
        self.assertTrue(obs["data"]["replayed"])
        self.assertEqual(self.stages(audit), ["permission", "schema", "idempotency"])
        self.assertEqual(self.calls, [])
        self.assertEqual(approver.calls, [])
        self.assertEqual(ledger.tool_calls_used, 0)

        # 预算预检拒绝：在审批之前，不询问审批。
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger, _ = self.build(max_tool_calls=1, audit=audit,
                                        approver=approver)
        ledger.charge_execution(turn=1, dispatch_id=ledger.allocate_dispatch(),
                                tool="read_file")
        obs = gateway.dispatch(ToolRequest("read_file", {"path": "a.txt"}, "call_0"))
        self.assertEqual(obs["code"], "max_tool_calls")
        self.assertEqual(self.stages(audit),
                         ["permission", "schema", "idempotency", "budget_precheck"])
        self.assertEqual(approver.calls, [])
        self.assertEqual(self.calls, [])
        self.assertEqual(ledger.tool_calls_used, 1)

        # 审批阶段拒绝：不执行、不扣预算。
        audit = RecordingAudit()
        approver = StubApprover("deny")
        gateway, ledger, _ = self.build(audit=audit, approver=approver)
        obs = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(obs["code"], "approval_denied")
        self.assertEqual(self.stages(audit),
                         ["permission", "schema", "idempotency", "budget_precheck",
                          "approval"])
        self.assertEqual(len(approver.calls), 1)
        self.assertEqual(self.calls, [])
        self.assertEqual(ledger.tool_calls_used, 0)

        # 执行阶段：允许、扣费一次、调用处理器一次。
        audit = RecordingAudit()
        gateway, ledger, _ = self.build(audit=audit)
        obs = gateway.dispatch(ToolRequest("read_file", {"path": "a.txt"}, "call_0"))
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(self.stages(audit),
                         ["permission", "schema", "idempotency", "budget_precheck",
                          "execute"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(ledger.tool_calls_used, 1)
        self.assertEqual([e["dispatch_id"] for e in ledger.view()
                          if e["executed"]], [1])

    def test_denied_stage_calls_no_handler_and_charges_no_budget(self):
        cases = [
            ("workspace-write", ToolRequest("read_file", {"path": "a.txt", "extra": 1}),
             "invalid_arguments"),
            ("workspace-write", ToolRequest("read_file", {"path": 5}),
             "invalid_arguments"),
            ("workspace-write", ToolRequest("read_file", {"path": "../outside.txt"}),
             "out_of_scope"),
            ("workspace-write", ToolRequest("read_file", {"path": ".env"}),
             "sensitive_file_denied"),
            ("workspace-write",
             ToolRequest("run_command", {"command": "curl", "args": ["http://x"]}),
             "command_not_allowed"),
            ("read-only", ToolRequest("apply_patch", PATCH_ARGS), "sandbox_denied"),
        ]
        for sandbox, request, expected in cases:
            with self.subTest(expected=expected, tool=request.tool):
                audit = RecordingAudit()
                gateway, ledger, _ = self.build(sandbox=sandbox, audit=audit,
                                                approver=StubApprover("once"))
                obs = gateway.dispatch(request)
                self.assertEqual(obs["status"], "error")
                self.assertEqual(obs["code"], expected)
                self.assertEqual(self.calls, [])
                self.assertEqual(ledger.tool_calls_used, 0)
                self.assertFalse(any(e.get("event") == "tool_executing"
                                     for e in audit.events))
                last = ledger.view()[-1]
                self.assertFalse(last["executed"])
                self.assertEqual(last["charge"], 0)


class DispatchIdentity(GatewayTestCase):
    def test_dispatch_id_only_from_ledger_and_model_call_id_not_idempotent(self):
        gateway, ledger, _ = self.build()
        self.assertFalse(hasattr(gateway, "allocate_dispatch"))
        request = ToolRequest("read_file", {"path": "a.txt"}, "call_0")
        first = gateway.dispatch(request)
        second = gateway.dispatch(request)
        self.assertEqual(first["status"], "ok")
        self.assertEqual(second["status"], "ok")
        # 同一 model_call_id=call_0 两轮仍是两次新调用，得到不同 dispatch_id。
        executed = [e for e in ledger.view() if e["executed"]]
        self.assertEqual([e["dispatch_id"] for e in executed], [1, 2])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(ledger.tool_calls_used, 2)
        self.assertEqual(ledger.allocate_dispatch(), 3)

    def test_same_session_dispatch_replay_returns_terminal_without_approval_execute_or_charge(self):
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger, _ = self.build(audit=audit, approver=approver)
        request = ToolRequest("apply_patch", PATCH_ARGS, "call_0")
        first = gateway.dispatch(request)
        self.assertEqual(first["status"], "ok")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(approver.calls), 1)
        self.assertEqual(ledger.tool_calls_used, 1)
        executing_before = [e for e in audit.events
                            if e.get("event") == "tool_executing"]

        # 同一 (session_id, dispatch_id) 重放：直接返回已记录终态观察。
        replay = gateway.dispatch(request, dispatch_id=1)
        self.assertEqual(replay, first)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(approver.calls), 1)
        self.assertEqual(ledger.tool_calls_used, 1)
        self.assertEqual(
            len([e for e in audit.events if e.get("event") == "tool_executing"]),
            len(executing_before))
        self.assertTrue(any(e.get("event") == "gateway_decision"
                            and e.get("stage") == "idempotency"
                            and e.get("result") == "hit"
                            and e.get("code") == "dispatch_replay"
                            for e in audit.events))
        self.assertEqual([e["charge"] for e in ledger.view() if e["charge"]], [1])

    def test_pending_approval_blocks_second_dispatch_and_charges_nothing(self):
        holder = {}
        reentrant = {}

        def during_approval(pending):
            reentrant["used"] = holder["ledger"].tool_calls_used
            reentrant["calls"] = len(holder["gateway_calls"])
            reentrant["obs"] = holder["gateway"].dispatch(
                ToolRequest("read_file", {"path": "a.txt"}, "call_1"))
            return "once"

        approver = StubApprover(callback=during_approval)
        gateway, ledger, _ = self.build(approver=approver)
        holder["gateway"] = gateway
        holder["ledger"] = ledger
        holder["gateway_calls"] = self.calls
        obs = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(reentrant["used"], 0)
        self.assertEqual(reentrant["calls"], 0)
        self.assertEqual(reentrant["obs"]["status"], "error")
        self.assertEqual(reentrant["obs"]["code"], "approval_pending")
        # 等待期间不执行第二调用、不扣预算；只有审批解决后第一调用执行并扣费一次。
        self.assertEqual(len(approver.calls), 1)
        self.assertEqual([name for name, _ in self.calls], ["apply_patch"])
        self.assertEqual(ledger.tool_calls_used, 1)


class BudgetPrecheck(GatewayTestCase):
    def test_budget_precheck_before_approval_and_max_tool_calls_stops_2(self):
        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger, _ = self.build(max_tool_calls=1, audit=audit,
                                        approver=approver)
        ledger.charge_execution(turn=1, dispatch_id=ledger.allocate_dispatch(),
                                tool="read_file")
        obs = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(obs["status"], "error")
        self.assertEqual(obs["code"], "max_tool_calls")
        self.assertEqual(approver.calls, [])
        self.assertEqual(self.calls, [])
        self.assertEqual(ledger.tool_calls_used, 1)
        self.assertEqual(self.stages(audit),
                         ["permission", "schema", "idempotency", "budget_precheck"])
        self.assertEqual(self.decisions(audit)[-1],
                         ("budget_precheck", "deny", "max_tool_calls"))


class ToolErrors(GatewayTestCase):
    def test_tool_error_observation_returns_to_model_and_write_timeout_handler_once_no_retry(self):
        def raising(code):
            def handler(arguments):
                self.calls.append(("apply_patch", arguments))
                raise ToolError(code)
            return handler

        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger, _ = self.build(
            audit=audit, approver=approver,
            handlers={"apply_patch": raising("tool_error")})
        obs = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(obs["status"], "error")
        self.assertEqual(obs["code"], "tool_error")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(ledger.tool_calls_used, 1)
        self.assertEqual(len(approver.calls), 1)

        audit = RecordingAudit()
        approver = StubApprover("once")
        gateway, ledger, _ = self.build(
            audit=audit, approver=approver,
            handlers={"apply_patch": raising("timeout")})
        obs = gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(obs["status"], "error")
        self.assertEqual(obs["code"], "timeout")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(ledger.tool_calls_used, 1)
        self.assertNotIn("SENTINEL", str(obs))
        finished = [e for e in audit.events if e.get("event") == "tool_finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0]["dispatch_id"], 1)


if __name__ == "__main__":
    unittest.main()
