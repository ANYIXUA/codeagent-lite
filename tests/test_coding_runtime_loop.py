import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from codeagent_lite.coding import runtime
from codeagent_lite.coding.config import CodingLimits
from codeagent_lite.coding.providers import MockModel
from codeagent_lite.coding.tools import ToolError, ToolRegistry, envelope_ok

PATCH_ARGS = {"edits": [{"path": "a.txt", "old_text": "x", "new_text": "y"}]}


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


def _limits(max_turns=30, max_tool_calls=60,
            max_context_bytes=256 * 1024):
    return CodingLimits(max_turns=max_turns, max_tool_calls=max_tool_calls,
                        max_context_bytes=max_context_bytes)


class RuntimeLoopTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = str(Path(self._tmp.name) / "repo")
        Path(self.root).mkdir()
        # T24 起运行结束都要只读捕获最终 diff，测试夹具准备为 Git 工作区。
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True,
                       capture_output=True)

    def tearDown(self):
        self._tmp.cleanup()

    def registry(self, handlers):
        return ToolRegistry(root=self.root, sandbox="workspace-write",
                            handlers=handlers)

    def run_loop(self, model, handlers, *, approver=None, limits=None,
                 sandbox="workspace-write", audit=None):
        audit = audit if audit is not None else RecordingAudit()
        return runtime.run_exec(
            model, "task", self.root, sandbox, False,
            approver=approver if approver is not None else StubApprover("once"),
            audit_factory=lambda sid: audit,
            registry=self.registry(handlers),
            limits=limits or _limits(),
        ), audit


class MultiToolTurn(RuntimeLoopTestCase):
    def test_multi_tool_turn_dispatches_serially_and_returns_observations_in_order(self):
        events = []
        markers = {
            "list_files": "LIST_MARKER",
            "read_file": "READ_MARKER",
            "search_text": "SEARCH_MARKER",
        }

        def make_handler(name):
            def handler(arguments):
                events.append(("start", name))
                events.append(("end", name))
                return envelope_ok({"marker": markers[name]})
            return handler

        handlers = {name: make_handler(name) for name in markers}
        model = MockModel(script=[
            [
                {"tool": "list_files", "arguments": {}, "call_id": "call_0"},
                {"tool": "read_file", "arguments": {"path": "goal.txt"},
                 "call_id": "call_1"},
                {"tool": "search_text", "arguments": {"query": "needle"},
                 "call_id": "call_2"},
            ],
            "all observations received",
        ])
        audit = RecordingAudit()
        result, _ = self.run_loop(model, handlers, audit=audit)
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.reason, "completed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.final_message, "all observations received")

        # 同一回合按模型给出的顺序串行：前一个处理器结束后才开始下一个。
        self.assertEqual(events, [
            ("start", "list_files"), ("end", "list_files"),
            ("start", "read_file"), ("end", "read_file"),
            ("start", "search_text"), ("end", "search_text"),
        ])
        self.assertEqual(len(model.calls), 2)
        first_context, first_catalog = model.calls[0]
        self.assertEqual(first_context["history"], [])
        self.assertEqual([entry["name"] for entry in first_catalog],
                         ["list_files", "read_file", "search_text",
                          "apply_patch", "run_command", "git_diff"])

        second_context, _ = model.calls[1]
        history = second_context["history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["turn"], 1)
        calls = history[0]["tool_calls"]
        self.assertEqual([call["tool"] for call in calls],
                         ["list_files", "read_file", "search_text"])
        self.assertEqual([call["call_id"] for call in calls],
                         ["call_0", "call_1", "call_2"])
        self.assertEqual(
            [call["observation"]["data"]["marker"] for call in calls],
            ["LIST_MARKER", "READ_MARKER", "SEARCH_MARKER"],
        )
        tool_events = [event for event in result.ledger
                       if event.get("stage") != "final_capture"]
        self.assertEqual([event["dispatch_id"] for event in tool_events],
                         [1, 2, 3])
        self.assertEqual([event["tool"] for event in tool_events],
                         ["list_files", "read_file", "search_text"])

    def test_rejected_call_does_not_block_other_calls_in_same_turn(self):
        calls = []

        def handler(name, marker):
            def handle(arguments):
                calls.append((name, arguments))
                return envelope_ok({"marker": marker})
            return handle

        handlers = {
            "apply_patch": handler("apply_patch", "SHOULD_NOT_RUN"),
            "read_file": handler("read_file", "READ_OK"),
            "list_files": handler("list_files", "LIST_OK"),
        }
        approver = StubApprover("deny")
        model = MockModel(script=[
            [
                {"tool": "apply_patch", "arguments": PATCH_ARGS,
                 "call_id": "call_0"},
                {"tool": "read_file", "arguments": {"path": "goal.txt"},
                 "call_id": "call_1"},
                {"tool": "list_files", "arguments": {}, "call_id": "call_2"},
            ],
            "continued after rejection",
        ])
        result, _ = self.run_loop(model, handlers, approver=approver)
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.final_message, "continued after rejection")
        self.assertEqual(len(approver.calls), 1)
        self.assertEqual([name for name, _ in calls], ["read_file", "list_files"])

        second_context, _ = model.calls[1]
        observations = second_context["history"][0]["tool_calls"]
        self.assertEqual([item["tool"] for item in observations],
                         ["apply_patch", "read_file", "list_files"])
        self.assertEqual(observations[0]["observation"]["status"], "error")
        self.assertEqual(observations[0]["observation"]["code"], "approval_denied")
        self.assertEqual(observations[1]["observation"]["status"], "ok")
        self.assertEqual(observations[1]["observation"]["data"]["marker"], "READ_OK")
        self.assertEqual(observations[2]["observation"]["status"], "ok")
        self.assertEqual(observations[2]["observation"]["data"]["marker"], "LIST_OK")
        tool_events = [event for event in result.ledger
                       if event.get("stage") != "final_capture"]
        self.assertEqual([event["dispatch_id"] for event in tool_events],
                         [1, 2, 3])
        # 被拒调用不扣预算；两个只读调用各扣一次。
        self.assertEqual([event["charge"] for event in tool_events],
                         [0, 1, 1])


