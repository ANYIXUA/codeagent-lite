import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import cli


def run(argv, isatty=False, line=""):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main_entry(argv, io.StringIO(line), out, err, isatty)
    return code, out.getvalue(), err.getvalue()


class Boom:
    def decide(self, task):
        raise RuntimeError("SENTINEL_EXCEPTION_TEXT")


class ExecTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True,
                       capture_output=True)
        self._old_cwd = os.getcwd()
        os.chdir(self.repo)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CODEAGENT_LITE_")
               and not k.startswith("CODEAGENT_")}
        env["HOME"] = str(self.home)
        env["USERPROFILE"] = str(self.home)
        self._env = patch.dict(os.environ, env, clear=True)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        os.chdir(self._old_cwd)
        self._tmp.cleanup()

    def assertNoSession(self):
        self.assertFalse((self.home / ".codeagent-lite").exists())


class JsonOutput(ExecTestCase):
    def test_exec_json_mock_single_object_has_required_fields_and_exit_code_matches(self):
        code, out, err = run(["exec", "--model", "mock", "--json", "task"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertTrue(out.endswith("\n"))
        self.assertEqual(out.count("\n"), 1)
        data = json.loads(out)
        for key in ("version", "session_id", "status", "reason", "exit_code",
                    "full_auto", "final_message", "diff", "ledger"):
            self.assertIn(key, data)
        self.assertEqual(data["version"], 1)
        self.assertIsInstance(data["session_id"], str)
        self.assertRegex(data["session_id"], r"^[A-Za-z0-9._-]+$")
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["reason"], "completed")
        self.assertEqual(data["exit_code"], 0)
        self.assertEqual(data["exit_code"], code)
        self.assertIs(data["full_auto"], False)
        self.assertIsInstance(data["final_message"], str)
        self.assertTrue(data["final_message"].strip())
        diff = data["diff"]
        self.assertEqual(diff["session"]["files"], [])
        self.assertIs(diff["session"]["truncated"], False)
        self.assertEqual(diff["session"]["omitted_sensitive"], 0)
        self.assertEqual(diff["baseline"]["status"], [])
        self.assertEqual(diff["baseline"]["summary"], {
            "files_changed": 0, "added": 0, "removed": 0,
            "truncated": False, "omitted_sensitive": 0,
            "digest": hashlib.sha256(b"").hexdigest(),
        })
        self.assertEqual(diff["baseline"]["hashes"], {})
        self.assertNotIn("diff", diff["baseline"])
        self.assertIs(diff["baseline"]["truncated"], False)
        self.assertIs(diff["truncated"], False)
        self.assertIsInstance(data["ledger"], list)
        self.assertNoSession()

        from codeagent_lite.coding import runtime
        from codeagent_lite.coding.providers import MockModel
        with patch.object(cli, "build_model",
                          return_value=MockModel("SENTINEL_FINAL_MESSAGE")):
            code, out, err = run(["exec", "--model", "mock", "--json", "task"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["final_message"], "SENTINEL_FINAL_MESSAGE")

        fake = runtime.TaskResult(
            status="completed", reason="completed", exit_code=0,
            final_message="m", full_auto=False, session_id="sid",
            diff=runtime.empty_diff(),
            ledger=[{"seq": 1, "turn": 1, "tool": "read_file",
                     "arguments": "SENTINEL_ARG", "api_key": "SENTINEL_KEY"}],
        )
        with patch.object(runtime, "run_exec", return_value=fake):
            code, out, err = run(["exec", "--model", "mock", "--json", "task"])
        self.assertEqual(code, 0)
        self.assertNotIn("SENTINEL_ARG", out)
        self.assertNotIn("SENTINEL_KEY", out)
        self.assertNotIn("arguments", out)
        self.assertEqual(json.loads(out)["ledger"],
                         [{"seq": 1, "turn": 1, "tool": "read_file"}])

    def test_exec_json_top_level_field_set_has_repo_root_and_no_root(self):
        code, out, err = run(["exec", "--model", "mock", "--json", "task"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        data = json.loads(out)
        # REQ-12 清单 + repo_root + verifier/warnings；顶层不得再出现 root。
        self.assertEqual(set(data), {
            "version", "session_id", "repo_root", "status", "reason",
            "exit_code", "full_auto", "final_message", "diff", "ledger",
            "warnings", "verifier",
        })
        self.assertNotIn("root", data)

    def test_exec_json_has_no_ansi_or_extra_output(self):
        code, out, err = run(["exec", "--model", "mock", "--json", "task"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertNotIn("\x1b", out)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertIsInstance(json.loads(out), dict)

        with patch.object(cli, "build_model", return_value=Boom()):
            code, out, err = run(["exec", "--model", "mock", "--json", "task"])
        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        self.assertNotIn("\x1b", out)
        self.assertNotIn("SENTINEL_EXCEPTION_TEXT", out + err)
        self.assertNotIn("Traceback", out + err)
        self.assertEqual(len(out.splitlines()), 1)
        data = json.loads(out)
        self.assertEqual(data["status"], "failed")
        self.assertEqual(data["reason"], "internal_error")
        self.assertEqual(data["exit_code"], 1)
        self.assertEqual(data["final_message"], "")

        from codeagent_lite.coding import runtime
        blocked = runtime.TaskResult(
            status="blocked", reason="approval_unavailable", exit_code=3,
            final_message="", full_auto=False, session_id="sid",
            diff=runtime.empty_diff(), ledger=[],
        )
        with patch.object(runtime, "run_exec", return_value=blocked):
            code, out, err = run(["exec", "--model", "mock", "--json", "task"])
        self.assertEqual(code, 3)
        self.assertEqual(err, "")
        self.assertNotIn("\x1b", out)
        self.assertEqual(len(out.splitlines()), 1)
        data = json.loads(out)
        self.assertEqual(data["status"], "blocked")
        self.assertEqual(data["reason"], "approval_unavailable")
        self.assertEqual(data["exit_code"], 3)


class HumanOutput(ExecTestCase):
    def test_exec_human_full_auto_marker_and_exit_code(self):
        code, out, err = run(["exec", "--model", "mock", "--full-auto", "task"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("full_auto=true", out)
        self.assertIn("mock", out.lower())
        self.assertNotIn("\x1b", out)

        code, out, err = run(["exec", "--model", "mock", "task"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertNotIn("full_auto=true", out)

        with patch.object(cli, "build_model", return_value=Boom()):
            code, out, err = run(["exec", "--model", "mock", "--full-auto", "task"])
        self.assertEqual(code, 1)
        self.assertNotIn("SENTINEL_EXCEPTION_TEXT", out + err)
        self.assertNotIn("Traceback", out + err)


class Offline(ExecTestCase):
    def test_exec_mock_requires_no_env_and_no_network(self):
        real_run = subprocess.run
        calls = []

        def allowed(argv):
            if argv[:3] == ["git", "rev-parse", "--show-toplevel"]:
                return True
            # T23/T24 的基线/最终 diff 只通过固定参数的只读 git 子命令捕获。
            if argv[:4] == ["git", "--no-pager", "-c", "core.quotepath=false"]:
                return len(argv) > 4 and argv[4] in (
                    "rev-parse", "diff", "ls-files")
            return False

        def guarded(*args, **kwargs):
            argv = list(args[0]) if args else []
            calls.append(argv)
            if not allowed(argv):
                raise AssertionError(f"unexpected subprocess: {argv}")
            return real_run(*args, **kwargs)

        with patch("subprocess.run", side_effect=guarded), \
                patch.object(socket, "socket", side_effect=AssertionError("network")), \
                patch.object(socket, "create_connection",
                             side_effect=AssertionError("network")):
            code, out, err = run(["exec", "--model", "mock", "--json", "task"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(len(out.splitlines()), 1)
        self.assertIsInstance(json.loads(out), dict)
        self.assertTrue(all(allowed(call) for call in calls))
        self.assertNoSession()


if __name__ == "__main__":
    unittest.main()
