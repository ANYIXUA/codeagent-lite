import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from codeagent_lite.coding import policy, workspace
from codeagent_lite.coding.workspace import WorkspaceError

TOOLS = ("list_files", "read_file", "search_text", "apply_patch", "run_command",
         "git_diff")
READONLY_TOOLS = ("list_files", "read_file", "search_text", "git_diff")
SANDBOXES = ("read-only", "workspace-write", "danger-full-access")


def make_dir_link(link, target):
    """跨平台创建目录链接：POSIX 用 symlink，Windows 无特权时退回目录联接。"""
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except OSError:
        if os.name == "nt":
            proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                                  capture_output=True)
            return proc.returncode == 0
        return False


class PolicyTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "repo"
        self.root.mkdir()
        (self.root / "src").mkdir()
        (self.root / "src" / "a.txt").write_text("hello\n", encoding="utf-8")
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("outside\n", encoding="utf-8")
        (self.outside / ".env").write_text("OUTSIDE=1\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def assertCode(self, func, codes, *args, **kwargs):
        with self.assertRaises(WorkspaceError) as ctx:
            func(*args, **kwargs)
        self.assertIn(ctx.exception.code, codes)


class PermissionMatrix(PolicyTestCase):
    def test_permission_matrix_six_tools_three_sandboxes(self):
        for sandbox in SANDBOXES:
            for tool in TOOLS:
                if tool in READONLY_TOOLS:
                    expected = "allow"
                elif sandbox == "read-only":
                    expected = "deny"
                else:
                    expected = "ask"
                with self.subTest(sandbox=sandbox, tool=tool):
                    self.assertEqual(policy.permission(tool, sandbox), expected)
                    # --full-auto 只把 ask 提升为 allow，不改变 deny/allow。
                    promoted = "allow" if expected == "ask" else expected
                    self.assertEqual(
                        policy.permission(tool, sandbox, full_auto=True), promoted)
        self.assertEqual(policy.permission("web_search", "workspace-write"), "deny")
        self.assertEqual(policy.permission("unknown", "danger-full-access"), "deny")


class PathValidation(PolicyTestCase):
    def test_path_rejects_nul_absolute_dotdot_symlink_escape_and_windows_forms(self):
        root = str(self.root)
        for sandbox in SANDBOXES:
            self.assertCode(workspace.validate_path, ("invalid_arguments", "out_of_scope"),
                            "a\x00b", root, sandbox)
            self.assertCode(workspace.validate_path, ("invalid_arguments", "out_of_scope"),
                            "", root, sandbox)
            self.assertCode(workspace.validate_path, ("invalid_arguments", "out_of_scope"),
                            "   ", root, sandbox)
            self.assertCode(workspace.validate_path, ("out_of_scope",),
                            "../outside/secret.txt", root, sandbox)
            self.assertCode(workspace.validate_path, ("out_of_scope",),
                            "src/../../outside/secret.txt", root, sandbox)
        # 受限档位下绝对路径（即使指向仓库外或仓库内）一律拒绝；危险档另行验证。
        for sandbox in ("read-only", "workspace-write"):
            self.assertCode(workspace.validate_path, ("out_of_scope",),
                            str(self.outside / "secret.txt"), root, sandbox)
            self.assertCode(workspace.validate_path, ("out_of_scope",),
                            str(self.root / "src" / "a.txt"), root, sandbox)
        # 合法相对路径通过并解析为真实路径。
        resolved = workspace.validate_path("src/a.txt", root, "workspace-write")
        self.assertEqual(os.path.realpath(resolved.abs_path),
                         os.path.realpath(str(self.root / "src" / "a.txt")))
        self.assertEqual(resolved.rel_path, "src/a.txt")

        # 符号链接/目录联接指向仓库外：受限档位真实路径越界必须拒绝。
        link = self.root / "escape"
        self.assertTrue(make_dir_link(link, self.outside))
        for sandbox in ("read-only", "workspace-write"):
            self.assertCode(workspace.validate_path, ("out_of_scope",),
                            "escape/secret.txt", root, sandbox)

    def test_windows_drive_unc_case_shortname_paths_rejected(self):
        root = str(self.root)
        forms = [
            "C:\\Windows\\win.ini",
            "C:relative.txt",
            "c:/Windows/win.ini",
            "\\\\server\\share\\file.txt",
            "//server/share/file.txt",
            "\\\\?\\C:\\Windows\\win.ini",
            "\\\\.\\PhysicalDrive0",
            "..\\..\\outside\\secret.txt",
            "src\\..\\..\\outside\\secret.txt",
            "sub:stream",
        ]
        for sandbox in ("read-only", "workspace-write"):
            for form in forms:
                with self.subTest(sandbox=sandbox, form=form):
                    self.assertCode(
                        workspace.validate_path, ("out_of_scope", "invalid_arguments"),
                        form, root, sandbox)
        # danger-full-access 仍拒绝盘符相对、设备路径等跨平台危险词法形式。
        for form in ("C:relative.txt", "\\\\?\\C:\\x", "\\\\.\\x"):
            self.assertCode(workspace.validate_path, ("out_of_scope", "invalid_arguments"),
                            form, root, "danger-full-access")

    def test_posix_symlink_escape_and_case_sensitive_paths(self):
        root = str(self.root)
        # 仓库内大小写不同的两个文件是不同路径；敏感匹配则大小写不敏感。
        (self.root / "Case.txt").write_text("upper\n", encoding="utf-8")
        (self.root / "case.txt").write_text("lower\n", encoding="utf-8")
        upper = workspace.validate_path("Case.txt", root, "workspace-write")
        lower = workspace.validate_path("case.txt", root, "workspace-write")
        if os.name == "posix":
            self.assertNotEqual(upper.abs_path, lower.abs_path)
        else:
            # Windows 真实路径大小写不敏感：两者解析到同一真实路径。
            self.assertEqual(os.path.normcase(upper.abs_path),
                             os.path.normcase(lower.abs_path))
        # 无论平台，敏感文件匹配都必须大小写不敏感。
        self.assertTrue(workspace.is_sensitive("dir/.ENV.local"))
        self.assertTrue(workspace.is_sensitive("dir/KEY.PEM"))
        self.assertCode(workspace.validate_path, ("sensitive_file_denied",),
                        ".ENV", root, "workspace-write")
        # 指向仓库外的链接逃逸在两种平台都被拒绝。
        link = self.root / "outlink"
        self.assertTrue(make_dir_link(link, self.outside))
        self.assertCode(workspace.validate_path, ("out_of_scope",),
                        "outlink/secret.txt", root, "read-only")


class SensitiveFiles(PolicyTestCase):
    def test_sensitive_files_case_insensitive_all_sandboxes_with_env_examples_allowed(self):
        sensitive = [
            ".env", ".ENV", ".env.local", ".env.production", "sub/.env",
            "key.pem", "KEY.PEM", "a.key", "cert.p12", "x.pfx", "db.kdbx",
            "id_rsa", "id_rsa.pub", "id_ed25519", "sub/id_ed25519",
            ".ssh/config", "sub/.ssh/config", ".aws/credentials",
            ".gnupg/secring", ".git/config", "sub/.git/HEAD",
        ]
        for sandbox in SANDBOXES:
            for path in sensitive:
                with self.subTest(sandbox=sandbox, path=path):
                    self.assertTrue(workspace.is_sensitive(path))
                    self.assertCode(workspace.validate_path,
                                    ("sensitive_file_denied",),
                                    path, str(self.root), sandbox)
        for allowed in (".env.example", ".env.sample", "sub/.env.example",
                        "sub/.env.sample"):
            with self.subTest(path=allowed):
                self.assertFalse(workspace.is_sensitive(allowed))
                workspace.validate_path(allowed, str(self.root), "workspace-write")

    def test_danger_full_access_lifts_read_path_boundary_but_not_sensitive(self):
        root = str(self.root)
        outside_file = self.outside / "secret.txt"
        self.assertCode(workspace.validate_path, ("out_of_scope",),
                        str(outside_file), root, "workspace-write")
        resolved = workspace.validate_path(str(outside_file), root, "danger-full-access")
        self.assertEqual(os.path.realpath(resolved.abs_path),
                         os.path.realpath(str(outside_file)))
        # 仓库外敏感文件与仓库内敏感文件在危险档仍拒绝。
        self.assertCode(workspace.validate_path, ("sensitive_file_denied",),
                        str(self.outside / ".env"), root, "danger-full-access")
        (self.root / ".env").write_text("A=1\n", encoding="utf-8")
        self.assertCode(workspace.validate_path, ("sensitive_file_denied",),
                        ".env", root, "danger-full-access")

    def test_apply_patch_target_must_stay_in_workspace_in_all_sandboxes(self):
        root = str(self.root)
        outside_target = str(self.outside / "new.txt")
        for sandbox in SANDBOXES:
            with self.subTest(sandbox=sandbox, target="absolute"):
                code = policy.check_arguments(
                    "apply_patch",
                    {"edits": [{"path": outside_target, "create_text": "x"}]},
                    root, sandbox)
                self.assertEqual(code, "out_of_scope")
            with self.subTest(sandbox=sandbox, target="dotdot"):
                code = policy.check_arguments(
                    "apply_patch",
                    {"edits": [{"path": "../outside/new.txt", "create_text": "x"}]},
                    root, sandbox)
                self.assertEqual(code, "out_of_scope")
            with self.subTest(sandbox=sandbox, target="sensitive"):
                code = policy.check_arguments(
                    "apply_patch",
                    {"edits": [{"path": ".env", "create_text": "A=1"}]},
                    root, sandbox)
                self.assertEqual(code, "sensitive_file_denied")
        # 工作区内合法目标在可写档位通过预检。
        for sandbox in ("workspace-write", "danger-full-access"):
            self.assertIsNone(policy.check_arguments(
                "apply_patch",
                {"edits": [{"path": "src/a.txt", "old_text": "hello",
                            "new_text": "hi"}]},
                root, sandbox))


class ArgumentPrechecks(PolicyTestCase):
    def test_read_tool_argument_prechecks_and_shape_fallback(self):
        root = str(self.root)
        self.assertEqual(policy.check_arguments("read_file", {"path": "../x"},
                                                root, "workspace-write"),
                         "out_of_scope")
        self.assertEqual(policy.check_arguments("read_file", {"path": ".env"},
                                                root, "workspace-write"),
                         "sensitive_file_denied")
        # 参数形态不足以做权限校验时不在权限阶段猜测，交给 Schema。
        self.assertIsNone(policy.check_arguments("read_file", {"path": 123},
                                                 root, "workspace-write"))
        self.assertIsNone(policy.check_arguments("read_file", {}, root, "workspace-write"))
        self.assertIsNone(policy.check_arguments("list_files", {}, root, "workspace-write"))
        # 非白名单命令在权限阶段拒绝；允许的白名单命令通过。
        self.assertEqual(
            policy.check_arguments("run_command",
                                   {"command": "curl", "args": ["http://x"]},
                                   root, "workspace-write"),
            "command_not_allowed")
        self.assertIsNone(
            policy.check_arguments("run_command",
                                   {"command": "python", "args": ["-m", "unittest"]},
                                   root, "workspace-write"))
        # cwd 越界拒绝。
        self.assertEqual(
            policy.check_arguments("run_command",
                                   {"command": "python", "args": ["-m", "unittest"],
                                    "cwd": str(self.outside)},
                                   root, "workspace-write"),
            "cwd_out_of_scope")
        # 命令参数中的敏感路径拒绝。
        self.assertEqual(
            policy.check_arguments("run_command",
                                   {"command": "python", "args": ["-m", "unittest", ".env"]},
                                   root, "workspace-write"),
            "sensitive_file_denied")


class BinaryDetection(PolicyTestCase):
    def test_binary_detection_nul_or_invalid_utf8(self):
        self.assertFalse(workspace.is_binary(b"hello\n"))
        self.assertFalse(workspace.is_binary("中文文本\n".encode("utf-8")))
        self.assertTrue(workspace.is_binary(b"abc\x00def"))
        self.assertTrue(workspace.is_binary(b"\xff\xfe\xfd"))
        # 8192 字节之后才出现 NUL 仍按文本处理（只检查前 8192 字节）。
        self.assertFalse(workspace.is_binary(b"a" * 9000 + b"\x00"))
        self.assertTrue(workspace.is_binary(b"a" * 8000 + b"\x00"))


if __name__ == "__main__":
    unittest.main()
