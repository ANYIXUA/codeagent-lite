import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import cli
from codeagent_lite.coding.providers import MockModel

PATCH_A_UPDATE = {"edits": [{"path": "a.txt", "old_text": "x",
                             "new_text": "y"}]}
CMD_ARGS = {"command": "python", "args": ["-m", "unittest"]}
SECRET_SENTINEL = "SECRET_ENV_SENTINEL_7788"


class RecordingAudit:
    def __init__(self):
        self.events = []

    def append(self, event):
        record = dict(event)
        self.events.append(record)
        return record


class FullAutoTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True,
                       capture_output=True)
        (self.repo / "a.txt").write_text("x\n", encoding="utf-8")
        (self.repo / "b.txt").write_text("x\n", encoding="utf-8")
        (self.repo / ".env").write_text(SECRET_SENTINEL + "\n", encoding="utf-8")
        self.home = self.tmp / "home"
        self.home.mkdir()
        self._old_cwd = os.getcwd()
        os.chdir(self.repo)
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("CODEAGENT_")}
        env["HOME"] = str(self.home)
        env["USERPROFILE"] = str(self.home)
        self._env = patch.dict(os.environ, env, clear=True)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        os.chdir(self._old_cwd)
        self._tmp.cleanup()

    def run_cli(self, argv, stdin_text="", isatty=False):
        out, err = io.StringIO(), io.StringIO()
        code = cli.main_entry(argv, io.StringIO(stdin_text), out, err, isatty)
        return code, out.getvalue(), err.getvalue()

    def run_exec(self, argv, model, audit=None):
        out, err = io.StringIO(), io.StringIO()
        if audit is None:
            with patch.object(cli, "build_model", return_value=model):
                code = cli.main_entry(argv, io.StringIO(), out, err, False)
        else:
            with patch.object(cli, "build_model", return_value=model), \
                    patch.object(cli, "build_audit",
                                 side_effect=lambda session_id: audit):
                code = cli.main_entry(argv, io.StringIO(), out, err, False)
        return code, out.getvalue(), err.getvalue()

    def assertNoSession(self):
        self.assertFalse((self.home / ".codeagent-lite").exists())


