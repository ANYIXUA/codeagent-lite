import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import cli, runtime
from codeagent_lite.coding.audit import AuditError, AuditWriter
from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.providers import MockModel
from codeagent_lite.coding.tools import ToolRegistry, envelope_ok

PATCH_ARGS = {"edits": [{"path": "a.txt", "old_text": "x", "new_text": "y"}]}
CMD_ARGS = {"command": "python", "args": ["-m", "unittest"]}


class FailingAudit:
    def __init__(self):
        self.attempts = 0

    def append(self, event):
        self.attempts += 1
        raise AuditError("audit_unavailable")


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


class AuditRuntimeTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "repo"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True,
                       capture_output=True)
        (self.root / "a.txt").write_text("x\n", encoding="utf-8")
        self.home = self.tmp / "home"
        self.home.mkdir()
        self._old_cwd = os.getcwd()
        os.chdir(self.root)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CODEAGENT_")}
        env["HOME"] = str(self.home)
        env["USERPROFILE"] = str(self.home)
        self._env = patch.dict(os.environ, env, clear=True)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        os.chdir(self._old_cwd)
        self._tmp.cleanup()

    def build_gateway(self, audit, handlers=None, sandbox="workspace-write",
                      approver=None, max_tool_calls=10):
        self.calls = []
        built = {}
        for name in ("list_files", "read_file", "search_text", "apply_patch",
                     "run_command", "git_diff"):
            if handlers and name in handlers:
                built[name] = handlers[name]
            else:
                def make_handler(tool_name):
                    def handler(arguments):
                        self.calls.append((tool_name, arguments))
                        if tool_name == "apply_patch":
                            return envelope_ok({
                                "files_changed": [{"path": "a.txt",
                                                   "action": "update"}],
                                "file_hashes": {"a.txt": "c" * 64},
                                "edits_applied": 1,
                            })
                        if tool_name == "run_command":
                            return envelope_ok({"exit_code": 0, "timed_out": False,
                                                "stdout": "", "stderr": ""})
                        return envelope_ok({"ok": True})
                    return handler
                built[name] = make_handler(name)
        registry = ToolRegistry(root=str(self.root), sandbox=sandbox, handlers=built)
        ledger = Ledger(max_tool_calls=max_tool_calls, session_id="sess-1")
        gateway = CodingGateway(
            session_id="sess-1", ledger=ledger, registry=registry,
            root=str(self.root), sandbox=sandbox,
            approver=approver if approver is not None else StubApprover("once"),
            audit=audit,
        )
        return gateway, ledger


class FailClosed(AuditRuntimeTestCase):
    def test_audit_write_failure_fail_closed_denies_write_and_command_audit_unavailable(self):
        audit = FailingAudit()
        gateway, ledger = self.build_gateway(audit)
        for request in (ToolRequest("apply_patch", PATCH_ARGS, "call_0"),
                        ToolRequest("run_command", CMD_ARGS, "call_1")):
            with self.subTest(tool=request.tool):
                obs = gateway.dispatch(request)
                self.assertEqual(obs["status"], "error")
                self.assertEqual(obs["code"], "audit_unavailable")
        self.assertEqual(self.calls, [])
        self.assertEqual(ledger.tool_calls_used, 0)
        self.assertIn("audit_unavailable", gateway.warnings)

        # 只读工具在审计降级时仍可执行，但必须带警告且不静默。
        obs = gateway.dispatch(ToolRequest("read_file", {"path": "a.txt"}, "call_2"))
        self.assertEqual(obs["status"], "ok")
        self.assertEqual([name for name, _ in self.calls], ["read_file"])
        self.assertIn("audit_unavailable", gateway.warnings)

    def test_audit_failure_allows_readonly_with_warning_in_output(self):
        script = [{"tool": "read_file", "arguments": {"path": "a.txt"},
                   "call_id": "call_0"}, "read done"]

        def model_factory(config):
            return MockModel(script=script)

        failing = FailingAudit()
        with patch.object(cli, "build_model", side_effect=model_factory), \
                patch.object(cli, "build_audit", side_effect=lambda sid: failing):
            out, err = io.StringIO(), io.StringIO()
            code = cli.main_entry(["exec", "--model", "mock", "--json", "task"],
                                  io.StringIO(), out, err, False)
        self.assertEqual(code, 0, err.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data["status"], "completed")
        self.assertIn("audit_unavailable", data["warnings"])
        self.assertEqual(data["final_message"], "read done")

        with patch.object(cli, "build_model", side_effect=model_factory), \
                patch.object(cli, "build_audit", side_effect=lambda sid: FailingAudit()):
            out, err = io.StringIO(), io.StringIO()
            code = cli.main_entry(["exec", "--model", "mock", "task"],
                                  io.StringIO(), out, err, False)
        self.assertEqual(code, 0)
        self.assertIn("read done", out.getvalue())
        self.assertIn("audit_unavailable", err.getvalue())

    def test_deleted_audit_file_then_write_or_command_refused_audit_unavailable(self):
        path = self.tmp / "audit" / "sess-1.jsonl"
        writer = AuditWriter(path, session_id="sess-1")
        gateway, ledger = self.build_gateway(writer)
        first = gateway.dispatch(ToolRequest("read_file", {"path": "a.txt"}, "call_0"))
        self.assertEqual(first["status"], "ok")
        self.assertEqual(ledger.tool_calls_used, 1)
        self.assertTrue(path.exists())

        path.unlink()
        used_before = ledger.tool_calls_used
        calls_before = len(self.calls)
        for request in (ToolRequest("apply_patch", PATCH_ARGS, "call_1"),
                        ToolRequest("run_command", CMD_ARGS, "call_2")):
            obs = gateway.dispatch(request)
            self.assertEqual(obs["status"], "error")
            self.assertEqual(obs["code"], "audit_unavailable")
        self.assertEqual(len(self.calls), calls_before)
        self.assertEqual(ledger.tool_calls_used, used_before)
        self.assertIn("audit_unavailable", gateway.warnings)
        # 文件不被静默重建。
        self.assertFalse(path.exists())
        # 只读工具继续并警告。
        obs = gateway.dispatch(ToolRequest("read_file", {"path": "a.txt"}, "call_3"))
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(len(self.calls), calls_before + 1)