class ToolErrorAndInternalFailure(RuntimeLoopTestCase):
    def test_tool_error_observation_returns_to_model_without_failing_task(self):
        handler_calls = []

        def raising_handler(arguments):
            handler_calls.append(arguments)
            raise ToolError("tool_error")

        model = MockModel(script=[
            [{"tool": "read_file", "arguments": {"path": "goal.txt"},
              "call_id": "call_0"}],
            "recovered after tool_error",
        ])
        result, audit = self.run_loop(
            model, {"read_file": raising_handler})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.reason, "completed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.final_message, "recovered after tool_error")
        self.assertEqual(len(handler_calls), 1)
        self.assertEqual(len(model.calls), 2)
        observation = model.calls[1][0]["history"][0]["tool_calls"][0][
            "observation"]
        self.assertEqual(observation["status"], "error")
        self.assertEqual(observation["code"], "tool_error")
        tool_events = [event for event in result.ledger
                       if event.get("stage") != "final_capture"]
        self.assertEqual([event["code"] for event in tool_events], ["ok"])
        self.assertFalse(any(event.get("code") == "internal_error"
                             for event in audit.events))

    def test_internal_unexpected_exception_fails_with_internal_error_1(self):
        sentinel = "SENTINEL_INTERNAL_EXCEPTION_TEXT"
        handler_calls = []

        def exploding_handler(arguments):
            handler_calls.append(arguments)
            raise RuntimeError(sentinel)

        model = MockModel(script=[
            [{"tool": "read_file", "arguments": {"path": "goal.txt"},
              "call_id": "call_0"}],
            "must not be reached",
        ])
        result, audit = self.run_loop(
            model, {"read_file": exploding_handler})
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.reason, "internal_error")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.final_message, "")
        self.assertEqual(len(handler_calls), 1)
        self.assertEqual(len(model.calls), 1)

        failure_events = [
            event for event in result.ledger
            if event.get("tool") == "read_file"
            and event.get("code") == "internal_error"
        ]
        self.assertEqual(len(failure_events), 1)
        rendered = json.dumps({
            "ledger": result.ledger,
            "events": audit.events,
            "warnings": list(result.warnings),
        }, ensure_ascii=False)
        self.assertNotIn(sentinel, rendered)
        self.assertNotIn("Traceback", rendered)
        transitions = [(event.get("scope"), event.get("from"), event.get("to"),
                        event.get("reason"))
                       for event in audit.events
                       if event.get("event") == "state_transition"]
        self.assertIn(("run", "running", "failed", "internal_error"),
                      transitions)


