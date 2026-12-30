import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite import __main__ as legacy

GOLDEN = Path(__file__).resolve().parent / "golden"
ROOT = Path(__file__).resolve().parent.parent


def python(*args, cwd=None, data=b"", env=None):
    return subprocess.run([sys.executable, "-B", *args], cwd=cwd or ROOT, input=data,
                          capture_output=True, timeout=30, env=env)


class LazyImport(unittest.TestCase):
    def test_main_uses_function_level_lazy_imports_without_cycle_and_old_symbols_remain(self):
        script = """
import sys
import codeagent_lite.__main__ as m
assert "codeagent_lite.coding" not in sys.modules, "coding imported eagerly"
for name in ("run", "display", "Confirm", "Parser", "parser", "live_model", "bocha", "main"):
    assert hasattr(m, name), name
print("OK")
"""
        proc = python("-S", "-c", script)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertEqual(proc.stdout.strip(), b"OK")
        self.assertEqual(proc.stderr, b"")

    def test_demo_path_does_not_import_third_party_or_coding_runtime(self):
        script = """
import io, sys
from codeagent_lite.coding.cli import main_entry
out, err = io.StringIO(), io.StringIO()
code = main_entry(["demo"], io.StringIO(), out, err, False)
assert code == 0, code
assert err.getvalue() == "", err.getvalue()
forbidden = ["httpx", "rich", "prompt_toolkit",
             "codeagent_lite.coding.runtime", "codeagent_lite.coding.gateway",
             "codeagent_lite.coding.session", "codeagent_lite.coding.workspace"]
loaded = [name for name in forbidden if name in sys.modules]
assert not loaded, loaded
sys.stdout.reconfigure(encoding="utf-8", newline="\\n")
sys.stdout.write(out.getvalue())
"""
        proc = python("-c", script)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertEqual(proc.stdout, (GOLDEN / "demo.stdout").read_bytes())
        self.assertEqual(proc.stderr, b"")

        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CODEAGENT_LITE_MODEL_")}
        demo = python("-S", "-m", "codeagent_lite", "demo", env=env)
        self.assertEqual(demo.returncode, 0)
        self.assertEqual(demo.stdout, (GOLDEN / "demo.stdout").read_bytes())
        self.assertEqual(demo.stderr, (GOLDEN / "demo.stderr").read_bytes())


class Entrypoints(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True,
                       capture_output=True)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("CODEAGENT_LITE_MODEL_")}
        self.env["HOME"] = str(self.home)
        self.env["USERPROFILE"] = str(self.home)
        self.env["PYTHONPATH"] = str(ROOT)

    def tearDown(self):
        self._tmp.cleanup()

    def entry(self, name, argv, data=b""):
        if name == "module":
            return python("-m", "codeagent_lite", *argv, cwd=self.repo, data=data,
                          env=self.env)
        script = (
            "import sys\n"
            f"sys.argv = [{name!r}, *{argv!r}]\n"
            "from codeagent_lite.__main__ import main\n"
            "sys.exit(main())\n"
        )
        return python("-c", script, cwd=self.repo, data=data, env=self.env)

    def test_legacy_entrypoints_share_new_command_semantics(self):
        cases = (
            (["--help"], b""),
            (["demo"], b""),
            (["demo", "review"], b""),
            (["--bogus"], b""),
            (["exec", "--model", "mock", "task"], b""),
        )
        for argv, data in cases:
            with self.subTest(argv=argv):
                results = [self.entry(name, argv, data)
                           for name in ("codeagent", "codeagent-lite", "module")]
                baseline = (results[0].returncode, results[0].stdout, results[0].stderr)
                for other in results[1:]:
                    self.assertEqual(
                        (other.returncode, other.stdout, other.stderr), baseline)
                self.assertNotIn(b"Traceback", results[0].stderr)
        self.assertFalse((self.home / ".codeagent-lite").exists())

    def test_old_run_symbols_and_demo_golden_still_pass(self):
        for name in ("run", "display", "Confirm", "Parser", "parser",
                     "live_model", "bocha"):
            self.assertTrue(hasattr(legacy, name), name)
        out, err = io.StringIO(), io.StringIO()
        code = legacy.run(["demo"], io.StringIO(), out, err, False)
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().encode("utf-8"),
                         (GOLDEN / "demo.stdout").read_bytes())
        self.assertEqual(err.getvalue(), "")
        options = set(legacy.parser()._option_string_actions)
        self.assertEqual(options, {"--model", "--model-timeout", "--search",
                                   "--search-limit", "--search-timeout"})
        proc = python("-S", "-m", "codeagent_lite", "demo", env=self.env)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, (GOLDEN / "demo.stdout").read_bytes())
        self.assertEqual(proc.stderr, (GOLDEN / "demo.stderr").read_bytes())


if __name__ == "__main__":
    unittest.main()
