import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import workspace
from codeagent_lite.coding.gateway import CodingGateway, ToolRequest
from codeagent_lite.coding.ledger import Ledger
from codeagent_lite.coding.tools import ToolRegistry


class RecordingAudit:
    def __init__(self):
        self.events = []

    def append(self, event):
        record = dict(event)
        self.events.append(record)
        return record


class StubApprover:
    def __init__(self, choice="once"):
        self.choice = choice
        self.calls = []

    def ask(self, pending):
        self.calls.append(pending)
        return self.choice


class PatchTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self._old_cwd = os.getcwd()
        os.chdir(self.repo)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgsign", "false")

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._tmp.cleanup()

    def git(self, *args):
        proc = subprocess.run(["git", *args], cwd=self.repo,
                              stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, check=False)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr.decode("utf-8", "replace"))
        return proc.stdout

    def write(self, rel, content):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8", newline="")
        return path

    def read_bytes(self, rel):
        return (self.repo / rel).read_bytes()

    def commit_all(self, message="base"):
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def build(self, sandbox="workspace-write", approver=None):
        self.handler_calls = []
        base = ToolRegistry(root=str(self.repo), sandbox=sandbox)
        real_patch = base.handler_for_gateway("apply_patch")

        def counting(arguments):
            self.handler_calls.append(arguments)
            return real_patch(arguments)

        registry = ToolRegistry(
            root=str(self.repo), sandbox=sandbox,
            handlers={"apply_patch": counting},
        )
        self.ledger = Ledger(max_tool_calls=200, session_id="sess-patch")
        self.approver = approver if approver is not None else StubApprover("once")
        self.audit = RecordingAudit()
        gateway = CodingGateway(
            session_id="sess-patch", ledger=self.ledger, registry=registry,
            root=str(self.repo), sandbox=sandbox, full_auto=False,
            approver=self.approver, audit=self.audit,
        )
        return gateway

    def dispatch_patch(self, gateway, edits):
        return gateway.dispatch(ToolRequest("apply_patch", {"edits": edits},
                                            "call_0"))

    def dir_link(self, name, target):
        """创建目录链接；无权限时回退为等价真实路径解析注入，绝不跳过。"""
        link = self.repo / name
        created = False
        if os.name == "nt":
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
            created = proc.returncode == 0
        else:
            try:
                os.symlink(target, link, target_is_directory=True)
                created = True
            except OSError:
                created = False
        if created:
            return
        real = workspace._real_for_path
        link_norm = os.path.normcase(os.path.abspath(str(link)))

        def fake(candidate):
            candidate_norm = os.path.normcase(os.path.abspath(str(candidate)))
            if candidate_norm == link_norm or candidate_norm.startswith(
                    link_norm + os.sep):
                rel = os.path.relpath(str(candidate), str(link))
                return os.path.realpath(os.path.join(str(target), rel))
            return real(candidate)

        patcher = patch.object(workspace, "_real_for_path", side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)


