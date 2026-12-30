import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from codeagent_lite.coding.approval import (
    ApprovalPolicy,
    ApprovalPort,
    ApprovalRequest,
    approval_event,
    build_approval_request,
    format_prompt,
    parse_key,
)

PATCH_ARGS = {"edits": [{"path": "a.txt", "old_text": "x", "new_text": "y"}]}
CMD_ARGS = {"command": "python", "args": ["-m", "unittest"]}


class ApprovalTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


class KeyParsing(ApprovalTestCase):
    # TEST-11-01
    def test_key_parsing_y_once_a_session_n_enter_other_deny(self):
        cases = {
            "y\n": "once",
            "y": "once",
            "y\r\n": "once",
            "a\n": "session",
            "a": "session",
            "n\n": "deny",
            "n": "deny",
            "\n": "deny",
            "\r\n": "deny",
            "": "deny",
            "Y\n": "deny",
            "A\n": "deny",
            "N\n": "deny",
            "yes\n": "deny",
            "yy\n": "deny",
            " y\n": "deny",
            "y \n": "deny",
            "x\n": "deny",
            "\x00\n": "deny",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_key(raw), expected)

        # 内存流入口：y/a/n/回车/无效键与 EOF 的区分。
        pending = build_approval_request(
            "apply_patch", PATCH_ARGS, "workspace-write", dispatch_id=1
        ).to_pending()
        for raw, expected in (("y\n", "once"), ("a\n", "session"),
                              ("n\n", "deny"), ("\n", "deny"),
                              ("YES-SENTINEL\n", "deny")):
            with self.subTest(stream=raw):
                out = io.StringIO()
                port = ApprovalPort.from_input(raw, output=out)
                self.assertEqual(port.ask(pending), expected)
        # 空流即 EOF，不是空白行。
        self.assertEqual(
            ApprovalPort.from_input("", output=io.StringIO()).ask(pending),
            "eof")
        # 非可用端口返回 unavailable。
        self.assertEqual(
            ApprovalPort(available=False).ask(pending), "unavailable")
        # 按键解析不依赖终端库。
        self.assertNotIn("rich", sys.modules)
        self.assertNotIn("prompt_toolkit", sys.modules)


