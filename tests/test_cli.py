import hashlib
import io
from pathlib import Path
import re
import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from codeagent_lite import __main__ as cli
from codeagent_lite.contracts import Call, Finish, Limits
from codeagent_lite.tools import Memory
from test_gateway import READ, MARK


def invoke(argv, line="", interactive=False):
    out, err = io.StringIO(), io.StringIO()
    status = cli.run(argv, io.StringIO(line), out, err, interactive)
    return status, out.getvalue() + err.getvalue()


def command(*args, data=b""):
    return subprocess.run([sys.executable, "-B", "-S", "-m", "codeagent_lite", *args],
                          input=data, capture_output=True, timeout=15)


class Commands(unittest.TestCase):
    def test_demo_and_pipe(self):
        first = command("demo")
        self.assertEqual(first.returncode, 0)
        self.assertIn(b"completed", first.stdout)
        self.assertIn(b"turns=2 executions=1", first.stdout)
        self.assertIn(b"includes_three=false", first.stdout)
        self.assertEqual(first.stderr, b"")
        second = command("demo")
        self.assertEqual((first.stdout, 0, b""), (second.stdout, second.returncode, second.stderr))
        for data in (b"yes\n", b""):
            result = command("review", data=data)
            self.assertEqual(result.returncode, 3)
            self.assertIn(b"confirmation_unavailable", result.stdout)
            self.assertNotIn(b"includes_three", result.stdout)
            self.assertEqual(result.stderr, b"")

    def test_options_and_bad_config(self):
        parser = cli.parser()
        self.assertIsNotNone(parser)
        self.assertEqual(set(parser._option_string_actions),
                         {"--model", "--model-timeout", "--search", "--search-limit",
                          "--search-timeout"})
        for option in ("--yes", "--approve", "--mod", "--PRIVATE"):
            code, text = invoke(["review", option])
            self.assertEqual((code, text.strip()), (1, "failed invalid_config"))

    def test_confirmation_and_recheck(self):
        for line, tty, code, writes in (("yes\n", True, 0, 1), ("PRIVATE", True, 3, 0),
                                        ("yes", False, 3, 0), ("", True, 3, 0)):
            with self.subTest(line=line, tty=tty):
                memory = Memory("return n < 3")
                memory.mark = Mock(wraps=memory.mark)
                with patch.object(cli, "Memory", return_value=memory), patch.dict(
                        os.environ, CODEAGENT_LITE_APPROVE="yes"):
                    actual, text = invoke(["review"], line, tty)
                self.assertEqual(actual, code)
                self.assertEqual(memory.mark.call_count, writes)
                self.assertNotIn("PRIVATE", text)
                self.assertEqual("includes_three" in text, code == 0)
                if tty:
                    for token in ("mark_reviewed", "demo/limit.py", "memory"):
                        self.assertIn(token, text)
        stream = io.StringIO()
        memory = Memory("return n < 3")
        memory.mark = Mock(wraps=memory.mark)

        class Changed(io.StringIO):
            def readline(self):
                memory.marked = True
                return "yes"

        with patch.object(cli, "Memory", return_value=memory):
            self.assertEqual(cli.run(["review"], Changed(), stream, stream, True), 3)
        self.assertIn("policy_denied", stream.getvalue())
        memory.mark.assert_not_called()

    def test_scripted_failures(self):
        for task, actions, reason, code in (
            ("demo", [Finish(False)], "unverified", 2),
            ("demo", [READ, Finish(True)], "unverified", 2),
            ("review", [READ, Finish(False)], "unverified", 2),
            ("demo", [[READ, MARK]], "invalid_decision", 1),
            ("demo", [RuntimeError("PRIVATE")], "model_error", 1),
            ("demo", [Call("PRIVATE", {"path": "PRIVATE"})], "unknown_tool", 3),
        ):
            with patch.object(cli.SimulatedModel, "decide", side_effect=actions):
                actual, text = invoke([task])
            self.assertEqual(actual, code)
            self.assertIn(reason, text)
            self.assertNotIn("includes_three", text)
            self.assertNotIn("PRIVATE", text)

    def test_subprocess_failures(self):
        for setup, reason, code in (
            ("cli.Limits=lambda: Limits(1)", b"max_turns", 2),
            ("cli.Limits=lambda: Limits(4,1)", b"context_budget_exceeded", 2),
            ("cli.Memory.mark=Mock(side_effect=RuntimeError('PRIVATE'))", b"tool_error", 1),
        ):
            script = (
                "import sys, io\nfrom unittest.mock import Mock\n"
                "from codeagent_lite import __main__ as cli\n"
                "from codeagent_lite.contracts import Limits\n" + setup +
                "\nsys.exit(cli.run(['review'], io.StringIO('yes'), sys.stdout, sys.stderr, True))"
            )
            proc = subprocess.run([sys.executable, "-B", "-S", "-c", script],
                                  capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, code)
            self.assertIn(reason, proc.stdout)
            self.assertNotIn(b"includes_three", proc.stdout)
            self.assertNotIn(b"PRIVATE", proc.stdout + proc.stderr)
            if code == 1:
                self.assertIn(b"succeeded", proc.stdout)
                self.assertIn(b"failed executed=true", proc.stdout)


