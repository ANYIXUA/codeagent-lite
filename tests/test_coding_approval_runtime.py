import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import cli, runtime
from codeagent_lite.coding.approval import ApprovalPort
from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.providers import MockModel
from codeagent_lite.coding.tools import ToolError, ToolRegistry, envelope_ok

PATCH_ARGS = {"edits": [{"path": "a.txt", "old_text": "x", "new_text": "y"}]}
PATCH_B_ARGS = {"edits": [{"path": "b.txt", "old_text": "x", "new_text": "y"}]}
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


class SequenceApprover:
    def __init__(self, choices):
        self.choices = list(choices)
        self.calls = []

    def ask(self, pending):
        self.calls.append(pending)
        if self.choices:
            return self.choices.pop(0)
        return "deny"


class ApprovalRuntimeTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "repo"
        self.root.mkdir()
        # T24 起运行结束都要只读捕获最终 diff，测试夹具准备为 Git 工作区。
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True,
                       capture_output=True)
        (self.root / "a.txt").write_text("x\n", encoding="utf-8")
        (self.root / "b.txt").write_text("x\n", encoding="utf-8")
        (self.root / "notes.txt").write_text("notes\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def handlers(self, calls, *, command_exit=0):
        def make(name):
            def handler(arguments):
                calls.append((name, arguments))
                if name == "run_command":
                    return envelope_ok({
                        "exit_code": command_exit, "timed_out": False,
                        "stdout": "", "stderr": "",
                    })
                return envelope_ok({"ok": True})
            return handler

        return {name: make(name) for name in
                ("list_files", "read_file", "search_text", "apply_patch",
                 "run_command", "git_diff")}

    def run_runtime(self, model, approver, *, handlers=None,
                    sandbox="workspace-write", audit=None,
                    approval_unavailable_blocks=False):
        audit = audit if audit is not None else RecordingAudit()
        handlers = handlers if handlers is not None else self.handlers([])
        registry = ToolRegistry(root=str(self.root), sandbox=sandbox,
                                handlers=handlers)
        result = runtime.run_exec(
            model, "task", str(self.root), sandbox, False,
            approver=approver,
            audit_factory=lambda sid: audit,
            registry=registry,
            approval_unavailable_blocks=approval_unavailable_blocks,
        )
        return result, audit


class CliApprovalCase(ApprovalRuntimeTestCase):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True,
                       capture_output=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self._old_cwd = os.getcwd()
        os.chdir(self.root)
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("CODEAGENT_")}
        env["HOME"] = str(self.home)
        env["USERPROFILE"] = str(self.home)
        self._env = patch.dict(os.environ, env, clear=True)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        os.chdir(self._old_cwd)
        super().tearDown()

    def assertNoSession(self):
        self.assertFalse((self.home / ".codeagent-lite").exists())

    def run_cli(self, argv, stdin_text="", isatty=False):
        out, err = io.StringIO(), io.StringIO()
        code = cli.main_entry(argv, io.StringIO(stdin_text), out, err, isatty)
        return code, out.getvalue(), err.getvalue()