class PatchSuccess(PatchTestCase):
    # TEST-06-01
    def test_patch_updates_and_creates_files_with_correct_content_and_newlines_and_git_diff_visible(self):
        self.write("lf.txt", "alpha\nbeta\n")
        self.write("crlf.txt", b"one\r\ntwo\r\n")
        self.commit_all()
        gateway = self.build()

        obs = self.dispatch_patch(gateway, [
            {"path": "lf.txt", "old_text": "beta\n", "new_text": "BETA\n"},
            {"path": "crlf.txt", "old_text": "two\r\n", "new_text": "TWO\r\n"},
            {"path": "created.txt", "create_text": "new line\n"},
            {"path": "empty.txt", "create_text": ""},
        ])
        self.assertEqual(obs["status"], "ok", obs)
        self.assertEqual(obs["code"], "ok")
        data = obs["data"]
        self.assertEqual(data["edits_applied"], 4)
        self.assertEqual(data["files_changed"], [
            {"path": "lf.txt", "action": "update"},
            {"path": "crlf.txt", "action": "update"},
            {"path": "created.txt", "action": "create"},
            {"path": "empty.txt", "action": "create"},
        ])
        self.assertEqual(self.read_bytes("lf.txt"), b"alpha\nBETA\n")
        self.assertEqual(self.read_bytes("crlf.txt"), b"one\r\nTWO\r\n")
        self.assertEqual(self.read_bytes("created.txt"), b"new line\n")
        self.assertEqual(self.read_bytes("empty.txt"), b"")
        expected_hash = hashlib.sha256(b"alpha\nBETA\n").hexdigest()
        self.assertEqual(data["file_hashes"]["lf.txt"], expected_hash)

        diff_obs = gateway.dispatch(ToolRequest("git_diff", {}, "call_1"))
        self.assertEqual(diff_obs["status"], "ok")
        diff_text = diff_obs["data"]["diff"]
        self.assertIn("BETA", diff_text)
        self.assertIn("TWO", diff_text)
        self.assertIn("new line", diff_text)
        self.assertIn("created.txt", diff_text)
        self.assertEqual(diff_obs["data"]["files_changed"],
                         ["created.txt", "crlf.txt", "empty.txt", "lf.txt"])
        # 审批与扣费各一次（只针对补丁调用，git_diff 在之后单独执行）。
        self.assertEqual(len(self.approver.calls), 1)
        patch_events = [e for e in self.ledger.view()
                        if e["tool"] == "apply_patch"]
        self.assertEqual(sum(e["charge"] for e in patch_events), 1)
        self.assertEqual(len(self.handler_calls), 1)

    # TEST-06-09
    def test_patch_bounds_100_edits_and_empty_create_text_allowed(self):
        gateway = self.build()
        edits = [{"path": f"p{i}.txt", "create_text": ""} for i in range(99)]
        big = "a" * (256 * 1024)
        edits.append({"path": "big.txt", "create_text": big})
        self.assertEqual(len(edits), 100)
        obs = self.dispatch_patch(gateway, edits)
        self.assertEqual(obs["status"], "ok", obs)
        self.assertEqual(obs["data"]["edits_applied"], 100)
        self.assertEqual(len(obs["data"]["files_changed"]), 100)
        self.assertEqual(len(self.read_bytes("big.txt")), 256 * 1024)
        for i in (0, 50, 98):
            self.assertTrue((self.repo / f"p{i}.txt").exists())
            self.assertEqual(self.read_bytes(f"p{i}.txt"), b"")

        # 超过边界才拒绝：101 项与 256 KiB+1 均在 Schema 阶段拒绝，处理器 0 次。
        gateway = self.build()
        over_edits = [{"path": f"x{i}.txt", "create_text": ""}
                      for i in range(101)]
        obs = self.dispatch_patch(gateway, over_edits)
        self.assertEqual(obs["status"], "error")
        self.assertEqual(obs["code"], "invalid_arguments")
        self.assertEqual(self.handler_calls, [])
        self.assertEqual(self.ledger.tool_calls_used, 0)
        self.assertFalse((self.repo / "x0.txt").exists())

        gateway = self.build()
        over_text = [{"path": "over.txt",
                      "create_text": "a" * (256 * 1024 + 1)}]
        obs = self.dispatch_patch(gateway, over_text)
        self.assertEqual(obs["status"], "error")
        self.assertEqual(obs["code"], "invalid_arguments")
        self.assertEqual(self.handler_calls, [])
        self.assertFalse((self.repo / "over.txt").exists())


