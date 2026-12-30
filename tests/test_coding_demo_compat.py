import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite import __main__ as legacy
from codeagent_lite.coding import cli

GOLDEN = Path(__file__).resolve().parent / "golden"


def run(argv, isatty=False, line=""):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main_entry(argv, io.StringIO(line), out, err, isatty)
    return code, out.getvalue(), err.getvalue()


def golden(name):
    return ((GOLDEN / f"{name}.stdout").read_bytes(),
            (GOLDEN / f"{name}.stderr").read_bytes())


class DemoTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        self._old_cwd = os.getcwd()
        os.chdir(self.outside)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CODEAGENT_LITE_MODEL_")}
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


class Golden(DemoTestCase):
    def test_demo_and_review_pipe_match_001_golden_byte_for_byte(self):
        for argv, expected_code, name in (
            (["demo"], 0, "demo"),
            (["demo", "demo"], 0, "demo"),
            (["demo", "review"], 3, "review_pipe"),
        ):
            with self.subTest(argv=argv):
                code, out, err = run(argv, isatty=False)
                out_bytes, err_bytes = golden(name)
                self.assertEqual(code, expected_code)
                self.assertEqual(out.encode("utf-8"), out_bytes)
                self.assertEqual(err.encode("utf-8"), err_bytes)
                self.assertNoSession()

    def test_demo_invalid_args_return_4_and_live_missing_env_returns_1(self):
        invalid = [
            ["demo", "--bogus"],
            ["demo", "--model-timeout", "0"],
            ["demo", "--model-timeout", "-1"],
            ["demo", "--search-limit", "0"],
            ["demo", "--search-timeout", "0"],
            ["demo", "--model", "mock"],
            ["demo", "--search", "web"],
            ["demo", "bogus"],
            ["demo", "--sandbox", "read-only"],
            ["demo", "--json"],
            ["demo", "--model"],
            ["demo", "--yes"],
        ]
        for argv in invalid:
            with self.subTest(argv=argv), patch.object(legacy, "run") as mocked:
                code, out, err = run(argv, isatty=False)
                self.assertEqual(code, 4)
                self.assertIn("usage", err)
                self.assertNotIn("Traceback", err)
                mocked.assert_not_called()
                self.assertNoSession()
        code, out, err = run(["demo", "--model", "live"], isatty=False)
        out_bytes, err_bytes = golden("demo_live_missing")
        self.assertEqual(code, 1)
        self.assertEqual(out.encode("utf-8"), out_bytes)
        self.assertEqual(err.encode("utf-8"), err_bytes)
        self.assertNoSession()

    def test_demo_help_returns_0_without_entering_001_run(self):
        for argv in (["demo", "-h"], ["demo", "--help"], ["demo", "review", "--help"]):
            with self.subTest(argv=argv), patch.object(legacy, "run") as mocked:
                code, out, err = run(argv, isatty=False)
                self.assertEqual(code, 0)
                self.assertIn("usage", out.lower())
                self.assertIn("demo", out.lower())
                self.assertEqual(err, "")
                mocked.assert_not_called()
                self.assertNoSession()

    def test_demo_has_no_git_session_subprocess_or_network_side_effects(self):
        with patch("subprocess.run", side_effect=AssertionError("subprocess")), \
                patch("subprocess.Popen", side_effect=AssertionError("subprocess")), \
                patch("socket.socket", side_effect=AssertionError("network")), \
                patch("socket.create_connection", side_effect=AssertionError("network")):
            code, out, err = run(["demo"], isatty=False)
            out_bytes, err_bytes = golden("demo")
            self.assertEqual(code, 0)
            self.assertEqual(out.encode("utf-8"), out_bytes)
            self.assertEqual(err.encode("utf-8"), err_bytes)
            code, out, err = run(["demo", "review"], isatty=False)
            out_bytes, err_bytes = golden("review_pipe")
            self.assertEqual(code, 3)
            self.assertEqual(out.encode("utf-8"), out_bytes)
            self.assertEqual(err.encode("utf-8"), err_bytes)
            self.assertNoSession()

    def test_demo_preserves_legacy_options_and_validates_search_limits(self):
        code, out, err = run(["demo", "--search-limit", "1"], isatty=False)
        out_bytes, err_bytes = golden("demo")
        self.assertEqual(code, 0)
        self.assertEqual(out.encode("utf-8"), out_bytes)
        self.assertEqual(err.encode("utf-8"), err_bytes)
        code, out, err = run(["demo", "--search", "bocha", "--search-limit", "1"],
                             isatty=False)
        self.assertEqual(code, 1)
        self.assertIn("invalid_config", err)
        for argv in (["demo", "--search-limit", "0"],
                     ["demo", "--search-limit", "-1"],
                     ["demo", "--search-timeout", "0"]):
            with self.subTest(argv=argv):
                code, out, err = run(argv, isatty=False)
                self.assertEqual(code, 4)
                self.assertIn("usage", err)
                self.assertNoSession()

    def test_demo_review_accepts_exact_yes_only_and_pipe_rejects(self):
        code, out, err = run(["demo", "review"], isatty=True, line="yes\n")
        self.assertEqual(code, 0)
        self.assertIn("mark_reviewed", out)
        self.assertIn("includes_three", out)
        self.assertEqual(err, "")
        for line in ("y\n", "a\n", "no\n", ""):
            with self.subTest(line=line):
                code, out, err = run(["demo", "review"], isatty=True, line=line)
                self.assertEqual(code, 3)
                self.assertNotIn("includes_three", out)
                self.assertEqual(err, "")
        code, out, err = run(["demo", "review"], isatty=False, line="yes\n")
        out_bytes, err_bytes = golden("review_pipe")
        self.assertEqual(code, 3)
        self.assertEqual(out.encode("utf-8"), out_bytes)
        self.assertEqual(err.encode("utf-8"), err_bytes)


if __name__ == "__main__":
    unittest.main()
