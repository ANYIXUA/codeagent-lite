import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from codeagent_lite.coding import diff as diff_module


class BaselineTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test User")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgsign", "false")

    def tearDown(self):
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

    def commit_all(self, message):
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def sha256(self, data):
        return hashlib.sha256(data).hexdigest()

    # TEST-15-01
    def test_baseline_stores_status_summary_hashes_only_and_no_full_diff_text_omits_sensitive(self):
        self.write("a.txt", "base\n")
        self.write(".env", "TOKEN_BASE=1\n")
        self.commit_all("base")
        self.write("a.txt", "changed line\n")
        self.write("u.txt", "untracked content\n")
        self.write(".env", "TOKEN_BASELINE_SECRET\n")

        baseline = diff_module.capture_baseline(str(self.repo), "workspace-write")

        self.assertEqual(set(baseline),
                         {"status", "summary", "hashes", "truncated"})
        self.assertNotIn("diff", baseline)
        self.assertNotIn("diff_text", baseline)
        self.assertEqual(
            [entry["path"] for entry in baseline["status"]],
            ["a.txt", "u.txt"])
        self.assertEqual(
            [entry["status"] for entry in baseline["status"]],
            ["modified", "untracked"])
        self.assertEqual(set(baseline["hashes"]), {"a.txt", "u.txt"})
        self.assertEqual(baseline["hashes"]["a.txt"],
                         self.sha256(b"changed line\n"))
        self.assertEqual(baseline["hashes"]["u.txt"],
                         self.sha256(b"untracked content\n"))
        self.assertEqual(baseline["summary"]["omitted_sensitive"], 1)
        self.assertEqual(baseline["summary"]["files_changed"], 2)

        rendered = json.dumps(baseline, ensure_ascii=False)
        self.assertNotIn("diff --git", rendered)
        self.assertNotIn("changed line", rendered)
        self.assertNotIn("untracked content", rendered)
        self.assertNotIn("TOKEN_BASELINE_SECRET", rendered)
        self.assertNotIn(".env", rendered)
        self.assertIs(baseline["truncated"], False)

    # TEST-15-02
    def test_baseline_summary_has_counts_truncated_omitted_sensitive_digest(self):
        self.write("big.txt", "base\n")
        self.write(".env", "BASE=1\n")
        self.commit_all("base")
        added = "".join(f"added line {i:05d} {'z' * 40}\n"
                        for i in range(2000))
        self.write("big.txt", "base\n" + added)
        self.write(".env", "SECRET_AFTER=1\n")

        first = diff_module.capture_baseline(str(self.repo), "workspace-write")
        second = diff_module.capture_baseline(str(self.repo), "workspace-write")

        summary = first["summary"]
        self.assertEqual(set(summary), {
            "files_changed", "added", "removed", "truncated",
            "omitted_sensitive", "digest",
        })
        self.assertEqual(summary["files_changed"], 1)
        self.assertEqual(summary["added"], 2000)
        self.assertEqual(summary["removed"], 0)
        self.assertIs(summary["truncated"], True)
        self.assertIs(first["truncated"], True)
        self.assertEqual(summary["omitted_sensitive"], 1)
        self.assertRegex(summary["digest"], r"^[0-9a-f]{64}$")
        self.assertEqual(first["summary"]["digest"], second["summary"]["digest"])
        self.assertEqual(first, second)

    # TEST-15-03
    def test_attribution_created_modified_and_modified_on_baseline(self):
        self.write("clean.txt", "clean base\n")
        self.write("dirty.txt", "dirty base\n")
        self.commit_all("base")
        self.write("dirty.txt", "dirty baseline change\n")
        baseline = diff_module.capture_baseline(str(self.repo), "workspace-write")

        self.write("created.txt", "brand new content\n")
        self.write("clean.txt", "clean base\nsession modification\n")
        self.write("dirty.txt", "dirty baseline change\nsession addition\n")
        current = diff_module.capture_current(str(self.repo), "workspace-write")
        attributed = diff_module.attribute_session_changes(baseline, current)

        by_path = {entry["path"]: entry for entry in attributed["files"]}
        self.assertEqual(set(by_path), {"created.txt", "clean.txt", "dirty.txt"})
        self.assertEqual(by_path["created.txt"]["kind"], "created")
        self.assertEqual(by_path["clean.txt"]["kind"], "modified")
        self.assertEqual(by_path["dirty.txt"]["kind"], "modified_on_baseline")
        self.assertIn("叠加在基线改动上",
                      by_path["dirty.txt"]["note"])
        self.assertNotIn("叠加在基线改动上", by_path["clean.txt"]["note"])
        self.assertIn("brand new content", by_path["created.txt"]["diff"])
        self.assertIn("session modification", by_path["clean.txt"]["diff"])
        self.assertIn("session addition", by_path["dirty.txt"]["diff"])
        self.assertEqual([e["path"] for e in attributed["created"]],
                         ["created.txt"])
        self.assertEqual([e["path"] for e in attributed["modified"]],
                         ["clean.txt"])
        self.assertEqual(
            [e["path"] for e in attributed["modified_on_baseline"]],
            ["dirty.txt"])

    # TEST-15-04
    def test_baseline_dirty_unchanged_file_not_counted_as_session_change(self):
        self.write("a.txt", "base\n")
        self.write("b.txt", "clean base\n")
        self.commit_all("base")
        self.write("a.txt", "baseline dirty\n")
        baseline = diff_module.capture_baseline(str(self.repo), "workspace-write")

        self.write("b.txt", "clean base\nsession change\n")
        current = diff_module.capture_current(str(self.repo), "workspace-write")
        attributed = diff_module.attribute_session_changes(baseline, current)

        self.assertEqual([entry["path"] for entry in attributed["files"]],
                         ["b.txt"])
        self.assertNotIn("a.txt",
                         [entry["path"] for entry in attributed["created"]])
        self.assertNotIn("a.txt",
                         [entry["path"] for entry in attributed["modified"]])
        self.assertNotIn(
            "a.txt",
            [entry["path"] for entry in attributed["modified_on_baseline"]])
        self.assertEqual(attributed["baseline_only"], ["a.txt"])
        self.assertEqual([entry["path"] for entry in baseline["status"]],
                         ["a.txt"])

    # TEST-15-05
    def test_sensitive_omitted_and_binary_summary_in_both_sections(self):
        self.write("tracked.txt", "base\n")
        self.write("bin.dat", b"\x00BASE_BIN_BODY\n")
        self.write(".env", "BASE_SECRET=1\n")
        self.commit_all("base")
        self.write("bin.dat", b"\x00BASELINE_BIN_SENTINEL\n")
        self.write(".env", "BASELINE_SECRET_SENTINEL=1\n")
        baseline = diff_module.capture_baseline(str(self.repo), "workspace-write")
        baseline_json = json.dumps(baseline, ensure_ascii=False)
        self.assertEqual(baseline["summary"]["omitted_sensitive"], 1)
        self.assertNotIn("BASELINE_SECRET_SENTINEL", baseline_json)
        self.assertNotIn(".env", baseline_json)
        self.assertNotIn("BASELINE_BIN_SENTINEL", baseline_json)
        self.assertIn("bin.dat", [e["path"] for e in baseline["status"]])
        self.assertTrue(
            [e for e in baseline["status"] if e["path"] == "bin.dat"][0]["binary"])

        self.write("secret.key", "SESSION_SECRET_SENTINEL\n")
        self.write("session.bin", b"\x00SESSION_BIN_SENTINEL\n")
        self.write("tracked.txt", "base\nsession\n")
        current = diff_module.capture_current(str(self.repo), "workspace-write")
        attributed = diff_module.attribute_session_changes(baseline, current)
        self.assertEqual(attributed["omitted_sensitive"], 1)
        self.assertNotIn("secret.key",
                         [entry["path"] for entry in attributed["files"]])
        session_by_path = {entry["path"]: entry
                           for entry in attributed["files"]}
        self.assertIn("session.bin", session_by_path)
        binary_entry = session_by_path["session.bin"]
        self.assertTrue(binary_entry["binary"])
        self.assertIn("Binary files", binary_entry["diff"])
        self.assertNotIn("SESSION_BIN_SENTINEL", binary_entry["diff"])
        rendered = json.dumps(attributed, ensure_ascii=False)
        self.assertNotIn("SESSION_SECRET_SENTINEL", rendered)
        self.assertNotIn("SESSION_BIN_SENTINEL", rendered)
        self.assertNotIn("secret.key", rendered)
        self.assertNotIn("BASELINE_SECRET_SENTINEL", rendered)
        self.assertNotIn("BASELINE_BIN_SENTINEL", rendered)


if __name__ == "__main__":
    unittest.main()