class GrantScope(ApprovalTestCase):
    # TEST-11-04
    def test_apply_patch_session_grant_covers_workspace_nonsensitive_only(self):
        policy = ApprovalPolicy(root=str(self.root), sandbox="workspace-write",
                                session_id="sess-1")
        self.assertEqual(policy.grant("apply_patch", PATCH_ARGS),
                         "apply_patch_workspace")
        self.assertTrue(policy.check("apply_patch", PATCH_ARGS))
        self.assertTrue(policy.check("apply_patch", {
            "edits": [{"path": "b.txt", "create_text": "new\n"}],
        }))
        sensitive_and_escape = [
            {"edits": [{"path": ".env", "old_text": "x", "new_text": "y"}]},
            {"edits": [{"path": ".ENV", "create_text": "x"}]},
            {"edits": [{"path": ".git/config", "old_text": "x",
                        "new_text": "y"}]},
            {"edits": [{"path": "id_ed25519", "create_text": "x"}]},
            {"edits": [{"path": "keys/server.pem", "create_text": "x"}]},
            {"edits": [{"path": "../outside.txt", "create_text": "x"}]},
            {"edits": [{"path": str(self.root / "abs.txt"),
                        "create_text": "x"}]},
        ]
        for arguments in sensitive_and_escape:
            with self.subTest(arguments=arguments):
                self.assertFalse(policy.check("apply_patch", arguments))
        # 敏感/越界目标本身不能建立授权。
        other = ApprovalPolicy(root=str(self.root), sandbox="workspace-write")
        self.assertIsNone(other.grant(
            "apply_patch",
            {"edits": [{"path": ".env", "create_text": "x"}]}))
        self.assertFalse(other.check("apply_patch", PATCH_ARGS))

        # danger-full-access 同样只覆盖工作区内非敏感文件。
        danger = ApprovalPolicy(root=str(self.root),
                                sandbox="danger-full-access")
        self.assertEqual(danger.grant("apply_patch", PATCH_ARGS),
                         "apply_patch_workspace")
        self.assertTrue(danger.check("apply_patch", {
            "edits": [{"path": "inside.txt", "create_text": "ok\n"}],
        }))
        self.assertFalse(danger.check("apply_patch", {
            "edits": [{"path": "../outside.txt", "create_text": "x"}],
        }))
        self.assertFalse(danger.check("apply_patch", {
            "edits": [{"path": ".env", "old_text": "x", "new_text": "y"}],
        }))

    # TEST-11-05
    def test_run_command_grant_covers_exact_command_and_args_only(self):
        policy = ApprovalPolicy(root=str(self.root), sandbox="workspace-write",
                                session_id="sess-1")
        self.assertEqual(policy.grant("run_command", CMD_ARGS),
                         "command_exact")
        self.assertTrue(policy.check("run_command", CMD_ARGS))
        self.assertTrue(policy.check("run_command", {
            "command": "python", "args": ["-m", "unittest"],
            "timeout_seconds": 30,
        }))
        different = [
            {"command": "python", "args": ["-m", "pytest"]},
            {"command": "python", "args": ["-m", "unittest", "-v"]},
            {"command": "python", "args": ["-m"]},
            {"command": "pytest", "args": ["-m", "unittest"]},
            {"command": "python", "args": ["-m", "unittest-extra"]},
            {"command": "python", "args": ["unittest", "-m"]},
            {"command": "python", "args": ["-m", "unittest "], },
            {"command": "python3", "args": ["-m", "unittest"]},
        ]
        for arguments in different:
            with self.subTest(arguments=arguments):
                self.assertFalse(policy.check("run_command", arguments))
        # 不同 command 或 args 再授权只扩大对应精确组合，不泛化前缀。
        self.assertEqual(policy.grant("run_command", {
            "command": "pytest", "args": ["-q"],
        }), "command_exact")
        self.assertTrue(policy.check("run_command", {
            "command": "pytest", "args": ["-q"],
        }))
        self.assertFalse(policy.check("run_command", {
            "command": "pytest", "args": ["-q", "tests"],
        }))
        self.assertFalse(policy.check("apply_patch", PATCH_ARGS))

    # TEST-11-06
    def test_grant_cleared_on_sandbox_switch_resume_and_new_session(self):
        policy = ApprovalPolicy(root=str(self.root), sandbox="workspace-write",
                                session_id="sess-1")
        self.assertEqual(policy.grant("apply_patch", PATCH_ARGS),
                         "apply_patch_workspace")
        self.assertEqual(policy.grant("run_command", CMD_ARGS),
                         "command_exact")
        # 同一沙箱重复设置不算切换，授权保留。
        policy.switch_sandbox("workspace-write")
        self.assertTrue(policy.check("apply_patch", PATCH_ARGS))
        self.assertTrue(policy.check("run_command", CMD_ARGS))

        # 切换沙箱清空全部授权，切回也不恢复。
        policy.switch_sandbox("danger-full-access")
        self.assertFalse(policy.check("apply_patch", PATCH_ARGS))
        self.assertFalse(policy.check("run_command", CMD_ARGS))
        policy.switch_sandbox("workspace-write")
        self.assertFalse(policy.check("apply_patch", PATCH_ARGS))
        self.assertFalse(policy.check("run_command", CMD_ARGS))

        # resume 清空授权。
        policy.grant("apply_patch", PATCH_ARGS)
        policy.grant("run_command", CMD_ARGS)
        policy.resume(session_id="sess-1", sandbox="workspace-write")
        self.assertFalse(policy.check("apply_patch", PATCH_ARGS))
        self.assertFalse(policy.check("run_command", CMD_ARGS))

        # 新会话清空授权。
        policy.grant("apply_patch", PATCH_ARGS)
        policy.new_session("sess-2")
        self.assertEqual(policy.session_id, "sess-2")
        self.assertFalse(policy.check("apply_patch", PATCH_ARGS))

        # 全新策略对象没有任何授权。
        fresh = ApprovalPolicy(root=str(self.root), sandbox="workspace-write",
                               session_id="sess-3")
        self.assertFalse(fresh.check("apply_patch", PATCH_ARGS))
        self.assertFalse(fresh.check("run_command", CMD_ARGS))