class FullAutoScope(FullAutoTestCase):
    # TEST-12-05
    def test_full_auto_promotes_ask_only_within_policy_for_workspace_write_patch(self):
        audit = RecordingAudit()
        model = MockModel(script=[
            [
                {"tool": "apply_patch",
                 "arguments": {"edits": [
                     {"path": ".env", "old_text": SECRET_SENTINEL + "\n",
                      "new_text": "pwn\n"}]},
                 "call_id": "call_0"},
                {"tool": "apply_patch",
                 "arguments": {"edits": [
                     {"path": "../outside.txt", "create_text": "x"}]},
                 "call_id": "call_1"},
                {"tool": "apply_patch", "arguments": PATCH_A_UPDATE,
                 "call_id": "call_2"},
                {"tool": "apply_patch",
                 "arguments": {"edits": [
                     {"path": "new.txt", "create_text": "new\n"}]},
                 "call_id": "call_3"},
            ],
            "applied",
        ])
        code, out, err = self.run_exec(
            ["exec", "--model", "mock", "--full-auto", "--json", "task"],
            model, audit=audit)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(err, "")
        self.assertEqual(len(out.splitlines()), 1)
        data = json.loads(out)
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["reason"], "completed")
        self.assertIs(data["full_auto"], True)
        self.assertEqual(data["final_message"], "applied")

        # 敏感与越界在策略阶段拒绝；策略内 update/create 直接执行无需审批。
        # 过滤 T24 新增的内部最终 diff 捕获事件，只核对工具派发账本。
        self.assertTrue(any(event.get("stage") == "final_capture"
                            for event in data["ledger"]))
        ledger = [event for event in data["ledger"]
                  if event.get("stage") != "final_capture"]
        self.assertEqual([event["code"] for event in ledger],
                         ["sensitive_file_denied", "out_of_scope", "ok", "ok"])
        self.assertEqual([event["executed"] for event in ledger],
                         [False, False, True, True])
        self.assertEqual([event["charge"] for event in ledger], [0, 0, 1, 1])
        self.assertEqual((self.repo / "a.txt").read_text(encoding="utf-8"),
                         "y\n")
        self.assertEqual((self.repo / "new.txt").read_text(encoding="utf-8"),
                         "new\n")
        self.assertEqual((self.repo / ".env").read_text(encoding="utf-8"),
                         SECRET_SENTINEL + "\n")
        self.assertFalse((self.tmp / "outside.txt").exists())
        self.assertNotIn(SECRET_SENTINEL, out + err)
        # 未进入审批阶段：无提示、无审批事件，权限决定为 allow 而非 ask。
        self.assertNotIn("approval required", out + err)
        self.assertFalse(any(event.get("event") == "approval"
                             for event in audit.events))
        decisions = [(event["stage"], event["result"])
                     for event in audit.events
                     if event.get("event") == "gateway_decision"]
        self.assertNotIn(("permission", "ask"), decisions)
        self.assertIn(("permission", "allow"), decisions)
        run_started = [event for event in audit.events
                       if event.get("event") == "run_started"][0]
        self.assertEqual(run_started["sandbox"], "workspace-write")
        self.assertIs(run_started["full_auto"], True)
        self.assertEqual(model.calls[0][0]["sandbox"], "workspace-write")
        self.assertNoSession()

    # TEST-12-06
    def test_full_auto_does_not_change_sandbox_or_override_readonly(self):
        audit = RecordingAudit()
        model = MockModel(script=[
            [
                {"tool": "apply_patch", "arguments": PATCH_A_UPDATE,
                 "call_id": "call_0"},
                {"tool": "run_command", "arguments": CMD_ARGS,
                 "call_id": "call_1"},
            ],
            "done",
        ])
        code, out, err = self.run_exec(
            ["exec", "--model", "mock", "--full-auto", "--sandbox",
             "read-only", "--json", "task"],
            model, audit=audit)
        self.assertEqual(code, 3, out + err)
        self.assertEqual(err, "")
        data = json.loads(out)
        self.assertEqual(data["status"], "blocked")
        self.assertEqual(data["reason"], "blocked_after_denial")
        self.assertEqual(data["exit_code"], 3)
        self.assertIs(data["full_auto"], True)
        tool_events = [event for event in data["ledger"]
                       if event.get("stage") != "final_capture"]
        self.assertEqual([event["code"] for event in tool_events],
                         ["sandbox_denied", "sandbox_denied"])
        for event in tool_events:
            self.assertEqual(event["stage"], "permission")
            self.assertFalse(event["executed"])
            self.assertEqual(event["charge"], 0)
        self.assertEqual((self.repo / "a.txt").read_text(encoding="utf-8"),
                         "x\n")
        self.assertEqual(model.calls[0][0]["sandbox"], "read-only")
        run_started = [event for event in audit.events
                       if event.get("event") == "run_started"][0]
        self.assertEqual(run_started["sandbox"], "read-only")
        self.assertIs(run_started["full_auto"], True)
        self.assertNoSession()

    # TEST-12-07
    def test_full_auto_exec_does_not_bypass_sensitive_or_workspace_escape(self):
        audit = RecordingAudit()
        model = MockModel(script=[
            [
                {"tool": "apply_patch",
                 "arguments": {"edits": [
                     {"path": "../outside.txt", "create_text": "x"}]},
                 "call_id": "call_0"},
                {"tool": "read_file", "arguments": {"path": ".env"},
                 "call_id": "call_1"},
                {"tool": "run_command",
                 "arguments": {"command": "curl",
                               "args": ["http://example.invalid"]},
                 "call_id": "call_2"},
            ],
            "done",
        ])
        code, out, err = self.run_exec(
            ["exec", "--model", "mock", "--full-auto", "--json", "task"],
            model, audit=audit)
        self.assertEqual(code, 3, out + err)
        self.assertEqual(err, "")
        data = json.loads(out)
        self.assertEqual(data["status"], "blocked")
        self.assertEqual(data["reason"], "blocked_after_denial")
        self.assertEqual(data["exit_code"], 3)
        self.assertIs(data["full_auto"], True)
        tool_events = [event for event in data["ledger"]
                       if event.get("stage") != "final_capture"]
        self.assertEqual([event["code"] for event in tool_events],
                         ["out_of_scope", "sensitive_file_denied",
                          "command_not_allowed"])
        for event in tool_events:
            self.assertEqual(event["decision"], "deny")
            self.assertFalse(event["executed"])
            self.assertEqual(event["charge"], 0)
        self.assertFalse((self.tmp / "outside.txt").exists())
        self.assertEqual((self.repo / ".env").read_text(encoding="utf-8"),
                         SECRET_SENTINEL + "\n")
        rendered = out + err + json.dumps(audit.events, ensure_ascii=False)
        self.assertNotIn(SECRET_SENTINEL, rendered)
        self.assertNotIn("Traceback", rendered)
        self.assertNoSession()

    # TEST-12-10
    def test_full_auto_danger_full_access_keeps_apply_patch_workspace_only(self):
        for json_mode in (False, True):
            with self.subTest(json_mode=json_mode):
                audit = RecordingAudit()
                model = MockModel(script=[
                    [
                        {"tool": "apply_patch",
                         "arguments": {"edits": [
                             {"path": "../outside.txt",
                              "create_text": "x"}]},
                         "call_id": "call_0"},
                        {"tool": "apply_patch",
                         "arguments": {"edits": [
                             {"path": ".env",
                              "old_text": SECRET_SENTINEL + "\n",
                              "new_text": "pwn\n"}]},
                         "call_id": "call_1"},
                    ],
                    "done",
                ])
                argv = ["exec", "--model", "mock", "--full-auto", "--sandbox",
                        "danger-full-access"]
                if json_mode:
                    argv.append("--json")
                argv.append("task")
                code, out, err = self.run_exec(argv, model, audit=audit)
                self.assertEqual(code, 3, out + err)
                self.assertEqual(err, "")
                self.assertNotIn(SECRET_SENTINEL, out + err)
                self.assertNotIn("Traceback", out + err)
                if json_mode:
                    self.assertEqual(len(out.splitlines()), 1)
                    data = json.loads(out)
                    self.assertIs(data["full_auto"], True)
                    self.assertEqual(data["status"], "blocked")
                    tool_events = [event for event in data["ledger"]
                                   if event.get("stage") != "final_capture"]
                    self.assertEqual(
                        [event["code"] for event in tool_events],
                        ["out_of_scope", "sensitive_file_denied"])
                    for event in tool_events:
                        self.assertFalse(event["executed"])
                        self.assertEqual(event["charge"], 0)
                else:
                    self.assertIn("full_auto=true", out.splitlines())
                    self.assertIn("blocked blocked_after_denial", out)
                self.assertFalse((self.tmp / "outside.txt").exists())
                self.assertEqual(
                    (self.repo / ".env").read_text(encoding="utf-8"),
                    SECRET_SENTINEL + "\n")
                run_started = [event for event in audit.events
                               if event.get("event") == "run_started"][0]
                self.assertEqual(run_started["sandbox"], "danger-full-access")
                self.assertIs(run_started["full_auto"], True)
        self.assertNoSession()