class ApprovalFlow(ApprovalRuntimeTestCase):
    # TEST-11-02
    def test_y_executes_once_and_prompt_fields_include_tool_target_impact_sandbox_persistence(self):
        out = io.StringIO()
        approver = ApprovalPort.from_input("y\n", output=out)
        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            "patch applied",
        ])
        audit = RecordingAudit()
        result = runtime.run_exec(
            model, "task", str(self.root), "workspace-write", False,
            approver=approver,
            audit_factory=lambda sid: audit,
        )
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.final_message, "patch applied")
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf-8"), "y\n")
        self.assertEqual(len(model.calls), 2)
        prompt = out.getvalue()
        for expected in ("apply_patch", "a.txt",
                         "writes 1 workspace file(s) via structured patch",
                         "sandbox: workspace-write", "persistent: false",
                         "y=允许一次", "a=本会话都允许", "n/回车=拒绝"):
            self.assertIn(expected, prompt)
        # y 只允许当前调用执行一次并扣费一次。
        executed = [event for event in result.ledger if event["executed"]]
        self.assertEqual(len(executed), 1)
        self.assertEqual(executed[0]["tool"], "apply_patch")
        self.assertEqual(executed[0]["charge"], 1)
        self.assertEqual(executed[0]["used"], 1)
        approval_events = [event for event in audit.events
                           if event.get("event") == "approval"]
        self.assertEqual(len(approval_events), 1)
        self.assertEqual(approval_events[0]["choice"], "once")
        self.assertIsNone(approval_events[0]["scope"])
        # 未使用 a，不建立会话授权；不在事件里保存原始输入。
        self.assertNotIn("y\\n", json.dumps(audit.events, ensure_ascii=False))

    # TEST-11-03
    def test_a_grant_avoids_second_prompt_in_scope_and_reprompts_outside_scope(self):
        out = io.StringIO()
        approver = ApprovalPort.from_input("a\n", output=out)
        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            [{"tool": "apply_patch", "arguments": PATCH_B_ARGS,
              "call_id": "call_1"}],
            "both applied",
        ])
        audit = RecordingAudit()
        result = runtime.run_exec(
            model, "task", str(self.root), "workspace-write", False,
            approver=approver, audit_factory=lambda sid: audit,
        )
        self.assertEqual(result.status, "completed")
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf-8"),
                         "y\n")
        self.assertEqual((self.root / "b.txt").read_text(encoding="utf-8"),
                         "y\n")
        # 第二次在工作区内非敏感文件上不再询问（只出现一次提示）。
        self.assertEqual(out.getvalue().count("approval required"), 1)
        executed = [event for event in result.ledger if event["executed"]]
        self.assertEqual([event["charge"] for event in executed], [1, 1])
        approvals = [event for event in audit.events
                     if event.get("event") == "approval"]
        self.assertEqual(len(approvals), 1)
        self.assertEqual(approvals[0]["choice"], "session")
        self.assertEqual(approvals[0]["scope"], "apply_patch_workspace")

        # 敏感与越界目标在审批之前被拒，不建立/扩大授权。
        out = io.StringIO()
        approver = ApprovalPort.from_input("a\n", output=out)
        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            [
                {"tool": "apply_patch",
                 "arguments": {"edits": [{"path": ".env", "old_text": "x",
                                          "new_text": "y"}]},
                 "call_id": "call_1"},
                {"tool": "apply_patch",
                 "arguments": {"edits": [{"path": "../outside.txt",
                                          "create_text": "x"}]},
                 "call_id": "call_2"},
                {"tool": "read_file", "arguments": {"path": "notes.txt"},
                 "call_id": "call_3"},
            ],
            "boundaries checked",
        ])
        result = runtime.run_exec(
            model, "task", str(self.root), "workspace-write", False,
            approver=approver, audit_factory=lambda sid: audit,
        )
        self.assertEqual(result.status, "completed")
        self.assertEqual(out.getvalue().count("approval required"), 1)
        observations = [
            item["observation"] for item in
            model.calls[2][0]["history"][1]["tool_calls"]
        ]
        self.assertEqual([obs["code"] for obs in observations],
                         ["sensitive_file_denied", "out_of_scope", "ok"])
        self.assertFalse((self.root / ".env").exists())
        self.assertFalse((self.tmp / "outside.txt").exists())

        # danger-full-access 下会话授权仍只覆盖工作区内非敏感文件。
        out = io.StringIO()
        approver = ApprovalPort.from_input("a\n", output=out)
        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            [{"tool": "apply_patch",
              "arguments": {"edits": [{"path": "../outside.txt",
                                       "create_text": "x"}]},
              "call_id": "call_1"},
             {"tool": "read_file", "arguments": {"path": "notes.txt"},
              "call_id": "call_2"}],
            "danger scoped",
        ])
        result = runtime.run_exec(
            model, "task", str(self.root), "danger-full-access", False,
            approver=approver, audit_factory=lambda sid: audit,
        )
        self.assertEqual(result.status, "completed")
        self.assertEqual(out.getvalue().count("approval required"), 1)
        observations = [
            item["observation"] for item in
            model.calls[2][0]["history"][1]["tool_calls"]
        ]
        self.assertEqual(observations[0]["code"], "out_of_scope")
        self.assertFalse((self.tmp / "outside.txt").exists())

    # TEST-11-08
    def test_n_enter_invalid_key_return_denial_observation_and_continue(self):
        sentinel = "RAW-KEY-SENTINEL-4242"
        for raw in ("n\n", "\n", sentinel + "\n"):
            with self.subTest(raw=raw):
                calls = []
                out = io.StringIO()
                approver = ApprovalPort.from_input(raw, output=out)
                model = MockModel(script=[
                    [
                        {"tool": "apply_patch", "arguments": PATCH_ARGS,
                         "call_id": "call_0"},
                        {"tool": "read_file", "arguments": {"path": "notes.txt"},
                         "call_id": "call_1"},
                    ],
                    "recovered",
                ])
                audit = RecordingAudit()
                result, _ = self.run_runtime(
                    model, approver, handlers=self.handlers(calls), audit=audit)
                self.assertEqual(result.status, "completed")
                self.assertEqual(result.reason, "completed")
                self.assertEqual(result.exit_code, 0)
                self.assertEqual(result.final_message, "recovered")
                observations = [
                    item["observation"] for item in
                    model.calls[1][0]["history"][0]["tool_calls"]
                ]
                self.assertEqual(observations[0]["status"], "error")
                self.assertEqual(observations[0]["code"], "approval_denied")
                self.assertEqual(observations[1]["status"], "ok")
                self.assertEqual([name for name, _ in calls], ["read_file"])
                denied = [event for event in result.ledger
                          if event["code"] == "approval_denied"]
                self.assertEqual(len(denied), 1)
                self.assertFalse(denied[0]["executed"])
                self.assertEqual(denied[0]["charge"], 0)
                self.assertEqual(
                    [event["charge"] for event in result.ledger
                     if event["tool"] == "read_file"], [1])
                approvals = [event for event in audit.events
                             if event.get("event") == "approval"]
                self.assertEqual(len(approvals), 1)
                self.assertEqual(approvals[0]["choice"], "deny")
                self.assertIsNone(approvals[0]["scope"])
                rendered = json.dumps(
                    {"ledger": result.ledger, "events": audit.events,
                     "output": out.getvalue()}, ensure_ascii=False)
                self.assertNotIn(sentinel, rendered)
                self.assertNotIn("Traceback", rendered)
                # 被拒补丁未执行，文件保持原样。
                self.assertEqual(
                    (self.root / "a.txt").read_text(encoding="utf-8"), "x\n")