class BudgetStops(RuntimeLoopTestCase):
    def test_max_turns_last_turn_empty_catalog_and_tool_request_stops_2(self):
        calls = []

        def handler(name):
            def handle(arguments):
                calls.append((name, arguments))
                return envelope_ok({"ok": True})
            return handle

        handlers = {
            "read_file": handler("read_file"),
            "list_files": handler("list_files"),
        }
        model = MockModel(script=[
            [{"tool": "read_file", "arguments": {"path": "goal.txt"},
              "call_id": "call_0"}],
            [{"tool": "list_files", "arguments": {}, "call_id": "call_1"}],
        ])
        result, audit = self.run_loop(
            model, handlers, limits=_limits(max_turns=2, max_tool_calls=5))
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.reason, "max_turns")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(len(model.calls), 2)
        self.assertEqual([name for name, _ in calls], ["read_file"])
        first_context, first_catalog = model.calls[0]
        self.assertEqual(len(first_catalog), 6)
        self.assertEqual(len(first_context["catalog"]), 6)
        second_context, second_catalog = model.calls[1]
        self.assertEqual(second_catalog, [])
        self.assertEqual(second_context["catalog"], [])
        transitions = [(event.get("scope"), event.get("from"), event.get("to"),
                        event.get("reason"))
                       for event in audit.events
                       if event.get("event") == "state_transition"]
        self.assertIn(("step", "running", "stopped", "max_turns"), transitions)
        self.assertIn(("run", "running", "stopped", "max_turns"), transitions)

    def test_max_tool_calls_precheck_stops_2_without_approval(self):
        calls = []

        def handler(name, marker):
            def handle(arguments):
                calls.append((name, arguments))
                return envelope_ok({"marker": marker})
            return handle

        handlers = {
            "read_file": handler("read_file", "READ_OK"),
            "apply_patch": handler("apply_patch", "PATCH_OK"),
            "list_files": handler("list_files", "LIST_OK"),
        }
        approver = StubApprover("once")
        model = MockModel(script=[
            [
                {"tool": "read_file", "arguments": {"path": "goal.txt"},
                 "call_id": "call_0"},
                {"tool": "apply_patch", "arguments": PATCH_ARGS,
                 "call_id": "call_1"},
                {"tool": "list_files", "arguments": {}, "call_id": "call_2"},
            ],
        ])
        result, audit = self.run_loop(
            model, handlers, approver=approver,
            limits=_limits(max_turns=5, max_tool_calls=1))
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.reason, "max_tool_calls")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(approver.calls, [])
        self.assertEqual([name for name, _ in calls], ["read_file"])
        denied = [event for event in result.ledger
                  if event.get("code") == "max_tool_calls"]
        self.assertEqual(len(denied), 1)
        self.assertEqual(denied[0]["tool"], "apply_patch")
        self.assertEqual(denied[0]["stage"], "budget_precheck")
        self.assertFalse(any(event.get("tool") == "list_files"
                             for event in result.ledger))
        transitions = [(event.get("scope"), event.get("from"), event.get("to"),
                        event.get("reason"))
                       for event in audit.events
                       if event.get("event") == "state_transition"]
        self.assertIn(("run", "running", "stopped", "max_tool_calls"),
                      transitions)

    def test_context_stop_before_model_and_tool_calls(self):
        handler_calls = []

        def handler(arguments):
            handler_calls.append(arguments)
            return envelope_ok({"ok": True})

        model = MockModel(script=[
            [{"tool": "read_file", "arguments": {"path": "goal.txt"},
              "call_id": "call_0"}],
            "must not be called",
        ])
        result, audit = self.run_loop(
            model, {"read_file": handler},
            limits=_limits(max_turns=5, max_tool_calls=5,
                           max_context_bytes=64))
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.reason, "context_budget_exceeded")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(model.calls, [])
        self.assertEqual(handler_calls, [])
        self.assertEqual([event for event in result.ledger
                          if event.get("stage") != "final_capture"], [])
        transitions = [(event.get("scope"), event.get("from"), event.get("to"),
                        event.get("reason"))
                       for event in audit.events
                       if event.get("event") == "state_transition"]
        self.assertIn(("run", "running", "stopped", "context_budget_exceeded"),
                      transitions)
        self.assertIn(("step", "running", "stopped", "context_budget_exceeded"),
                      transitions)


if __name__ == "__main__":
    unittest.main()