class PromptAndRecord(ApprovalTestCase):
    # TEST-11-02 的提示字段部分（执行一次与扣费在 T21 接入网关后验证）。
    def test_prompt_fields_include_tool_target_impact_sandbox_and_persistence(self):
        request = build_approval_request(
            "apply_patch",
            {"edits": [
                {"path": "src/a.py", "old_text": "x", "new_text": "y"},
                {"path": "src/b.py", "create_text": "new\n"},
            ]},
            "workspace-write", dispatch_id=7)
        self.assertIsInstance(request, ApprovalRequest)
        self.assertEqual(request.tool, "apply_patch")
        self.assertIn("src/a.py", request.target)
        self.assertIn("src/b.py", request.target)
        self.assertEqual(request.sandbox, "workspace-write")
        self.assertIs(request.persistent, False)
        self.assertTrue(request.impact)
        pending = request.to_pending()
        for key in ("dispatch_id", "tool", "target", "impact", "sandbox",
                    "persistent"):
            self.assertIn(key, pending)
        prompt = format_prompt(pending)
        for expected in ("apply_patch", "src/a.py", "src/b.py", request.impact,
                         "workspace-write", "persistent: false",
                         "y=允许一次", "a=本会话都允许", "n/回车=拒绝"):
            self.assertIn(expected, prompt)

        command = build_approval_request(
            "run_command", CMD_ARGS, "danger-full-access", dispatch_id=8)
        self.assertEqual(command.tool, "run_command")
        self.assertIn("python -m unittest", command.target)
        self.assertIn("danger-full-access", format_prompt(command))

        out = io.StringIO()
        port = ApprovalPort.from_input("y\n", output=out)
        self.assertEqual(port.ask(pending), "once")
        for expected in ("apply_patch", "src/a.py", "workspace-write",
                         "persistent: false", "y=允许一次"):
            self.assertIn(expected, out.getvalue())
        # y 只返回 once，不建立会话授权。
        policy = ApprovalPolicy(root=str(self.root), sandbox="workspace-write")
        self.assertFalse(policy.check("apply_patch", PATCH_ARGS))

    # TEST-11-09
    def test_approval_record_stores_choice_only_not_raw_input(self):
        sentinel = "RAW-INPUT-SENTINEL-9876"
        out = io.StringIO()

        class SentinelStream:
            def readline(self_inner):
                return "a\n"

            def __repr__(self_inner):
                return f"SentinelStream({sentinel})"

        pending = build_approval_request(
            "apply_patch", PATCH_ARGS, "workspace-write", dispatch_id=1
        ).to_pending()
        port = ApprovalPort(SentinelStream(), output=out)
        choice = port.ask(pending)
        self.assertEqual(choice, "session")
        # 端口只返回选择，不把原始输入保存为属性。
        self.assertFalse(any(isinstance(value, str) and sentinel in value
                             for value in port.__dict__.values()))

        event = approval_event(1, "apply_patch", choice)
        self.assertEqual(set(event), {"event", "dispatch_id", "tool", "choice",
                                      "scope"})
        self.assertEqual(event["event"], "approval")
        self.assertEqual(event["choice"], "session")
        self.assertEqual(event["scope"], "apply_patch_workspace")
        rendered = json.dumps(event, ensure_ascii=False)
        self.assertNotIn(sentinel, rendered)
        self.assertNotIn("\\n", rendered)

        # 非 session 选择不携带作用域（null）；无效选择归一为 deny。
        once = approval_event(2, "run_command", "once")
        self.assertIsNone(once["scope"])
        denied = approval_event(3, "run_command", "not-a-choice")
        self.assertEqual(denied["choice"], "deny")
        self.assertIsNone(denied["scope"])
        # 所有事件字段都不含原始输入键。
        for choice_value in ("once", "session", "deny", "unavailable", "eof",
                             "canceled"):
            event = approval_event(4, "run_command", choice_value)
            self.assertNotIn("raw", event)
            self.assertNotIn("input", event)


if __name__ == "__main__":
    unittest.main()