class PatchConflicts(PatchTestCase):
    # TEST-06-02
    def test_patch_old_text_zero_or_multiple_matches_conflict(self):
        self.write("a.txt", "dup dup\n")
        self.commit_all()
        before_bytes = self.read_bytes("a.txt")
        before_status = self.git("status", "--porcelain")
        before_diff = self.git("diff", "HEAD")
        gateway = self.build()

        zero = self.dispatch_patch(gateway, [
            {"path": "a.txt", "old_text": "missing", "new_text": "x"},
        ])
        self.assertEqual(zero["status"], "error")
        self.assertEqual(zero["code"], "patch_conflict")

        multiple = self.dispatch_patch(gateway, [
            {"path": "a.txt", "old_text": "dup", "new_text": "x"},
        ])
        self.assertEqual(multiple["status"], "error")
        self.assertEqual(multiple["code"], "patch_conflict")

        self.assertEqual(self.read_bytes("a.txt"), before_bytes)
        self.assertEqual(self.git("status", "--porcelain"), before_status)
        self.assertEqual(self.git("diff", "HEAD"), before_diff)
        self.assertEqual(len(self.handler_calls), 2)
        # 每次只按 executing 扣一次费；失败不额外扣费、不建回执。
        self.assertEqual(self.ledger.tool_calls_used, 2)
        self.assertEqual([e["charge"] for e in self.ledger.view()],
                         [1, 1])
        self.assertEqual(self.ledger.receipts(), [])

    # TEST-06-03
    def test_patch_create_existing_or_missing_parent_conflict_or_invalid(self):
        self.write("exists.txt", "x\n")
        self.commit_all()
        gateway = self.build()

        existing = self.dispatch_patch(gateway, [
            {"path": "exists.txt", "create_text": "overwrite\n"},
        ])
        self.assertEqual(existing["status"], "error")
        self.assertEqual(existing["code"], "patch_conflict")
        self.assertEqual(self.read_bytes("exists.txt"), b"x\n")

        missing_parent = self.dispatch_patch(gateway, [
            {"path": "missing_dir/new.txt", "create_text": "new\n"},
        ])
        self.assertEqual(missing_parent["status"], "error")
        self.assertEqual(missing_parent["code"], "invalid_patch")
        self.assertFalse((self.repo / "missing_dir").exists())
        rendered = json.dumps(missing_parent, ensure_ascii=False)
        self.assertNotIn("Traceback", rendered)
        self.assertNotIn("SENTINEL", rendered)
        self.assertEqual(len(self.handler_calls), 2)

    # TEST-06-04
    def test_patch_multi_edit_uses_previous_virtual_result_and_one_failure_zero_writes(self):
        self.write("chain.txt", "one\n")
        self.commit_all()
        gateway = self.build()

        chained = self.dispatch_patch(gateway, [
            {"path": "chain.txt", "old_text": "one\n", "new_text": "two\n"},
            {"path": "chain.txt", "old_text": "two\n", "new_text": "three\n"},
        ])
        self.assertEqual(chained["status"], "ok", chained)
        self.assertEqual(chained["data"]["edits_applied"], 2)
        self.assertEqual(chained["data"]["files_changed"],
                         [{"path": "chain.txt", "action": "update"}])
        self.assertEqual(self.read_bytes("chain.txt"), b"three\n")

        self.write("keep.txt", "orig\n")
        self.commit_all("keep")
        gateway = self.build()
        failed = self.dispatch_patch(gateway, [
            {"path": "made.txt", "create_text": "MADE\n"},
            {"path": "keep.txt", "old_text": "nope", "new_text": "x"},
        ])
        self.assertEqual(failed["status"], "error")
        self.assertEqual(failed["code"], "patch_conflict")
        self.assertFalse((self.repo / "made.txt").exists())
        self.assertEqual(self.read_bytes("keep.txt"), b"orig\n")
        # 失败批次中撤销前的虚拟写入不落盘；只执行了一次处理器。
        self.assertEqual(len(self.handler_calls), 1)