DEMO = "python -B -S -m codeagent_lite demo"
SUITE = 'python -B -S -m unittest discover -s tests -p "test_*.py" -v'


def snapshot():
    files = (p for d in ("codeagent_lite", "tests", "integration", ".github", "docs")
             for p in Path(d).rglob("*") if "internal" not in p.parts)
    return {p: hashlib.sha256(p.read_bytes()).digest()
            for p in [*Path(".").glob("*"), *files] if p.is_file()}


def check_log(log):
    return bool(re.search(r"^Ran [1-9]\d* tests? in [0-9.]+s\n\nOK\Z", log.strip(), re.M))


def monitor(event, args):
    if (event.startswith(("socket.", "subprocess.", "os.spawn", "os.exec"))
            or event in ("os.system", "os.fork", "os.posix_spawn", "os.startfile",
                         "os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.truncate",
                         "os.link", "os.symlink", "os.chmod")
            or (event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT
                                                | os.O_TRUNC | os.O_APPEND))):
        raise PermissionError(event)


class Offline(unittest.TestCase):
    def test_documented_commands(self):
        for name in ("README.md", "README.zh-CN.md", ".github/workflows/ci.yml"):
            with self.subTest(name=name):
                self.assertTrue(Path(name).is_file())
                lines = [s.strip() for s in Path(name).read_text(encoding="utf8").splitlines()]
                self.assertIn(DEMO, lines)
                self.assertIn(SUITE, lines)

    def test_suite_gate(self):
        self.assertTrue(check_log("Ran 2 tests in 0.1s\n\nOK\n"))
        for log in ("", "Ran 0 tests in 0.1s\n\nOK", "Ran 1 test in 0.1s\n\nFAILED",
                    "Ran 3 tests in 0.1s\n\nOK (skipped=1)"):
            with self.subTest(log=log):
                self.assertFalse(check_log(log))

    def test_audit_controls(self):
        for event, args in (("socket.getaddrinfo", ()), ("socket.connect", ()),
                            ("subprocess.Popen", ()), ("os.system", ()),
                            ("open", ("x", "w", os.O_WRONLY)), ("os.mkdir", ())):
            with self.subTest(event=event), self.assertRaises(PermissionError):
                monitor(event, args)

    def test_clean_import_and_demo(self):
        before = snapshot()
        script = """
import sys, os, runpy
attempts = []
def hook(event, args):
    try:
        monitor(event, args)
    except PermissionError:
        attempts.append(event)
        raise
sys.addaudithook(hook)
sys.argv = ["codeagent_lite", "demo"]
try:
    runpy.run_module("codeagent_lite", run_name="__main__")
finally:
    if attempts:
        raise AssertionError(attempts)
"""
        import inspect
        env = {k: v for k, v in os.environ.items()
               if k.upper() in ("SYSTEMROOT", "WINDIR", "PATH", "LANG")}
        for _ in range(2):
            proc = subprocess.run([sys.executable, "-B", "-S", "-c",
                                   inspect.getsource(monitor)+script], capture_output=True,
                                  env=env, timeout=15)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stderr, b"")
            self.assertIn(b"completed verified", proc.stdout)
            self.assertEqual(before, snapshot())


