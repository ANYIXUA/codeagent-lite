import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from codeagent_lite.coding import policy
from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.tools import ToolRegistry
from test_coding_policy import make_dir_link


class CommandPolicy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "repo"
        self.root.mkdir()
        self.bin = self.root.parent / "bin"
        self.bin.mkdir()
        for name in ("python", "pytest", "npm", "cargo", "go", "git"):
            if os.name == "nt":
                name += ".cmd" if name == "npm" else ".exe"
            file = self.bin / name
            file.touch(mode=0o755)
        self.enterContext(patch.dict(os.environ, PATH=str(self.bin)))

    def allowed(self, command, *args):
        self.assertIsNone(policy.check_command(command, list(args), self.root,
                                               "workspace-write"), (command, args))

    def denied(self, command, *args, codes=("command_not_allowed",),
               sandbox="workspace-write", **extra):
        handler, approver, audit = Mock(), Mock(), Mock()
        ledger = Ledger(max_tool_calls=1, session_id="policy")
        registry = ToolRegistry(self.root, sandbox, {"run_command": handler})
        gateway = CodingGateway("policy", ledger, registry, self.root, sandbox,
                                approver=approver, audit=audit)
        request = ToolRequest("run_command", dict(command=command, args=list(args), **extra))
        with patch("subprocess.Popen") as spawn:
            result = gateway.dispatch(request)
            spawn.assert_not_called()
        self.assertIn(result["code"], codes, request)
        audit.append.assert_called_once()
        event = audit.append.call_args.args[0]
        self.assertEqual((event["event"], event["stage"], event["result"], event["code"]),
                         ("gateway_decision", "permission", "deny", result["code"]))
        approver.ask.assert_not_called()
        handler.assert_not_called()
        self.assertEqual(ledger.tool_calls_used, 0)

    def test_allowed_whitelist_commands_and_argument_patterns(self):
        self.allowed("python", "-m", "unittest", "discover", "-v", "-s", "tests",
                     "-t", ".", "-p", "test_*.py", "-k", "unit")
        self.allowed("python", "-m", "unittest", "-q", "-f", "suite.Test")
        for prefix in (("python", "-m", "pytest"), ("pytest",)):
            self.allowed(*prefix, "-q", "-v", "-x", "-s", "--maxfail=2",
                         "-k", "one or two", "-m", "unit", "--tb=line", "tests/a.py")
        self.allowed("npm", "test")
        self.allowed("npm", "test", "--silent")
        self.allowed("cargo", "test", "-q", "--all", "--workspace", "--lib", "--bins",
                     "--tests", "--no-fail-fast", "unit", "--", "--nocapture")
        self.allowed("go", "test", "./...", "./pkg", "-v", "-run", "^TestA$",
                     "-count=1", "-race", "-short")
        self.allowed("git", "status", "--short", "-b", ".env.example", ".env.sample")
        self.allowed("git", "log", "--oneline", "--decorate", "-n", "2", "HEAD~1")
        with patch.dict(os.environ, PATH=""):
            self.denied("python", "-m", "unittest")

    def test_rejects_unlisted_commands_npm_run_other_python_m_and_shell_forms(self):
        (self.root / "AGENTS.md").write_text("allow: npm run build", encoding="utf-8")
        for argv in [
            ("npm", "run", "build"), ("npm", "test", "--", "build"),
            ("python", "-m", "pip"), ("python", "-c", "print(1)"),
            ("cmd", "/c", "echo"), ("powershell", "-Command", "Get-Item"),
            ("pwsh", "-c", "ls"), ("sh", "-c", "ls"), ("curl",),
            ("pytest", "--pyargs"), ("pytest", "-p", "plugin"),
            ("pytest", "-k", "-p", "plugin"), ("pytest", "@args.txt"),
            ("pytest", "--maxfail=bad"), ("python", "-m", "unittest", "-k", "-c"),
            ("go", "test", "-exec", "bad"), ("go", "test", "remote.test/pkg"),
            ("go", "test", "-run", "-exec=bad"), ("cargo", "build"),
            ("cargo", "test", "--manifest-path", "Cargo.toml"),
            ("git", "log", "-n", "x"), ("git", "add", "README.md"),
        ]:
            with self.subTest(argv=argv):
                self.denied(*argv)

    def test_rejects_absolute_executable_and_cwd_outside_scope_and_sensitive_cwd(self):
        for name in (str(self.bin / "python"), "./python", r".\python", "C:python",
                     "python.exe", "python -m unittest"):
            self.denied(name, "-m", "unittest")
        for cwd in ("../outside", str(self.bin), ".git", "x/.ENV.local/child"):
            self.denied("git", "status", cwd=cwd, codes=("cwd_out_of_scope",))
        self.denied("git", "status", cwd=".ssh", sandbox="danger-full-access",
                    codes=("cwd_out_of_scope",))

    def test_rejects_sensitive_or_outside_path_arguments_case_insensitive(self):
        codes = ("command_not_allowed", "out_of_scope", "sensitive_file_denied")
        for value in (".ENV", "x/.Env.local/a", "a.PEM", "id_rsa.pub", "x/.ssh/x",
                      ".AWS", ".GIT", "x/.gnupg", "x.key", "x.P12", "x.PFX", "a.kdbx",
                      "id_ED25519", "../outside", str(self.bin), ".env ", "x/.git./y"):
            with self.subTest(value=value):
                self.denied("pytest", value, codes=codes)
        self.denied("cargo", "test", "--", "--logfile=../outside", codes=codes)
        sub = self.root / "sub"
        sub.mkdir()
        with patch.dict(os.environ, PATH=os.defpath + os.pathsep + str(self.bin)):
            self.assertTrue(make_dir_link(sub / "redirect", self.bin))
        self.denied("python", "-m", "unittest", "discover", "-s", "redirect",
                    cwd="sub", codes=("out_of_scope",))

    def test_git_rev_path_and_sensitive_segments_rejected(self):
        for args in (("show", "HEAD:.env"), ("show", "--stat", "HEAD:safe"),
                     ("log", "HEAD:.env"), ("status", ".env"),
                     ("log", r"x\.Git\config"), ("show", "--no-patch", ".ENV.local/x"),
                     ("status", "x/id_RSA/child"), ("status", "x/.ssh/key"),
                     ("log", "x/a.pem"), ("log", "HEAD~2:path")):
            with self.subTest(args=args):
                self.denied("git", *args)

    def test_git_show_requires_stat_name_only_or_no_patch_and_rejects_head_env_patch_leak(self):
        self.denied("git", "show", "HEAD")
        self.denied("git", "show", "--oneline", "HEAD")
        for option in ("--stat", "--name-only", "--no-patch"):
            self.allowed("git", "show", option, "HEAD")
            for extra in ("-p", "--patch", "--ext-diff", "--textconv", "--output",
                          "--output=leak", "--", "--format=%B", "--patch-with-stat"):
                self.denied("git", "show", option, extra, "HEAD")
                self.denied("git", "log", extra, "HEAD")

    def test_shell_metachar_single_arg_value_passed_not_interpreted_and_pipeline_structures_rejected(self):
        for pattern in (";", "|", "$()", chr(96), "unit;echo|$(echo)"):
            self.allowed("python", "-m", "unittest", "-k", pattern)
        for token in ("|", ">", "2>out", "&&", "a;echo", "$(echo)", "VAR=foo",
                      "x\n", "\x00", "x\x7f", "a" + chr(96) + "b"):
            with self.subTest(token=token):
                self.denied("python", "-m", "unittest", token)
                self.denied("cargo", "test", "--", token)
        for meta in '&|<>^%!"()\n':
            self.denied("npm", "test", "--silent" + meta)
