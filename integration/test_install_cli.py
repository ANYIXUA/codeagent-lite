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

    def test_noncanonical_name_never_reaches_dist(self):
        for name in ("codeagent_lite-0.1.0-1-py3-none-any.whl",
                     "codeagent_lite-0.1.0-py3-none-win_amd64.whl"):
            with self.subTest(name=name), patch.object(cli, "exercise", return_value=(name, b"new")):
                self.assertIn("FAIL AC-06", self.failure_output())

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

    def test_output_failure_after_replace_never_reports_failed_install(self):
        class FaultyLog(StringIO):
            def write(self, text):
                if text.startswith(fault):
                    raise OSError("PRIVATE")
                return super().write(text)

        for fault in ("PASS AC-06", "RESULT PASS"):
            for existing in (False, True):
                with self.subTest(fault=fault, existing=existing):
                    if existing:
                        self.target.write_bytes(b"old")
                    else:
                        self.target.unlink(missing_ok=True)
                    with (patch.object(cli, "exercise", return_value=(NAME, b"new")),
                          patch.object(cli, "missing_requirement", return_value=None),
                          patch.object(cli.sys, "argv", ["install_cli.py"]),
                          redirect_stdout(FaultyLog()) as out, redirect_stderr(StringIO()) as err):
                        try:
                            status = cli.main()
                        except OSError:
                            self.fail("log failure escaped after publishing the wheel")
                    self.assertEqual(status, 0)
                    self.assertEqual(self.target.read_bytes(), b"new")
                    self.assertEqual(list(self.dist.iterdir()), [self.target])
                    self.assertIn(fault, err.getvalue())
                    log = out.getvalue() + err.getvalue()
                    for line in ("PASS AC-06", "RESULT PASS"):
                        self.assertIn(line, log)
                    self.assertNotIn("FAIL", log)
                    self.assertNotIn("PRIVATE", log)

    def test_closed_stdout_pipe_keeps_success_at_interpreter_shutdown(self):
        import subprocess
        import sys

        script = """
import sys
from integration import install_cli as cli
def completed(no_isolation):
    sys.stdin.readline()  # Parent has closed the read end of the stdout pipe.
    return "PASS AC-06 committed"
cli.missing_requirement = lambda no_isolation: None
cli.check = completed
sys.exit(cli.main())
"""
        with subprocess.Popen([sys.executable, "-B", "-S", "-c", script],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            self.assertTrue(child.stdout.readline())
            child.stdout.close()
            child.stdin.close()
            self.assertEqual(child.wait(timeout=15), 0)
            self.assertEqual(child.stderr.read().splitlines(),
                             [b"PASS AC-06 committed", b"RESULT PASS"])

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
    def test_build_stages_readme_license_and_only_declared_sources(self):
        with (tempfile.TemporaryDirectory(dir=Path(__file__).parent) as work,
              patch.object(cli, "run_setup", side_effect=cli.Failure("stop before pip"))):
            tmp = Path(work)
            with self.assertRaisesRegex(cli.Failure, "stop before pip"):
                cli.build(tmp, {}, True)
            src = tmp / "src"
            inputs = [cli.ROOT / f for f in ("pyproject.toml", "README.md", "LICENSE")]
            inputs.extend((cli.ROOT / "codeagent_lite").glob("*.py"))
            expected = {p.relative_to(cli.ROOT): p.read_bytes() for p in inputs}
            staged = {p.relative_to(src): p.read_bytes() for p in src.rglob("*") if p.is_file()}
            self.assertEqual(staged.keys(), expected.keys())
            self.assertEqual(staged, expected)

    def test_tagged_build_rejected_before_opening_archive(self):
        def build_tagged(cmd, tmp, env, label):
            (tmp / "out" / "codeagent_lite-0.1.0-1-py3-none-any.whl").write_bytes(b"invalid")

        with (tempfile.TemporaryDirectory(dir=Path(__file__).parent) as work,
              patch.object(cli, "run_setup", side_effect=build_tagged),
              self.assertRaisesRegex(cli.Failure, "filename")):
            cli.build(Path(work), {}, True)

    def test_build_rejects_missing_or_wrong_readme_and_license(self):
        info = "codeagent_lite-0.1.0.dist-info/"
        readme = (cli.ROOT / "README.md").read_text(encoding="utf-8")
        license_bytes = (cli.ROOT / "LICENSE").read_bytes()
        license_field = "\n        ".join(license_bytes.decode().splitlines())

        def build_fixture(cmd, tmp, env, label):
            with ZipFile(tmp / "out" / NAME, "w") as wheel:
                wheel.writestr("codeagent_lite/__init__.py", "")
                wheel.writestr(info + "METADATA",
                               "Name: codeagent-lite\nVersion: 0.1.0\n"
                               "Description-Content-Type: text/markdown\n"
                               f"License: {field}\nLicense-File: LICENSE\n\n{body}")
                if content is not None:
                    wheel.writestr(info + location, content)

        for case, body, field, content, location in (
                ("empty readme", "", license_field, license_bytes, "licenses/LICENSE"),
                ("wrong readme", "unrelated", license_field, license_bytes, "licenses/LICENSE"),
                ("empty license", readme, "", license_bytes, "licenses/LICENSE"),
                ("wrong license", readme, "other", license_bytes, "licenses/LICENSE"),
                ("missing file", readme, license_field, None, "licenses/LICENSE"),
                ("wrong file", readme, license_field, b"other", "licenses/LICENSE"),
                ("valid", readme, license_field, license_bytes, "licenses/LICENSE"),
                ("legacy", readme, license_field, license_bytes, "LICENSE")):
            with (self.subTest(case=case),
                  tempfile.TemporaryDirectory(dir=Path(__file__).parent) as work,
                  patch.object(cli, "run_setup", side_effect=build_fixture)):
                if case in ("valid", "legacy"):
                    self.assertEqual(cli.build(Path(work), {}, True).name, NAME)
                else:
                    with self.assertRaises(cli.Failure):
                        cli.build(Path(work), {}, True)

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