class WriteOrder(AuditRuntimeTestCase):
    def test_tool_executing_persisted_before_handler_and_finished_after_with_safe_fields(self):
        path = self.tmp / "audit" / "sess-1.jsonl"
        writer = AuditWriter(path, session_id="sess-1")
        snapshots = []

        def snapshot(arguments):
            records = [json.loads(line) for line in
                       path.read_text(encoding="utf-8").splitlines() if line]
            snapshots.append(records)

        def patch_handler(arguments):
            snapshot(arguments)
            return envelope_ok({
                "files_changed": [{"path": "a.txt", "action": "update"}],
                "file_hashes": {"a.txt": "d" * 64},
                "edits_applied": 1,
            })

        def command_handler(arguments):
            snapshot(arguments)
            return envelope_ok({"exit_code": 0, "timed_out": False,
                                "stdout": "ok", "stderr": ""})

        gateway, ledger = self.build_gateway(
            writer, handlers={"apply_patch": patch_handler,
                              "run_command": command_handler})
        gateway.dispatch(ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        gateway.dispatch(ToolRequest("run_command", CMD_ARGS, "call_1"))

        self.assertEqual(len(snapshots), 2)
        for dispatch_id, snapshot_records in zip((1, 2), snapshots):
            executing = [r for r in snapshot_records
                         if r.get("event") == "tool_executing"
                         and r.get("dispatch_id") == dispatch_id]
            finished = [r for r in snapshot_records
                        if r.get("event") == "tool_finished"
                        and r.get("dispatch_id") == dispatch_id]
            self.assertEqual(len(executing), 1)
            self.assertEqual(finished, [])

        records = [json.loads(line) for line in
                   path.read_text(encoding="utf-8").splitlines() if line]
        for dispatch_id, tool in ((1, "apply_patch"), (2, "run_command")):
            executing = [r for r in records if r.get("event") == "tool_executing"
                         and r.get("dispatch_id") == dispatch_id][0]
            finished = [r for r in records if r.get("event") == "tool_finished"
                        and r.get("dispatch_id") == dispatch_id][0]
            self.assertLess(executing["seq"], finished["seq"])
            for key in ("tool", "args_hash", "target_summary", "sandbox"):
                self.assertIn(key, executing)
            self.assertEqual(executing["tool"], tool)
            for key in ("duration_ms", "exit_code", "timed_out", "command_kind",
                        "files_changed", "diff_hash", "observation_bytes",
                        "archived"):
                self.assertIn(key, finished)
            self.assertIsInstance(finished["duration_ms"], int)
            self.assertIsInstance(finished["observation_bytes"], int)
            self.assertIs(finished["archived"], False)
        patch_finished = [r for r in records if r.get("event") == "tool_finished"
                          and r.get("dispatch_id") == 1][0]
        self.assertEqual(patch_finished["files_changed"], 1)
        cmd_finished = [r for r in records if r.get("event") == "tool_finished"
                        and r.get("dispatch_id") == 2][0]
        self.assertEqual(cmd_finished["exit_code"], 0)
        self.assertIs(cmd_finished["timed_out"], False)
        self.assertEqual(cmd_finished["command_kind"], "python -m unittest")
        # 审计记录不含原始补丁/命令参数。
        raw = path.read_text(encoding="utf-8")
        self.assertNotIn("old_text", raw)
        self.assertNotIn("unittest", raw.replace("python -m unittest", ""))


class StateMachine(unittest.TestCase):
    def test_run_step_state_machine_transitions_all_logged_as_audit_events(self):
        # 状态机允许集合：终态不再迁移。
        from codeagent_lite.coding.runtime import RunStateMachine, StateTransitionError

        sm = RunStateMachine()
        sm.transition("running", "start")
        sm.transition("waiting_approval", "approval_requested")
        sm.transition("running", "approval_resolved")
        sm.transition("completed", "done")
        with self.assertRaises(StateTransitionError):
            sm.transition("running", "after_terminal")
        for state in ("blocked", "stopped", "failed", "interrupted"):
            other = RunStateMachine()
            other.transition("running", "start")
            other.transition(state, "reason")
            with self.assertRaises(StateTransitionError):
                other.transition("running", "after_terminal")

        # 运行时：需审批后完成路径。
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = str(Path(tmp.name))
        # T24 起运行结束都要只读捕获最终 diff，临时工作区需为 Git 仓库。
        subprocess.run(["git", "init", "-q"], cwd=root, check=True,
                       capture_output=True)
        audit = RecordingAudit()
        handlers = {
            "apply_patch": lambda args: envelope_ok({
                "files_changed": [{"path": "a.txt", "action": "update"}],
                "file_hashes": {"a.txt": "e" * 64},
                "edits_applied": 1}),
        }
        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_ARGS, "call_id": "call_0"}],
            "all done",
        ])
        result = runtime.run_exec(
            model, "task", root, "workspace-write", False,
            approver=StubApprover("once"), audit_factory=lambda sid: audit,
            registry=ToolRegistry(root=root, sandbox="workspace-write",
                                  handlers=handlers))
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.exit_code, 0)
        transitions = [e for e in audit.events if e.get("event") == "state_transition"]
        run_edges = [(e["from"], e["to"]) for e in transitions if e.get("scope") == "run"]
        self.assertIn(("created", "running"), run_edges)
        self.assertIn(("running", "waiting_approval"), run_edges)
        self.assertIn(("waiting_approval", "running"), run_edges)
        self.assertIn(("running", "completed"), run_edges)
        step_edges = [(e["from"], e["to"]) for e in transitions
                      if e.get("scope") == "step"]
        self.assertIn(("created", "running"), step_edges)
        self.assertIn(("running", "completed"), step_edges)
        for event in transitions:
            for key in ("scope", "from", "to", "reason", "step"):
                self.assertIn(key, event)
        self.assertTrue(any(e.get("event") == "run_started" for e in audit.events))
        finished = [e for e in audit.events if e.get("event") == "run_finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0]["status"], "completed")
        self.assertEqual(finished[0]["exit_code"], 0)

        # 停止路径：最后一回合仍请求工具 -> stopped/max_turns（退出 2）。
        audit = RecordingAudit()
        model = MockModel(script=[
            [{"tool": "read_file", "arguments": {"path": "a.txt"},
              "call_id": "call_0"}],
        ])
        handlers = {"read_file": lambda args: envelope_ok({"ok": True})}
        result = runtime.run_exec(
            model, "task", root, "workspace-write", False, limits=_limits(max_turns=1),
            approver=StubApprover("once"), audit_factory=lambda sid: audit,
            registry=ToolRegistry(root=root, sandbox="workspace-write",
                                  handlers=handlers))
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.exit_code, 2)
        transitions = [e for e in audit.events if e.get("event") == "state_transition"]
        self.assertIn(("running", "stopped"),
                      [(e["from"], e["to"]) for e in transitions
                       if e.get("scope") == "run"])
        finished = [e for e in audit.events if e.get("event") == "run_finished"]
        self.assertEqual(finished[0]["status"], "stopped")
        self.assertEqual(finished[0]["exit_code"], 2)

        # 失败路径：模型内部异常 -> failed/internal_error（退出 1）。
        class Boom:
            def next(self, context, catalog):
                raise RuntimeError("SENTINEL_EXCEPTION")

        audit = RecordingAudit()
        result = runtime.run_exec(
            Boom(), "task", root, "workspace-write", False,
            approver=StubApprover("once"), audit_factory=lambda sid: audit,
            registry=ToolRegistry(root=root, sandbox="workspace-write",
                                  handlers={}))
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.reason, "internal_error")
        self.assertEqual(result.exit_code, 1)
        transitions = [e for e in audit.events if e.get("event") == "state_transition"]
        self.assertIn(("running", "failed"),
                      [(e["from"], e["to"]) for e in transitions
                       if e.get("scope") == "run"])
        self.assertNotIn("SENTINEL_EXCEPTION", json.dumps(audit.events))


def _limits(max_turns=30, max_tool_calls=60, max_context_bytes=256 * 1024):
    from codeagent_lite.coding.config import CodingLimits
    return CodingLimits(max_turns=max_turns, max_tool_calls=max_tool_calls,
                        max_context_bytes=max_context_bytes)


if __name__ == "__main__":
    unittest.main()