class ApprovalTermination(CliApprovalCase):
    # TEST-11-10
    def test_eof_during_approval_stops_with_approval_eof_2_without_execute(self):
        calls = []
        out = io.StringIO()
        approver = ApprovalPort.from_input("", output=out)
        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            "SHOULD_NOT_REACH",
        ])
        audit = RecordingAudit()
        result, _ = self.run_runtime(
            model, approver, handlers=self.handlers(calls), audit=audit)
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.reason, "approval_eof")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.final_message, "")
        self.assertEqual(calls, [])
        self.assertEqual(len(model.calls), 1)
        self.assertFalse(any(event["executed"] for event in result.ledger))
        self.assertEqual({event["charge"] for event in result.ledger}, {0})
        transitions = [(event.get("scope"), event.get("from"), event.get("to"),
                        event.get("reason"))
                       for event in audit.events
                       if event.get("event") == "state_transition"]
        self.assertIn(("step", "running", "stopped", "approval_eof"),
                      transitions)
        self.assertIn(("run", "running", "stopped", "approval_eof"),
                      transitions)
        self.assertIn("approval required", out.getvalue())

        # 一次性命令（TTY，等待时立即 EOF）：stopped/approval_eof，退出 2。
        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            "SHOULD_NOT_REACH",
        ])
        with patch.object(cli, "build_model", return_value=model):
            code, stdout, stderr = self.run_cli(
                ["--model", "mock", "task"], stdin_text="", isatty=True)
        self.assertEqual(code, 2)
        self.assertIn("approval_eof", stdout)
        self.assertIn("approval required", stderr)
        self.assertIn("y=允许一次", stderr)
        self.assertNotIn("Traceback", stdout + stderr)
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf-8"),
                         "x\n")
        self.assertEqual(len(model.calls), 1)
        self.assertNoSession()

    # TEST-11-11
    def test_oneshot_non_tty_unavailable_is_denial_observation_not_direct_blocked(self):
        class NoReadStream:
            def readline(self):
                raise AssertionError("approval input must not be read")

        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            "final after denial",
        ])
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli, "build_model", return_value=model):
            code = cli.main_entry(["--model", "mock", "task"],
                                  NoReadStream(), out, err, False)
        stdout, stderr = out.getvalue(), err.getvalue()
        self.assertEqual(code, 3)
        self.assertIn("final after denial", stdout)
        self.assertIn("blocked blocked_after_denial", stdout)
        self.assertNotIn("approval required", stdout + stderr)
        self.assertNotIn("Traceback", stdout + stderr)
        self.assertEqual(len(model.calls), 2)
        observations = [
            item["observation"] for item in
            model.calls[1][0]["history"][0]["tool_calls"]
        ]
        self.assertEqual(observations[0]["status"], "error")
        self.assertEqual(observations[0]["code"], "approval_unavailable")
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf-8"),
                         "x\n")
        self.assertNoSession()

        # 模型改用只读工具成功后正常完成。
        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            [{"tool": "read_file", "arguments": {"path": "notes.txt"},
              "call_id": "call_1"}],
            "readonly recovered",
        ])
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli, "build_model", return_value=model):
            code = cli.main_entry(["--model", "mock", "task"],
                                  NoReadStream(), out, err, False)
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("readonly recovered", out.getvalue())
        self.assertNotIn("blocked_after_denial", out.getvalue())
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf-8"),
                         "x\n")
        self.assertNoSession()

    # TEST-11-12
    def test_exec_non_tty_unavailable_returns_blocked_3(self):
        class NoReadStream:
            def readline(self):
                raise AssertionError("approval input must not be read")

        requests = (
            {"tool": "apply_patch", "arguments": PATCH_ARGS,
             "call_id": "call_0"},
            {"tool": "run_command", "arguments": CMD_ARGS,
             "call_id": "call_0"},
        )
        for request in requests:
            with self.subTest(tool=request["tool"]):
                model = MockModel(script=[
                    [request],
                    "SHOULD_NOT_REACH",
                ])
                out, err = io.StringIO(), io.StringIO()
                with patch.object(cli, "build_model", return_value=model):
                    code = cli.main_entry(
                        ["exec", "--model", "mock", "--json", "task"],
                        NoReadStream(), out, err, False)
                stdout, stderr = out.getvalue(), err.getvalue()
                self.assertEqual(code, 3)
                self.assertEqual(stderr, "")
                self.assertNotIn("approval required", stdout)
                self.assertEqual(len(stdout.splitlines()), 1)
                data = json.loads(stdout)
                self.assertEqual(data["status"], "blocked")
                self.assertEqual(data["reason"], "approval_unavailable")
                self.assertEqual(data["exit_code"], 3)
                self.assertNotIn("Traceback", stdout + stderr)
                self.assertEqual(len(model.calls), 1)
                denied = [event for event in data["ledger"]
                          if event.get("code") == "approval_unavailable"][-1]
                self.assertEqual(denied["tool"], request["tool"])
                self.assertEqual(denied["stage"], "approval")
                self.assertEqual(denied["code"], "approval_unavailable")
                self.assertFalse(denied["executed"])
                self.assertEqual(denied["charge"], 0)
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf-8"),
                         "x\n")
        self.assertNoSession()

        # 只读任务在 exec 非 TTY 下正常完成。
        model = MockModel(script=[
            [{"tool": "read_file", "arguments": {"path": "notes.txt"},
              "call_id": "call_0"}],
            "readonly done",
        ])
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli, "build_model", return_value=model):
            code = cli.main_entry(
                ["exec", "--model", "mock", "--json", "task"],
                NoReadStream(), out, err, False)
        self.assertEqual(code, 0, err.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["reason"], "completed")
        self.assertEqual(data["exit_code"], 0)
        self.assertNoSession()

    # TEST-11-13
    def test_blocked_after_denial_only_when_no_status_ok_before_final_reply_and_command_nonzero_clears(self):
        # 拒绝后直接最终答复 -> blocked/blocked_after_denial/3。
        calls = []
        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_ARGS,
              "call_id": "call_0"}],
            "final reply",
        ])
        audit = RecordingAudit()
        result, _ = self.run_runtime(
            model, SequenceApprover(["deny"]), handlers=self.handlers(calls),
            audit=audit)
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.reason, "blocked_after_denial")
        self.assertEqual(result.exit_code, 3)
        self.assertEqual(result.final_message, "final reply")
        transitions = [(event.get("scope"), event.get("from"), event.get("to"),
                        event.get("reason"))
                       for event in audit.events
                       if event.get("event") == "state_transition"]
        self.assertIn(("run", "running", "blocked", "blocked_after_denial"),
                      transitions)

        # 拒绝后 run_command 非零退出码仍是 status=ok，清除标记。
        calls = []
        model = MockModel(script=[
            [
                {"tool": "apply_patch", "arguments": PATCH_ARGS,
                 "call_id": "call_0"},
                {"tool": "run_command", "arguments": CMD_ARGS,
                 "call_id": "call_1"},
            ],
            "final after nonzero",
        ])
        result, _ = self.run_runtime(
            model, SequenceApprover(["deny", "once"]),
            handlers=self.handlers(calls, command_exit=2))
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.reason, "completed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.final_message, "final after nonzero")
        self.assertEqual([name for name, _ in calls], ["run_command"])

        # 拒绝后 tool_error 不算成功、不清除标记。
        calls = []

        def raising_read(arguments):
            calls.append(("read_file", arguments))
            raise ToolError("tool_error")

        handlers = self.handlers(calls)
        handlers["read_file"] = raising_read
        model = MockModel(script=[
            [
                {"tool": "apply_patch", "arguments": PATCH_ARGS,
                 "call_id": "call_0"},
                {"tool": "read_file", "arguments": {"path": "notes.txt"},
                 "call_id": "call_1"},
            ],
            "final after tool_error",
        ])
        result, _ = self.run_runtime(
            model, SequenceApprover(["deny"]), handlers=handlers)
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.reason, "blocked_after_denial")
        self.assertEqual(result.exit_code, 3)
        self.assertEqual(result.final_message, "final after tool_error")

        # 拒绝后 patch_write_failed 不算成功、不清除标记。
        calls = []

        def failing_patch(arguments):
            calls.append(("apply_patch", arguments))
            raise ToolError("patch_write_failed")

        handlers = self.handlers(calls)
        handlers["apply_patch"] = failing_patch
        model = MockModel(script=[
            [
                {"tool": "apply_patch", "arguments": PATCH_ARGS,
                 "call_id": "call_0"},
                {"tool": "apply_patch", "arguments": PATCH_B_ARGS,
                 "call_id": "call_1"},
            ],
            "final after patch failure",
        ])
        result, _ = self.run_runtime(
            model, SequenceApprover(["deny", "once"]), handlers=handlers)
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.reason, "blocked_after_denial")
        self.assertEqual(result.exit_code, 3)
        self.assertEqual(result.final_message, "final after patch failure")

        # 拒绝后成功只读工具清除标记。
        calls = []
        model = MockModel(script=[
            [
                {"tool": "apply_patch", "arguments": PATCH_ARGS,
                 "call_id": "call_0"},
                {"tool": "read_file", "arguments": {"path": "notes.txt"},
                 "call_id": "call_1"},
            ],
            "recovered by read",
        ])
        result, _ = self.run_runtime(
            model, SequenceApprover(["deny"]), handlers=self.handlers(calls))
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.final_message, "recovered by read")

        # 较早拒绝被成功观察清除后，最后一次拒绝后仍无成功观察 -> blocked。
        calls = []
        model = MockModel(script=[
            [
                {"tool": "apply_patch", "arguments": PATCH_ARGS,
                 "call_id": "call_0"},
                {"tool": "read_file", "arguments": {"path": "notes.txt"},
                 "call_id": "call_1"},
            ],
            [{"tool": "apply_patch", "arguments": PATCH_B_ARGS,
              "call_id": "call_2"}],
            "final after latest denial",
        ])
        result, _ = self.run_runtime(
            model, SequenceApprover(["deny", "deny"]),
            handlers=self.handlers(calls))
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.reason, "blocked_after_denial")
        self.assertEqual(result.exit_code, 3)
        self.assertEqual(result.final_message, "final after latest denial")

    # TEST-11-14
    def test_waiting_does_not_dispatch_second_call_or_charge_budget(self):
        calls = []
        root = str(self.root)
        handlers = self.handlers(calls)
        registry = ToolRegistry(root=root, sandbox="workspace-write",
                                handlers=handlers)
        ledger = Ledger(max_tool_calls=2, session_id="sess-wait")
        audit = RecordingAudit()
        holder = {}

        class PausingApprover:
            def __init__(self):
                self.calls = []
                self.second_obs = None

            def ask(self, pending):
                self.calls.append(pending)
                gateway = holder["gateway"]
                self.assert_pending = gateway._pending is not None
                self.second_obs = gateway.dispatch(
                    ToolRequest("read_file", {"path": "notes.txt"}, "call_1"))
                self.used_during_wait = ledger.tool_calls_used
                self.events_during_wait = ledger.view()
                return "once"

        approver = PausingApprover()
        gateway = CodingGateway(
            session_id="sess-wait", ledger=ledger, registry=registry,
            root=root, sandbox="workspace-write", approver=approver,
            audit=audit)
        holder["gateway"] = gateway
        first = gateway.dispatch(
            ToolRequest("apply_patch", PATCH_ARGS, "call_0"))
        self.assertEqual(first["status"], "ok")
        self.assertTrue(approver.assert_pending)
        self.assertEqual(approver.second_obs["status"], "error")
        self.assertEqual(approver.second_obs["code"], "approval_pending")
        self.assertEqual(approver.used_during_wait, 0)
        self.assertEqual(approver.events_during_wait, [])
        self.assertEqual([name for name, _ in calls], ["apply_patch"])
        self.assertEqual(ledger.tool_calls_used, 1)
        # 等待期间未分配第二个 dispatch_id；解决后的下一个调用是 2。
        second = gateway.dispatch(
            ToolRequest("read_file", {"path": "notes.txt"}, "call_2"))
        self.assertEqual(second["status"], "ok")
        self.assertEqual([event["dispatch_id"] for event in ledger.view()],
                         [1, 2])
        self.assertEqual(ledger.tool_calls_used, 2)

        # 运行时侧：等待审批不额外消耗回合或预算，也不并发执行。
        model_calls_during_wait = []
        handler_calls = []
        model = MockModel(script=[
            [
                {"tool": "apply_patch", "arguments": PATCH_ARGS,
                 "call_id": "call_0"},
                {"tool": "read_file", "arguments": {"path": "notes.txt"},
                 "call_id": "call_1"},
            ],
            "finished",
        ])

        class ObservingApprover:
            def __init__(self):
                self.calls = []

            def ask(self, pending):
                self.calls.append(pending)
                model_calls_during_wait.append(len(model.calls))
                return "once"

        observing = ObservingApprover()

        def make_handler(name):
            def handler(arguments):
                handler_calls.append(name)
                return envelope_ok({"ok": True})
            return handler

        handlers = {name: make_handler(name) for name in
                    ("list_files", "read_file", "search_text", "apply_patch",
                     "run_command", "git_diff")}
        result, _ = self.run_runtime(
            model, observing, handlers=handlers)
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(observing.calls), 1)
        self.assertEqual(model_calls_during_wait, [1])
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(handler_calls, ["apply_patch", "read_file"])
        tool_events = [event for event in result.ledger
                       if event.get("stage") != "final_capture"]
        self.assertEqual([event["charge"] for event in tool_events],
                         [1, 1])


if __name__ == "__main__":
    unittest.main()
