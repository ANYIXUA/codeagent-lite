"""Run separately with python -B -S -m unittest -v integration.test_install_cli."""

from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from integration import install_cli as cli


NAME = "codeagent_lite-0.1.0-py3-none-any.whl"


class Publication(unittest.TestCase):
    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))
        self.root = Path(work) / "checkout"
        self.root.mkdir()
        (self.root / ".gitignore").write_text("dist/\n", encoding="utf-8")
        self.dist = self.root / "dist"
        self.dist.mkdir()
        self.target = self.dist / NAME
        self.target.write_bytes(b"old")
        self.enterContext(patch.object(cli, "ROOT", self.root))
        self.enterContext(patch.object(cli, "DIST", self.dist))

    def test_repeat_replaces_only_the_canonical_wheel(self):
        other = self.dist / "notes.txt"
        other.write_bytes(b"keep")
        with patch.object(cli, "exercise", return_value=(NAME, b"new")), redirect_stdout(StringIO()):
            cli.check(True)
        self.assertEqual(self.target.read_bytes(), b"new")
        self.assertEqual(other.read_bytes(), b"keep")
        self.assertEqual(set(self.dist.iterdir()), {self.target, other})

    def test_failed_replace_preserves_previous_bytes_and_removes_staging_file(self):
        with (patch.object(cli, "exercise", return_value=(NAME, b"new")),
              patch("os.replace", side_effect=PermissionError("PRIVATE")),
              redirect_stdout(StringIO())):
            with self.assertRaises(PermissionError):
                cli.check(True)
        self.assertEqual(self.target.read_bytes(), b"old")
        self.assertEqual(list(self.dist.iterdir()), [self.target])

    def test_no_fallible_directory_scan_after_commit(self):
        listing = cli.dist_files

        def scan():
            if self.target.read_bytes() == b"new":
                raise PermissionError("PRIVATE")
            return listing()

        with (patch.object(cli, "exercise", return_value=(NAME, b"new")),
              patch.object(cli, "dist_files", scan), redirect_stdout(StringIO())):
            try:
                cli.check(True)
            except PermissionError:
                self.fail("reported failure after replacement")
        self.assertEqual(self.target.read_bytes(), b"new")
        self.assertEqual(list(self.dist.iterdir()), [self.target])

    def test_dist_rescan_failure_keeps_build_error(self):
        with (patch.object(cli, "exercise", side_effect=cli.Failure("AC-06 build: exit 1")),
              patch.object(cli, "dist_files", side_effect=[{self.target}, PermissionError("PRIVATE")])):
            log = self.failure_output()
        self.assertIn("FAIL AC-06 build: exit 1", log)
        self.assertIn("FAIL AC-06 output:", log)

    def test_staging_cleanup_failure_keeps_replace_error(self):
        with (patch.object(cli, "exercise", return_value=(NAME, b"new")),
              patch("os.replace", side_effect=cli.Failure("AC-06 output: replace failed")),
              patch.object(Path, "unlink", side_effect=PermissionError("PRIVATE")),
              patch.object(cli.sys, "argv", ["install_cli.py"]),
              patch.object(cli, "missing_requirement", return_value=None),
              redirect_stdout(StringIO()) as out):
            self.assertEqual(cli.main(), 1)
        self.assertIn("FAIL AC-06 output: replace failed", out.getvalue())
        self.assertIn("FAIL AC-06 cleanup:", out.getvalue())
        self.assertNotIn("PRIVATE", out.getvalue())
        self.assertEqual(self.target.read_bytes(), b"old")

    def failure_output(self):
        out, err = StringIO(), StringIO()
        with (patch.object(cli.sys, "argv", ["install_cli.py"]), redirect_stdout(out),
              redirect_stderr(err), patch.object(cli, "missing_requirement", return_value=None)):
            try:
                code = cli.main()
            except Exception:
                self.fail("unhandled exception would expose a traceback")
        self.assertEqual(code, 1)
        self.assertEqual(err.getvalue(), "")
        log = out.getvalue()
        self.assertNotIn("PRIVATE", log)
        self.assertNotIn("Traceback", log)
        self.assertTrue(log.endswith("RESULT FAIL\n"))
        self.assertEqual(list(self.dist.iterdir()), [self.target])
        self.assertEqual(self.target.read_bytes(), b"old")
        return log

    def test_primary_and_cleanup_failures_are_both_reported(self):
        tmp = self.root.parent / "temporary"
        tmp.mkdir()
        with (patch.object(cli.tempfile, "mkdtemp", return_value=str(tmp)),
              patch.object(cli, "build", side_effect=cli.Failure("AC-06 build: exit 1")),
              patch.object(cli.shutil, "rmtree", side_effect=PermissionError("PRIVATE"))):
            log = self.failure_output()
        self.assertIn("FAIL AC-06 build: exit 1", log)
        self.assertIn("FAIL AC-06 cleanup:", log)
        self.assertLess(log.index("build:"), log.index("cleanup:"))

    def test_failure_and_checkout_drift_are_both_reported(self):
        tmp = self.root.parent / "temporary"
        tmp.mkdir()

        def fail_build(*args):
            (self.root / "unexpected").touch()
            raise cli.Failure("AC-06 build: exit 1")

        with (patch.object(cli.tempfile, "mkdtemp", return_value=str(tmp)),
              patch.object(cli, "build", fail_build)):
            log = self.failure_output()
        self.assertFalse(tmp.exists())
        self.assertIn("FAIL AC-06 build: exit 1", log)
        self.assertIn("FAIL AC-06 cleanup:", log)

    def test_unexpected_exception_does_not_escape(self):
        with patch.object(cli, "exercise", side_effect=RuntimeError("PRIVATE")):
            self.assertIn("FAIL AC-06", self.failure_output())

    def test_unexpected_preflight_exception_does_not_escape(self):
        out, err = StringIO(), StringIO()
        with (patch.object(cli.sys, "argv", ["install_cli.py"]), redirect_stdout(out),
              redirect_stderr(err), patch.object(cli, "missing_requirement",
                                                 side_effect=RuntimeError("PRIVATE"))):
            try:
                self.assertEqual(cli.main(), 1)
            except RuntimeError:
                self.fail("preflight exposed the original exception")
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn("PRIVATE", out.getvalue())
        self.assertTrue(out.getvalue().endswith("RESULT FAIL\n"))


class WheelContents(unittest.TestCase):
    def test_forbidden_wheel_members_and_dependencies(self):
        for extra, header in (("tests/test_x.py", ""), ("", "Requires-Dist: requests"),
                              ("", "Requires-External: library"), ("", "")):
            with self.subTest(extra=extra, header=header):
                data = BytesIO()
                with ZipFile(data, "w") as wheel:
                    wheel.writestr("codeagent_lite/__init__.py", "")
                    wheel.writestr("codeagent_lite/__main__.py", "")
                    wheel.writestr("codeagent_lite-0.1.0.dist-info/METADATA",
                                   f"Name: codeagent-lite\nVersion: 0.1.0\n{header}\n")
                    if extra:
                        wheel.writestr(extra, "")
                if extra or header:
                    with self.assertRaises(ValueError):
                        cli.validate_wheel(data.getvalue())
                else:
                    cli.validate_wheel(data.getvalue())