class PatchValidation(PatchTestCase):
    # TEST-06-05
    def test_patch_rejects_mixed_extra_fields_bounds_delete_rename_chmod_binary(self):
        self.write("src.txt", "data\n")
        self.write("bin.dat", b"abc\x00def\n")
        self.commit_all()
        before = self.read_bytes("src.txt")
        binary_before = self.read_bytes("bin.dat")

        bad_cases = [
            [{"path": "src.txt", "old_text": "data", "new_text": "changed",
              "create_text": "z"}],
            [{"path": "src.txt", "old_text": "data", "new_text": "changed",
              "mode": "755"}],
            [{"path": "src.txt", "delete": True}],
            [{"path": "src.txt", "old_text": "data", "new_text": "changed",
              "rename_to": "dst.txt"}],
            [{"path": "src.txt", "old_text": "data", "new_text": "changed",
              "chmod": "755"}],
            [],
            [{"path": f"f{i}.txt", "create_text": ""} for i in range(101)],
            [{"path": "over.txt", "create_text": "a" * (256 * 1024 + 1)}],
        ]
        for edits in bad_cases:
            with self.subTest(edits=str(edits)[:60]):
                gateway = self.build()
                obs = self.dispatch_patch(gateway, edits)
                self.assertEqual(obs["status"], "error")
                self.assertEqual(obs["code"], "invalid_arguments")
                self.assertEqual(self.handler_calls, [])
                self.assertEqual(self.ledger.tool_calls_used, 0)
                self.assertEqual(self.read_bytes("src.txt"), before)
                self.assertFalse((self.repo / "dst.txt").exists())

        gateway = self.build()
        binary = self.dispatch_patch(gateway, [
            {"path": "bin.dat", "old_text": "abc", "new_text": "xyz"},
        ])
        self.assertEqual(binary["status"], "error")
        self.assertEqual(binary["code"], "binary_file")
        self.assertEqual(self.read_bytes("bin.dat"), binary_before)
        self.assertEqual(len(self.handler_calls), 1)
        self.assertEqual(self.ledger.tool_calls_used, 1)

    # TEST-06-06
    def test_patch_rejects_absolute_dotdot_symlink_sensitive_and_git(self):
        self.write(".env", "SECRET=one\n")
        self.commit_all()
        secret_before = self.read_bytes(".env")
        config_before = (self.repo / ".git" / "config").read_bytes()
        outside = self.tmp / "outside"
        outside.mkdir()
        self.dir_link("escape_link", outside)
        absolute = str(self.repo / "abs.txt")
        cases = [
            ([{"path": absolute, "create_text": "x"}], "out_of_scope"),
            ([{"path": "../outside.txt", "create_text": "x"}],
             "out_of_scope"),
            ([{"path": "escape_link/escaped.txt", "create_text": "x"}],
             "out_of_scope"),
            ([{"path": ".env", "old_text": "SECRET=one\n",
               "new_text": "SECRET=two\n"}], "sensitive_file_denied"),
            ([{"path": ".ENV", "create_text": "x"}],
             "sensitive_file_denied"),
            ([{"path": ".git/config", "old_text": "[core]",
               "new_text": "[core]\n# x"}], "sensitive_file_denied"),
        ]
        for edits, expected in cases:
            with self.subTest(edits=edits):
                gateway = self.build()
                obs = self.dispatch_patch(gateway, edits)
                self.assertEqual(obs["status"], "error")
                self.assertEqual(obs["code"], expected)
                self.assertEqual(self.handler_calls, [])
                self.assertEqual(self.ledger.tool_calls_used, 0)
        self.assertEqual(self.read_bytes(".env"), secret_before)
        self.assertEqual((self.repo / ".git" / "config").read_bytes(),
                         config_before)
        self.assertFalse((outside / "escaped.txt").exists())
        self.assertFalse((self.repo / "abs.txt").exists())
        self.assertFalse((self.tmp / "outside.txt").exists())

    # TEST-06-07
    def test_patch_rejects_outside_workspace_even_in_danger_full_access_and_symlink_parent(self):
        outside = self.tmp / "outside_danger"
        outside.mkdir()
        self.dir_link("escape_parent", outside)
        absolute = str(outside / "absolute.txt")
        cases = [
            [{"path": absolute, "create_text": "x"}],
            [{"path": "../outside_danger/rel.txt", "create_text": "x"}],
            [{"path": "escape_parent/escaped.txt", "create_text": "x"}],
        ]
        for edits in cases:
            with self.subTest(edits=edits):
                gateway = self.build(sandbox="danger-full-access")
                obs = self.dispatch_patch(gateway, edits)
                self.assertEqual(obs["status"], "error")
                self.assertEqual(obs["code"], "out_of_scope")
                self.assertEqual(self.handler_calls, [])
                self.assertEqual(self.ledger.tool_calls_used, 0)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertFalse((self.tmp / "outside_danger" / "rel.txt").exists())

    # TEST-06-08
    def test_patch_sensitive_variants_and_symlink_target_rejected(self):
        self.write(".env", "SECRET=one\n")
        self.write(".env.local", "LOCAL=one\n")
        self.write(".ENV", "UPPER=one\n")
        self.write(".ssh/config", "Host x\n")
        self.write("id_ed25519", "PRIVATE\n")
        self.write("target.txt", "target\n")
        self.commit_all()
        before = {name: self.read_bytes(name)
                  for name in (".env", ".env.local", ".ENV",
                               ".ssh/config", "id_ed25519")}
        link_path = self.repo / "alias.txt"
        try:
            os.symlink(self.repo / ".env", link_path)
            created_link = True
        except OSError:
            created_link = False
        if not created_link:
            real = workspace._real_for_path
            link_norm = os.path.normcase(os.path.abspath(str(link_path)))
            env_real = os.path.realpath(str(self.repo / ".env"))

            def fake(candidate):
                candidate_norm = os.path.normcase(os.path.abspath(str(candidate)))
                if candidate_norm == link_norm:
                    return env_real
                return real(candidate)

            patcher = patch.object(workspace, "_real_for_path", side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)

        paths = [".env.local", ".ENV", ".ssh/config", "id_ed25519",
                 "alias.txt"]
        for rel in paths:
            with self.subTest(path=rel):
                gateway = self.build()
                edits = ([{"path": rel, "old_text": "SECRET",
                           "new_text": "X"}]
                         if rel == ".env.local" else
                         [{"path": rel, "create_text": "X"}])
                obs = self.dispatch_patch(gateway, edits)
                self.assertEqual(obs["status"], "error")
                self.assertEqual(obs["code"], "sensitive_file_denied")
                self.assertEqual(self.handler_calls, [])
                self.assertEqual(self.ledger.tool_calls_used, 0)
        for name, content in before.items():
            self.assertEqual(self.read_bytes(name), content)


if __name__ == "__main__":
    unittest.main()
