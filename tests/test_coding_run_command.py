import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding.audit import AuditError, AuditWriter, verify_chain
from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.tools import ToolRegistry, byte_size


class CommandCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "repo"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                                     PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8"))
        self.writer = AuditWriter(self.home / "audit.jsonl", "cmd")
        self.ledger = Ledger(max_tool_calls=15, session_id="cmd")
        self.registry = ToolRegistry(str(self.root), "workspace-write")
        self.gateway = CodingGateway("cmd", self.ledger, self.registry, str(self.root),
                                     "workspace-write", full_auto=True, audit=self.writer)

    def issue(self, command, *args, **options):
        arguments = dict(command=command, args=list(args), **options)
        return self.gateway.dispatch(ToolRequest("run_command", arguments))

    def records(self, event=None):
        rows = [json.loads(line) for line in self.writer.path.read_text("utf-8").splitlines()]
        self.assertTrue(verify_chain(rows).valid)
        return [r for r in rows if not event or r["event"] == event]

    def fixture(self, body="pass"):
        (self.root / "test_fixture.py").write_text(
            "import os, sys, unittest\nfrom pathlib import Path\n"
            "class TestFixture(unittest.TestCase):\n    def test_example(self):\n"
            + "".join("        " + line + "\n" for line in body.splitlines()),
            encoding="utf-8")

    def execute(self, *extra, **options):
        return self.issue("python", "-m", "unittest", "test_fixture", *extra, **options)


