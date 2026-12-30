import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import cli


class ForbiddenEnv(dict):
    """mock 模式下任何环境变量读取都应视为失败。"""

    def __getitem__(self, key):
        raise AssertionError(f"unexpected env read: {key}")

    def get(self, key, default=None):
        raise AssertionError(f"unexpected env read: {key}")

    def __contains__(self, key):
        raise AssertionError(f"unexpected env read: {key}")


def run(argv, isatty=False, line=""):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main_entry(argv, io.StringIO(line), out, err, isatty)
    return code, out.getvalue(), err.getvalue()


class ConfigTestCase(unittest.TestCase):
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

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._tmp.cleanup()

    def assertNoSession(self):
        self.assertFalse((self.home / ".codeagent-lite").exists())


class LiveConfig(ConfigTestCase):
    def test_live_missing_each_var_returns_1_names_only_without_values(self):
        from codeagent_lite.coding import config

        sentinel = {
            "CODEAGENT_LITE_MODEL_API_KEY": "SENTINEL_API_KEY_VALUE",
            "CODEAGENT_LITE_MODEL_NAME": "SENTINEL_MODEL_NAME_VALUE",
            "CODEAGENT_LITE_MODEL_BASE_URL": "https://sentinel.invalid/v1",
        }
        base_env = {k: v for k, v in os.environ.items()
                    if not k.startswith("CODEAGENT_LITE_MODEL_")}
        base_env["HOME"] = str(self.home)
        base_env["USERPROFILE"] = str(self.home)
        for missing in sentinel:
            env = dict(base_env)
            for name, value in sentinel.items():
                if name != missing:
                    env[name] = value
            with self.subTest(missing=missing), patch.dict(os.environ, env, clear=True):
                code, out, err = run(["exec", "--model", "live", "task"])
                self.assertEqual(code, 1)
                self.assertEqual(out, "")
                self.assertIn("invalid_config", err)
                self.assertIn(missing, err)
                for value in sentinel.values():
                    self.assertNotIn(value, err)
                self.assertNotIn("Traceback", err)
                self.assertNoSession()
        self.assertEqual(config.CodingLimits().max_turns, 30)

    def test_url_validation_https_remote_or_http_loopback_only(self):
        from codeagent_lite.coding import config

        key = "SENTINEL_API_KEY_VALUE"
        name = "SENTINEL_MODEL_NAME_VALUE"
        allowed = [
            "https://api.example.com/v1",
            "https://example.com",
            "http://127.0.0.1:8000/v1",
            "http://localhost:11434/v1",
            "http://[::1]:8080/v1",
        ]
        rejected = [
            "http://api.example.com/v1",
            "ftp://example.com/v1",
            "not-a-url",
            "https://user:pass@example.com/v1",
            "https://example.com:bad/v1",
            "https://exa mple.com/v1",
            "https://example.com/?q=1",
            "",
        ]
        for base in allowed:
            with self.subTest(allowed=base):
                cfg = config.load_model_config({
                    "CODEAGENT_LITE_MODEL_API_KEY": key,
                    "CODEAGENT_LITE_MODEL_NAME": name,
                    "CODEAGENT_LITE_MODEL_BASE_URL": base,
                }, "live", 120)
                self.assertEqual(cfg.model, "live")
                self.assertEqual(cfg.timeout, 120)
        for base in rejected:
            with self.subTest(rejected=base):
                with self.assertRaises(config.ConfigError) as caught:
                    config.load_model_config({
                        "CODEAGENT_LITE_MODEL_API_KEY": key,
                        "CODEAGENT_LITE_MODEL_NAME": name,
                        "CODEAGENT_LITE_MODEL_BASE_URL": base,
                    }, "live", 120)
                self.assertEqual(caught.exception.code, "invalid_config")
                if base:
                    self.assertNotIn(base, str(caught.exception))
                self.assertNotIn(key, str(caught.exception))

    def test_cli_live_missing_env_creates_no_session_or_model_call(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CODEAGENT_LITE_MODEL_")}
        env["HOME"] = str(self.home)
        env["USERPROFILE"] = str(self.home)
        with patch.dict(os.environ, env, clear=True):
            code, out, err = run(["exec", "task"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("invalid_config", err)
        for name in ("CODEAGENT_LITE_MODEL_API_KEY", "CODEAGENT_LITE_MODEL_NAME",
                     "CODEAGENT_LITE_MODEL_BASE_URL"):
            self.assertIn(name, err)
        self.assertNotIn("Traceback", err)
        self.assertNoSession()


class LimitsAndMock(ConfigTestCase):
    def test_mock_does_not_read_environment(self):
        from codeagent_lite.coding import config

        cfg = config.load_model_config(ForbiddenEnv(), "mock", 120)
        self.assertEqual(cfg.model, "mock")
        self.assertEqual(cfg.timeout, 120)

    def test_invalid_timeout_and_default_limits_are_fixed(self):
        from codeagent_lite.coding import config

        limits = config.CodingLimits()
        self.assertEqual(limits.max_turns, 30)
        self.assertEqual(limits.max_tool_calls, 60)
        self.assertEqual(limits.max_context_bytes, 256 * 1024)
        self.assertEqual(config.DEFAULT_MODEL_TIMEOUT, 120)
        for timeout in (0, -1, float("nan"), float("inf")):
            with self.subTest(timeout=timeout):
                with self.assertRaises(config.ConfigError):
                    config.load_model_config({}, "mock", timeout)
        for argv in (["--max-turns", "1", "task"],
                     ["--max-tool-calls", "1", "task"],
                     ["--max-context-bytes", "1", "task"],
                     ["exec", "--max-turns", "1", "task"]):
            with self.subTest(argv=argv):
                code, out, err = run(argv)
                self.assertEqual(code, 4)
                self.assertIn("invalid_option", err)
        env = {"CODEAGENT_LITE_MAX_TURNS": "1", "CODEAGENT_LITE_MAX_TOOL_CALLS": "1"}
        config.load_model_config(env, "mock", 120)
        self.assertEqual(config.CodingLimits(), config.CodingLimits())


if __name__ == "__main__":
    unittest.main()
