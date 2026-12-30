import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import cli
from codeagent_lite.coding.audit import read_records, verify_chain
from codeagent_lite.coding.providers import MockModel
from codeagent_lite.coding.tools import ToolRegistry
from test_coding_policy import make_dir_link


def call(tool, **args):
    return {"tool": tool, "arguments": args}


def command(name, *args, **options):
    return call("run_command", command=name, args=list(args), **options)


def edit(path="value.txt", value="good"):
    return call("apply_patch", edits=[{"path": path, "old_text": "bad", "new_text": value}])


TEST = command("python", "-m", "unittest", "test_local")
STATUS = command("git", "status", "--short")


class SandboxCommand(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "repo"
        self.root.mkdir()
        self.outside = self.home / "outside"
        self.outside.mkdir()
        self.enterContext(contextlib.chdir(self.root))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                                     PYTHONDONTWRITEBYTECODE="1"))
        (self.root / "value.txt").write_text("bad\n", encoding="utf-8")
        (self.root / ".env").write_text("PRIVATE_DIFF_SENTINEL", encoding="utf-8")
        (self.root / "test_local.py").write_text(
            "from pathlib import Path\nimport unittest\n"
            "class Local(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        self.assertEqual(Path('value.txt').read_text().strip(), 'good')\n",
            encoding="utf-8")
        for args in (["init", "-q"], ["add", "-f", ".env", "value.txt", "test_local.py"],
                     ["-c", "user.name=Test", "-c", "user.email=a@example.invalid",
                      "-c", "commit.gpgsign=false", "commit", "-qm", "sample"]):
            subprocess.run(["git", *args], check=True, capture_output=True)

    def invoke(self, calls, *, sandbox="workspace-write", auto=True, human=False,
               keys=None, final="done"):
        model = MockModel(script=[calls, final])
        self.model = model
        args = ["--model", "mock", "--sandbox", sandbox]
        if keys is None:
            args.insert(0, "exec")
            if auto:
                args.append("--full-auto")
            if not human:
                args.append("--json")
        stdin = io.StringIO(keys if keys is not None else "y\n")
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(cli, "build_model", return_value=model):
            code = cli.main_entry([*args, "task"], stdin, stdout, stderr, keys is not None)
        self.err = stderr.getvalue()
        self.out = stdout.getvalue()
        if keys is not None:
            return code
        self.assertEqual(stdin.tell(), 0)
        self.assertEqual(self.err, "")
        if human:
            return code
        self.assertEqual(len(self.out.splitlines()), 1)
        data = json.loads(self.out)
        self.assertEqual(code, data["exit_code"])
        self.rows = [e for e in data["ledger"] if e["stage"] != "final_capture"]
        self.audit = self.home / ".codeagent-lite" / "audit" / (data["session_id"] + ".jsonl")
        return data

    def observations(self):
        return [c["observation"] for c in self.model.calls[1][0]["history"][0]["tool_calls"]]

    def events(self):
        self.assertTrue(self.audit.is_file())
        rows = read_records(self.audit)
        self.assertTrue(verify_chain(rows).valid)
        self.assertEqual([r["event"] for r in rows[:2]], ["state_transition", "run_started"])
        self.assertEqual(rows[-1]["event"], "run_finished")
        return rows

    def test_three_by_six_matrix_end_to_end(self):
        for sandbox in ("read-only", "workspace-write", "danger-full-access"):
            with self.subTest(sandbox=sandbox):
                (self.root / "value.txt").write_text("bad\n", encoding="utf-8")
                calls = [call("list_files"), call("read_file", path="value.txt"),
                         call("search_text", query="bad"), call("git_diff"), edit(), TEST]
                data = self.invoke(calls, sandbox=sandbox)
                readonly = sandbox == "read-only"
                self.assertEqual(data["exit_code"], 3 if readonly else 0)
                self.assertEqual([r["tool"] for r in self.rows], [c["tool"] for c in calls])
                expected = ["ok"] * 4 + (["sandbox_denied"] if readonly else ["ok"]) * 2
                self.assertEqual([o["code"] for o in self.observations()], expected)
                self.assertEqual([r["charge"] for r in self.rows], [int(x == "ok") for x in expected])
                self.assertEqual(len(self.model.calls[0][1]), 6)
                if not readonly:
                    self.assertEqual(self.observations()[-1]["data"]["exit_code"], 0)

    def test_readonly_denies_write_and_command_even_with_approval_or_full_auto(self):
        for keys in ("y\na\n", None):
            self.invoke([edit(), TEST], sandbox="read-only", keys=keys)
            self.assertNotIn("approval required", self.err)
            self.assertEqual([o["code"] for o in self.observations()], ["sandbox_denied"] * 2)
        self.assertEqual((self.root / "value.txt").read_text().strip(), "bad")
        self.assertFalse(any(r["executed"] or r["charge"] for r in self.rows))

    def test_workspace_write_blocks_outside_paths_and_symlink_escape(self):
        (self.outside / "leak.py").write_text("raise RuntimeError('OUTSIDE')", encoding="utf-8")
        self.assertTrue(make_dir_link(self.root / "redirect", self.outside))
        calls = [call("read_file", path="redirect/leak.py"), edit("redirect/leak.py"),
                 command("python", "-m", "unittest", "redirect/leak.py"),
                 command("python", "-m", "unittest", "redirect.leak"),
                 command("python", "-m", "unittest", "redirect.leak.invalid-name"),
                 command("python", "-m", "unittest", "discover", "-s", "redirect.leak"),
                 command("git", "status", "redirect"), command("pytest", str(self.outside))]
        if os.name == "posix":
            (self.root / "literal\\path").symlink_to(self.outside, target_is_directory=True)
            calls.append(command("python", "-m", "unittest", r"literal\path/leak.py"))
        with patch.object(ToolRegistry, "handler_for_gateway", return_value=None) as lookup:
            self.invoke(calls)
            lookup.assert_not_called()
        self.assertEqual([o["code"] for o in self.observations()], ["out_of_scope"] * len(calls))
        self.assertNotIn("OUTSIDE", self.out)

    def test_danger_full_access_allows_outside_read_and_command_but_rejects_sensitive_and_unlisted(self):
        path = self.outside / "normal.txt"
        path.write_text("ordinary", encoding="utf-8")
        (self.outside / "test_outside.py").write_text("print('outside executed')", encoding="utf-8")
        outside = command("python", "-m", "unittest", "test_outside", cwd=str(self.outside))
        denied = [command("python", "-m", "unittest", ".ENV"),
                  command("git", "status", ".ssh"), command("npm", "run", "build"),
                  command("cmd", "/c", "echo"), command("git", "status", cwd=".git")]
        self.invoke([*denied, call("read_file", path=str(path)), outside],
                    sandbox="danger-full-access")
        obs = self.observations()
        self.assertEqual([o["code"] for o in obs[:-2]],
                         ["sensitive_file_denied"] + ["command_not_allowed"] * 3 + ["cwd_out_of_scope"])
        self.assertIn("ordinary", obs[-2]["data"]["content"])
        self.assertIn("outside executed", obs[-1]["data"]["stdout"])
        self.assertEqual([r["charge"] for r in self.rows], [0] * 5 + [1, 1])
        self.assertEqual(self.invoke([outside], sandbox="danger-full-access",
                                     auto=False)["reason"], "approval_unavailable")

    def test_apply_patch_remains_workspace_only_in_danger_full_access(self):
        self.invoke([edit(str(self.outside / "value.txt")), edit(".env")],
                    sandbox="danger-full-access", keys="a\n")
        self.assertEqual([o["code"] for o in self.observations()],
                         ["out_of_scope", "sensitive_file_denied"])
        self.assertNotIn("approval required", self.err)
        self.assertFalse((self.outside / "value.txt").exists())

    def test_full_auto_workspace_write_runs_whitelisted_command_and_marks_human_and_json(self):
        calls = [command("python", "-c", "bad"), TEST]
        self.assertEqual(self.invoke(calls, human=True), 0)
        self.assertIn("full_auto=true", self.out)
        self.assertEqual(self.observations()[1]["data"]["exit_code"], 1)
        data = self.invoke(calls)
        self.assertIs(data["full_auto"], True)
        self.assertEqual([r["code"] for r in self.rows], ["command_not_allowed", "ok"])
        self.assertEqual(self.observations()[1]["data"]["exit_code"], 1)

    def test_exec_without_full_auto_non_tty_write_or_command_returns_3_approval_unavailable(self):
        for request in (edit(), STATUS):
            data = self.invoke([request], auto=False)
            self.assertEqual((data["exit_code"], data["reason"]), (3, "approval_unavailable"))
            self.assertFalse(self.rows[0]["executed"])
            self.assertEqual(self.rows[0]["charge"], 0)
        self.assertEqual(self.invoke([call("list_files")], auto=False)["exit_code"], 0)

    def test_git_log_and_show_patch_outputs_rejected_and_end_to_end_leak_blocked(self):
        calls = [command("git", *args) for args in (("show", "HEAD"), ("log", "-p"),
                 ("show", "HEAD:.env"), ("show", "--stat", "HEAD:.env"),
                 ("show", "--stat", "--textconv", "HEAD"))]
        with patch.object(ToolRegistry, "handler_for_gateway", return_value=None) as lookup:
            result = self.invoke(calls)
            lookup.assert_not_called()
        self.assertEqual(result["reason"], "blocked_after_denial")
        self.assertEqual([o["code"] for o in self.observations()], ["command_not_allowed"] * len(calls))
        self.assertNotIn("PRIVATE_DIFF_SENTINEL", str(self.model.calls) + self.out)
        self.assertTrue(all(r["stage"] == "permission" and not r["charge"] for r in self.rows))
        decisions = [e for e in self.events() if e["event"] == "gateway_decision"]
        self.assertEqual([e["code"] for e in decisions], ["command_not_allowed"] * len(calls))

    def test_run_command_grant_covers_exact_command_and_args_only(self):
        self.invoke([STATUS, STATUS, command("git", "status", "--branch")], keys="a\nn\n")
        self.assertEqual(self.err.count("approval required"), 2)
        self.assertEqual([o["code"] for o in self.observations()], ["ok", "ok", "approval_denied"])

    def test_pytest_approval_prompt_uses_only_command_kind(self):
        stub = self.home / ("pytest.exe" if os.name == "nt" else "pytest")
        stub.touch(mode=0o755)
        with patch.dict(os.environ, PATH=str(self.home) + os.pathsep + os.environ["PATH"]):
            self.invoke([command("pytest", "PRIVATE_ARG.py")], keys="n\n")
        self.assertIn("target: pytest", self.err)
        self.assertNotIn("PRIVATE_ARG", self.err)
        self.assertEqual(self.observations()[0]["code"], "approval_denied")

    def test_claim_with_patch_then_passing_test_and_captured_diff_completes(self):
        data = self.invoke([edit(), TEST], final="已修复")
        self.assertEqual((data["status"], data["exit_code"]), ("completed", 0))
        self.assertEqual(data["verifier"]["result"], "verified")
        self.assertIn("Ran 1 test", self.observations()[1]["data"]["stderr"])
        events = self.events()
        finished = [r for r in events if r["event"] == "tool_finished"]
        self.assertEqual([r["tool"] for r in finished], ["apply_patch", "run_command"])
        self.assertEqual(finished[-1]["exit_code"], 0)
        self.assertFalse(finished[-1]["timed_out"])
        self.assertTrue(any(e["event"] == "diff_captured" and e["trigger"] == "final_capture"
                            and e["status"] == "ok" for e in events))
        self.assertFalse((self.home / ".codeagent-lite" / "sessions").exists())

    def test_claim_with_last_test_failed_stops_unverified_2(self):
        data = self.invoke([edit(value="wrong"), TEST], final="测试通过")
        self.assertEqual((data["status"], data["reason"], data["exit_code"]),
                         ("stopped", "unverified", 2))
        self.assertIn("last_test_failed", data["verifier"]["missing_evidence"])
        self.assertEqual(self.observations()[1]["data"]["exit_code"], 1)
        self.assertEqual(data["verifier"]["result"], "unverified")
        self.assertEqual([r["result"] for r in self.events() if r["event"] == "verifier_result"],
                         ["unverified"])

    def test_claim_with_git_status_exit_zero_is_not_test_evidence(self):
        data = self.invoke([edit(), STATUS], final="tests pass")
        self.assertEqual(self.observations()[1]["data"]["exit_code"], 0)
        self.assertIn("missing_test_pass", data["verifier"]["missing_evidence"])

    def test_audit_write_failure_fail_closed_denies_write_and_command_audit_unavailable(self):
        (self.home / ".codeagent-lite").write_text("not a directory", encoding="utf-8")
        start = subprocess.Popen
        commands = []

        def track(argv, **kwargs):
            if "-m" in argv:
                commands.append(argv)
            return start(argv, **kwargs)

        with patch("subprocess.Popen", side_effect=track):
            data = self.invoke([TEST])
        self.assertEqual(commands, [])
        self.assertIn("audit_unavailable", data["warnings"])
        self.assertEqual(self.rows[0]["code"], "audit_unavailable")
        self.assertEqual(self.rows[0]["charge"], 0)
