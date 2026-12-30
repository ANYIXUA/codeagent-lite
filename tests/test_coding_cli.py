import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import cli


def run(argv, isatty=False, line=""):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main_entry(argv, io.StringIO(line), out, err, isatty)
    return code, out.getvalue(), err.getvalue()


def git_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True, capture_output=True)
    return path


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.repo = git_repo(self.tmp / "repo")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CODEAGENT_LITE_MODEL_")}
        env["HOME"] = str(self.home)
        env["USERPROFILE"] = str(self.home)
        self._env = patch.dict(os.environ, env, clear=True)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def assertNoSession(self):
        self.assertFalse((self.home / ".codeagent-lite").exists())


class Help(CliTestCase):
    def test_help_top_and_subcommands_exit_zero_without_side_effects(self):
        cases = [
            ["-h"], ["--help"],
            ["exec", "-h"], ["exec", "--help"],
            ["resume", "-h"], ["resume", "--help"],
            ["demo", "-h"], ["demo", "--help"],
            ["demo", "review", "--help"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, out, err = run(argv)
                self.assertEqual(code, 0)
                lower = out.lower()
                self.assertIn("usage", lower)
                if argv in (["-h"], ["--help"]):
                    for word in ("exec", "resume", "demo"):
                        self.assertIn(word, lower)
                else:
                    self.assertIn(argv[0], lower)
                self.assertNotIn("Traceback", err)
                self.assertNotIn("Traceback", out)
                self.assertNoSession()

    def test_help_never_reads_repo_config_or_creates_session(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        old = os.getcwd()
        os.chdir(outside)
        try:
            for argv in (["--help"], ["exec", "--help"], ["resume", "--help"],
                         ["demo", "--help"], ["demo", "review", "--help"]):
                with self.subTest(argv=argv):
                    code, out, err = run(argv)
                    self.assertEqual(code, 0)
                    text = out + err
                    self.assertNotIn("not_git_repo", text)
                    self.assertNotIn("invalid_config", text)
                    self.assertNotIn("Traceback", text)
                    self.assertNoSession()
        finally:
            os.chdir(old)


class Usage(CliTestCase):
    def test_invalid_usage_and_values_return_4_without_traceback(self):
        cases = [
            (["--yes", "task"], "invalid_option"),
            (["--auto-approve", "task"], "invalid_option"),
            (["--bogus"], "invalid_option"),
            (["exec", "--no-confirm", "task"], "invalid_option"),
            (["exec", "--sandbox"], "invalid_option_value"),
            (["exec", "--model-timeout"], "invalid_option_value"),
            (["demo", "--search-limit"], "invalid_option_value"),
            (["exec", "--sandbox", "bogus", "task"], "invalid_option_value"),
            (["exec", "--model", "gpt", "task"], "invalid_option_value"),
            (["demo", "--model", "mock"], "invalid_option_value"),
            (["demo", "--search", "web"], "invalid_option_value"),
            (["exec", "--model-timeout", "0", "task"], "invalid_option_value"),
            (["exec", "--model-timeout", "-1", "task"], "invalid_option_value"),
            (["demo", "--model-timeout", "0"], "invalid_option_value"),
            (["demo", "--search-timeout", "0"], "invalid_option_value"),
            (["demo", "--search-limit", "0"], "invalid_option_value"),
            (["demo", "--search-limit", "-3"], "invalid_option_value"),
            (["--full-auto", "task"], "invalid_option"),
            (["resume", "abc", "new task"], "invalid_usage"),
            (["resume", "id1", "id2"], "invalid_usage"),
            (["--json", "task"], "invalid_option"),
            (["resume", "--json"], "invalid_option"),
            (["demo", "--json"], "invalid_option"),
            (["demo", "bogus"], "invalid_usage"),
            (["task1", "task2"], "invalid_usage"),
            (["exec"], "task_required"),
        ]
        old = os.getcwd()
        os.chdir(self.repo)
        try:
            for argv, reason in cases:
                with self.subTest(argv=argv):
                    code, out, err = run(argv)
                    self.assertEqual(code, 4)
                    self.assertIn(reason, err)
                    self.assertEqual(out, "")
                    self.assertNotIn("Traceback", err)
                    self.assertNoSession()
        finally:
            os.chdir(old)

    def test_non_tty_interactive_and_resume_return_tty_required(self):
        old = os.getcwd()
        os.chdir(self.repo)
        try:
            for argv in ([], ["resume"], ["resume", "abc"]):
                with self.subTest(argv=argv):
                    code, out, err = run(argv, isatty=False)
                    self.assertEqual(code, 4)
                    self.assertIn("tty_required", err)
                    self.assertNotIn("Traceback", err)
                    self.assertNoSession()
        finally:
            os.chdir(old)


if __name__ == "__main__":
    unittest.main()