class RunCommand(CommandCase):
    def test_missing_audit_port_fails_closed_before_command_start(self):
        self.fixture()
        gateway = CodingGateway("cmd", self.ledger, self.registry, str(self.root),
                                "workspace-write", full_auto=True)
        with patch("subprocess.Popen", wraps=subprocess.Popen) as spawn:
            obs = gateway.dispatch(ToolRequest("run_command", {
                "command": "python", "args": ["-m", "unittest", "test_fixture"]}))
        self.assertEqual(obs["code"], "audit_unavailable")
        spawn.assert_not_called()
        self.assertEqual(self.ledger.tool_calls_used, 0)

    def test_allowed_python_unittest_and_git_readonly_commands_run(self):
        self.fixture("print('fixture executed')")
        (self.root / ".env").write_text("PRIVATE_DIFF_SENTINEL", encoding="utf-8")
        for args in (["init", "-q"], ["add", "-f", ".env", "test_fixture.py"],
                     ["-c", "user.name=Test", "-c", "user.email=a@example.invalid",
                      "-c", "commit.gpgsign=false", "commit", "-qm", "sample"]):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)
        result = self.issue("python", "-m", "unittest")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["data"]["exit_code"], 0)
        self.assertIn("fixture executed", result["data"]["stdout"])
        self.assertIn("Ran 1 test", result["data"]["stderr"])
        for args in (("log", "--oneline"), ("show", "--stat", "HEAD"),
                     ("show", "--name-only", "HEAD"), ("show", "--no-patch", "HEAD")):
            obs = self.issue("git", *args)
            self.assertEqual(obs["data"]["exit_code"], 0)
            self.assertIn("sample", obs["data"]["stdout"])
            self.assertNotIn("PRIVATE_DIFF_SENTINEL", str(obs))
        self.assertEqual(self.issue("git", "status", "--porcelain")["data"]["stdout"], "")

    def test_shell_metachar_single_arg_value_passed_not_interpreted_and_pipeline_structures_rejected(self):
        (self.root / "test_fixture.py").write_text(
            "import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
        value = "filter;|$(echo side_effect)" + chr(96) + "echo" + chr(96)
        with patch("subprocess.Popen", wraps=subprocess.Popen) as spawn:
            obs = self.execute("-k", value)
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(json.loads(obs["data"]["stdout"])[-2:], ["-k", value])
        self.assertIs(spawn.call_args.kwargs["shell"], False)
        self.assertEqual(spawn.call_args.args[0][-1], value)
        self.assertEqual(self.execute("|", "more")["code"], "command_not_allowed")

    def test_nonzero_exit_code_is_status_ok_command_result_and_unwhitelisted_rejected_before_handler(self):
        self.fixture("self.fail('fixture failure')")
        obs = self.execute()
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["data"]["exit_code"], 1)
        self.assertIn("fixture failure", obs["data"]["stderr"])
        with patch.object(self.registry, "handler_for_gateway") as lookup:
            self.assertEqual(self.issue("python", "-c", "x")["code"], "command_not_allowed")
            lookup.assert_not_called()
        self.assertEqual(self.ledger.tool_calls_used, 1)

    def test_cwd_defaults_to_repo_root_and_rejects_escape_or_sensitive(self):
        self.fixture("print(Path.cwd().resolve())")
        sub = self.root / "sub"
        sub.mkdir()
        with contextlib.chdir(sub):
            obs = self.execute()
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(Path(obs["data"]["stdout"].strip()), self.root.resolve())
        for cwd in ("../outside", ".git", ".ssh"):
            self.assertEqual(self.execute(cwd=cwd)["code"], "cwd_out_of_scope")
        self.assertEqual(self.ledger.tool_calls_used, 1)

    def test_child_env_has_no_codeagent_vars_case_insensitive_and_no_stdin(self):
        self.fixture("self.assertFalse(any(k.upper().startswith('CODEAGENT_') for k in os.environ))\n"
                     "self.assertEqual(sys.stdin.read(), '')\nprint(os.environ['KEEP_ME'])")
        with patch.dict(os.environ, CODEAGENT_LITE_MODEL_API_KEY="MODEL_SENTINEL",
                        CODEAGENT_LITE_BOCHA_API_KEY="BOCHA_SENTINEL",
                        CodeAgent_Custom="OTHER_SENTINEL", KEEP_ME="ordinary"):
            obs = self.execute()
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["data"]["exit_code"], 0)
        self.assertEqual(obs["data"]["stdout"].strip(), "ordinary")
        self.assertNotIn("SENTINEL", str(obs) + str(self.records()))

    def test_stdout_stderr_tail_32kib_truncation_flags_and_envelope_cap(self):
        self.fixture("print('HEAD RECORD')\nprint('中文' * 20000)\n"
                     "print('ERROR', os.environ['FIXTURE_SECRET'])\n"
                     "print('TAIL-OUT')\nprint('e' * 45000 + 'TAIL-ERR', file=sys.stderr)")
        with patch.dict(os.environ, FIXTURE_SECRET="ARCHIVE_PRIVATE_SENTINEL"):
            obs = self.execute()
        self.assertEqual(obs["status"], "ok")
        self.assertLessEqual(byte_size(obs), 32768)
        data = obs["data"]
        self.assertTrue(data["truncated"])
        for stream, marker in (("stdout", "TAIL-OUT"), ("stderr", "TAIL-ERR")):
            self.assertTrue(data[stream + "_truncated"])
            self.assertIn(marker, data[stream])
        self.assertEqual((data["exit_code"], data["timed_out"]), (0, False))
        self.assertIn("ERROR [REDACTED]", data["error_lines"])
        archive = Path(data["archive"]["path"]).read_text(encoding="utf-8")
        self.assertIn("HEAD RECORD", archive)
        self.assertIn("中文" * 20000, archive)
        self.assertNotIn("ARCHIVE_PRIVATE_SENTINEL", str(obs) + archive)
        self.assertTrue(self.records("tool_finished")[0]["archived"])
        self.assertEqual(self.records("side_effect_receipt")[0]["exit_code"], 0)

    def test_run_command_records_receipt_but_never_short_circuits_rerun(self):
        self.fixture("self.fail('before')")
        before = self.execute()
        self.fixture("print('after')")
        after = self.execute()
        self.assertEqual((before["status"], after["status"]), ("ok", "ok"))
        self.assertEqual((before["data"]["exit_code"], after["data"]["exit_code"]), (1, 0))
        self.assertEqual(self.ledger.tool_calls_used, 2)
        rows = self.records("side_effect_receipt")
        self.assertEqual([r["dispatch_id"] for r in rows], [1, 2])
        self.assertEqual(rows[0]["semantic_key"], rows[1]["semantic_key"])
        self.assertEqual([r["exit_code"] for r in rows], [1, 0])
        self.assertTrue(all(r["timed_out"] is False and not r["replayed"] for r in rows))

    def test_tool_executing_persisted_before_handler_and_finished_after_with_safe_fields(self):
        self.fixture("print('OUTPUT_SENTINEL')")
        start = subprocess.Popen
        def checked(*args, **kwargs):
            self.assertEqual(len(self.records("tool_executing")), 1)
            self.assertFalse(self.records("tool_finished"))
            return start(*args, **kwargs)

        with patch("subprocess.Popen", side_effect=checked) as spawn:
            obs = self.execute()
        self.assertEqual(spawn.call_count, 1)
        self.assertEqual(obs["data"]["exit_code"], 0)
        event, = self.records("tool_finished")
        self.assertEqual(event["command_kind"], "python -m unittest")
        self.assertEqual(event["exit_code"], 0)
        self.assertIs(event["timed_out"], False)
        self.assertIs(type(event["duration_ms"]), int)
        self.assertNotIn("test_fixture", str(self.records()))
        self.assertNotIn("OUTPUT_SENTINEL", str(self.records()))

    def test_audit_write_failure_fail_closed_denies_write_and_command_audit_unavailable(self):
        self.fixture()
        for stage in ("budget_charge", "tool_executing"):
            def append(row):
                if row["event"] == stage:
                    raise AuditError()
                return row

            with self.subTest(stage=stage), patch.object(self.writer, "append", append), \
                    patch("subprocess.Popen") as spawn:
                gateway = CodingGateway("cmd", self.ledger, self.registry, str(self.root),
                                        "workspace-write", full_auto=True, audit=self.writer)
                obs = gateway.dispatch(ToolRequest("run_command", {
                    "command": "python", "args": ["-m", "unittest", "test_fixture"]}))
                self.assertEqual(obs["code"], "audit_unavailable")
                spawn.assert_not_called()
                self.assertEqual(self.ledger.tool_calls_used, 0)

    def test_audit_records_only_safe_fields_no_secrets_raw_args_content_or_exception(self):
        # pytest 没有固定子命令，首个参数也不可以作为 command_kind 泄漏。
        name = "pytest.exe" if os.name == "nt" else "pytest"
        (self.home / name).touch(mode=0o755)
        with patch.dict(os.environ, PATH=str(self.home)), \
                patch("subprocess.Popen", side_effect=OSError("EXCEPTION_PRIVATE")):
            self.issue("pytest", "ARG_PRIVATE.py")
        self.assertEqual(self.records("tool_finished")[0]["command_kind"], "pytest")
        self.assertNotIn("PRIVATE", str(self.records()))

    def test_path_stubs_receive_argv_and_cwd(self):
        sub = self.root / "sub"
        sub.mkdir()
        for name in ("npm", "go", "cargo"):
            if os.name == "nt":
                if name == "npm":
                    (self.home / "npm.cmd").write_text("@echo %1 %2\n@echo %CD%\n", encoding="ascii")
                else:
                    shutil.copyfile(sys.executable, self.home / (name + ".exe"))
                    (sub / "test").write_text("import os, sys\nprint('test', sys.argv[1])\n"
                                             "print(os.getcwd())\n", encoding="utf-8")
            else:
                shim = self.home / name
                shim.write_text('#!/bin/sh\necho "$1 $2"\npwd\n', encoding="utf-8")
                shim.chmod(0o755)
        path = os.pathsep.join((str(self.home), str(Path(sys.executable).parent), os.environ["PATH"]))
        with patch.dict(os.environ, PATH=path):
            for name, arg in (("npm", "--silent"), ("go", "-v"), ("cargo", "--lib")):
                with self.subTest(name=name):
                    obs = self.issue(name, "test", arg, cwd="sub")
                    self.assertEqual(obs["status"], "ok")
                    self.assertEqual(obs["data"]["exit_code"], 0, obs)
                    first, second = obs["data"]["stdout"].splitlines()
                    self.assertEqual(first, "test " + arg)
                    self.assertEqual(Path(second), sub.resolve())