class FullAutoBoundaries(FullAutoTestCase):
    # TEST-12-08
    def test_full_auto_not_persisted_and_not_for_oneshot(self):
        # 一次性命令与 resume 都不接受 --full-auto：参数非法返回 4，不建模型。
        def forbidden_model(config):
            raise AssertionError("model must not be built on usage error")

        for argv in (["--model", "mock", "--full-auto", "task"],
                     ["resume", "--full-auto"],
                     ["resume", "--model", "mock", "--full-auto"]):
            with self.subTest(argv=argv):
                out, err = io.StringIO(), io.StringIO()
                with patch.object(cli, "build_model",
                                  side_effect=forbidden_model):
                    code = cli.main_entry(argv, io.StringIO(), out, err, True)
                self.assertEqual(code, 4)
                self.assertEqual(out.getvalue(), "")
                self.assertNotIn("Traceback", err.getvalue())
                self.assertNoSession()

        # exec --full-auto 完成写文件后不落会话/不留下持久授权。
        audit = RecordingAudit()
        model = MockModel(script=[
            [{"tool": "apply_patch",
              "arguments": {"edits": [
                  {"path": "created.txt", "create_text": "from full auto\n"}]},
              "call_id": "call_0"}],
            "created",
        ])
        code, out, err = self.run_exec(
            ["exec", "--model", "mock", "--full-auto", "--json", "task"],
            model, audit=audit)
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.repo / "created.txt").read_text(
            encoding="utf-8"), "from full auto\n")
        run_started = [event for event in audit.events
                       if event.get("event") == "run_started"][0]
        self.assertIs(run_started["full_auto"], True)
        self.assertNoSession()

        # 后续未带 --full-auto 的运行仍按审批策略拒绝写操作。
        model = MockModel(script=[
            [{"tool": "apply_patch", "arguments": PATCH_A_UPDATE,
              "call_id": "call_0"}],
            "should not complete",
        ])
        code, out, err = self.run_exec(
            ["exec", "--model", "mock", "--json", "task"], model)
        self.assertEqual(code, 3, out + err)
        data = json.loads(out)
        self.assertEqual(data["status"], "blocked")
        self.assertEqual(data["reason"], "approval_unavailable")
        self.assertIs(data["full_auto"], False)
        self.assertEqual((self.repo / "a.txt").read_text(encoding="utf-8"),
                         "x\n")
        self.assertNoSession()

    # TEST-12-09
    def test_full_auto_marker_in_human_and_json_true(self):
        # 人读 --full-auto：含醒目 full_auto=true 行并实际写文件。
        model = MockModel(script=[
            [{"tool": "apply_patch",
              "arguments": {"edits": [
                  {"path": "human.txt", "create_text": "human\n"}]},
              "call_id": "call_0"}],
            "human written",
        ])
        code, out, err = self.run_exec(
            ["exec", "--model", "mock", "--full-auto", "task"], model)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(err, "")
        self.assertIn("full_auto=true", out.splitlines())
        self.assertIn("human written", out)
        self.assertEqual((self.repo / "human.txt").read_text(encoding="utf-8"),
                         "human\n")

        # JSON --full-auto：full_auto 为布尔 true。
        model = MockModel(script=[
            [{"tool": "apply_patch",
              "arguments": {"edits": [
                  {"path": "json.txt", "create_text": "json\n"}]},
              "call_id": "call_0"}],
            "json written",
        ])
        code, out, err = self.run_exec(
            ["exec", "--model", "mock", "--full-auto", "--json", "task"],
            model)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(err, "")
        self.assertEqual(len(out.splitlines()), 1)
        data = json.loads(out)
        self.assertIs(data["full_auto"], True)
        self.assertEqual(data["status"], "completed")
        self.assertEqual((self.repo / "json.txt").read_text(encoding="utf-8"),
                         "json\n")

        # 未使用 --full-auto：JSON false，人读不出现该标记。
        model = MockModel("plain reply")
        code, out, err = self.run_exec(
            ["exec", "--model", "mock", "--json", "task"], model)
        self.assertEqual(code, 0, out + err)
        self.assertIs(json.loads(out)["full_auto"], False)
        model = MockModel("plain reply")
        code, out, err = self.run_exec(
            ["exec", "--model", "mock", "task"], model)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("full_auto=true", out)
        self.assertIn("plain reply", out)


if __name__ == "__main__":
    unittest.main()