class Packaging(unittest.TestCase):
    def test_pyproject_declaration(self):
        import tomllib

        path = Path("pyproject.toml")
        self.assertTrue(path.is_file(), "pyproject.toml does not exist")
        with path.open("rb") as stream:
            config = tomllib.load(stream)
        project = config["project"]
        self.assertEqual(sorted(project.get("dependencies", [])),
                         ["httpx>=0.27", "prompt_toolkit>=3.0.43", "rich>=13.7"])
        self.assertEqual(project["requires-python"], ">=3.11")
        self.assertEqual(project["scripts"], {
            "codeagent": "codeagent_lite.__main__:main",
            "codeagent-lite": "codeagent_lite.__main__:main",
        })
        self.assertIn("codeagent_lite.coding",
                      config["tool"]["setuptools"]["packages"])

    def call_main(self, argv):
        with (io.TextIOWrapper(io.BytesIO(b"yes\n"), encoding="ascii") as stdin,
              io.TextIOWrapper(io.BytesIO(), encoding="ascii", newline="\r\n") as stdout,
              io.TextIOWrapper(io.BytesIO(), encoding="ascii", newline="\r\n") as stderr,
              patch.object(sys, "argv", ["codeagent-lite", *argv]),
              patch.object(sys, "stdin", stdin),
              patch.object(sys, "stdout", stdout),
              patch.object(sys, "stderr", stderr)):
            self.assertFalse(stdin.isatty())
            code = cli.main()
            self.assertIs(type(code), int)
            for stream in (stdout, stderr):
                self.assertEqual(stream.encoding, "utf-8")
                stream.flush()
                self.assertNotIn(b"\r", stream.buffer.getvalue())
            return code, stdout.buffer.getvalue(), stderr.buffer.getvalue()

    def test_main_matches_run(self):
        import inspect

        self.assertTrue(hasattr(cli, "main"), "cli has no main attribute")
        for argv, expected in ((["review"], 3), (["demo", "--yes"], 1), (["demo"], 0)):
            with (self.subTest(argv=argv),
                  io.TextIOWrapper(io.BytesIO(b"yes\n"), encoding="ascii") as stdin,
                  io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="\n") as stdout,
                  io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="\n") as stderr):
                actual = self.call_main(argv)
                code = cli.run(argv, stdin, stdout, stderr, False)
                stdout.flush()
                stderr.flush()
                self.assertEqual(actual, (code, stdout.buffer.getvalue(), stderr.buffer.getvalue()))
                self.assertEqual(code, expected)
                if expected == 1:
                    self.assertEqual(actual[1:], (b"", b"failed invalid_config\n"))
                else:
                    self.assertIn(b"confirmation_unavailable" if expected == 3 else b"completed verified",
                                  actual[1])
                    self.assertEqual(actual[2], b"")

        self.assertEqual(list(inspect.signature(cli.run).parameters),
                         ["argv", "stdin", "stdout", "stderr", "interactive"])
        script = """
import io, sys
sys.argv = ["codeagent-lite", "demo", "--yes"]
sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
import codeagent_lite.__main__
print(repr(sys.stdout.getvalue()), repr(sys.stderr.getvalue()), "IMPORTED", file=sys.__stdout__)
"""
        proc = subprocess.run([sys.executable, "-B", "-S", "-c", script],
                              capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.splitlines(), [b"'' '' IMPORTED"])
        self.assertEqual(proc.stderr, b"")

    def test_piped_yes_never_executes_mark(self):
        self.assertEqual(set(cli.parser()._option_string_actions),
                         {"--model", "--model-timeout", "--search", "--search-limit",
                          "--search-timeout"})
        memory = Memory(cli.SNIPPET)
        memory.mark = Mock(wraps=memory.mark)
        with patch.object(cli, "Memory", return_value=memory):
            code, out, err = self.call_main(["review"])
        self.assertEqual(code, 3)
        self.assertEqual(err, b"")
        self.assertIn(b"confirmation_unavailable", out)
        self.assertNotIn(b"includes_three", out)
        self.assertEqual(memory.mark.call_count, 0)
        executing = rb"^\d+ turn=\d+ call=\d+ mark_reviewed \S+ executing "
        self.assertEqual(len(re.findall(executing, out, re.M)), 0)
