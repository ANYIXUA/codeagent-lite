import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding import cli


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True)


def make_repo(path, filename="initial.txt", content="hello\n"):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.invalid")
    git(path, "config", "commit.gpgsign", "false")
    (path / filename).write_text(content, encoding="utf-8")
    git(path, "add", filename)
    git(path, "commit", "-q", "-m", "init")
    return path


def toplevel(path):
    return git(path, "rev-parse", "--show-toplevel").stdout.strip()


class Discover(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_discover_uses_git_toplevel_from_subdir_and_nested_repo(self):
        from codeagent_lite.coding.workspace import RepoRoot

        outer = make_repo(self.tmp / "outer")
        subdir = outer / "a" / "b"
        subdir.mkdir(parents=True)
        nested = make_repo(outer / "nested", filename="nested.txt", content="n\n")

        self.assertEqual(RepoRoot.discover(outer).path, toplevel(outer))
        self.assertEqual(RepoRoot.discover(subdir).path, toplevel(subdir))
        self.assertEqual(RepoRoot.discover(subdir).path, toplevel(outer))
        self.assertEqual(RepoRoot.discover(nested).path, toplevel(nested))
        self.assertNotEqual(RepoRoot.discover(nested).path, toplevel(outer))

    def test_discover_follows_git_natural_result_for_worktree_and_submodule(self):
        from codeagent_lite.coding.workspace import RepoRoot

        main = make_repo(self.tmp / "main")
        worktree = self.tmp / "wt"
        git(main, "worktree", "add", "-q", str(worktree), "-b", "wt-branch")
        self.assertEqual(RepoRoot.discover(worktree).path, toplevel(worktree))

        subsrc = make_repo(self.tmp / "subsrc", filename="sub.txt", content="s\n")
        git(main, "-c", "protocol.file.allow=always", "submodule", "add", "-q",
            str(subsrc), "mod")
        git(main, "commit", "-q", "-m", "add submodule")
        module = main / "mod"
        self.assertEqual(RepoRoot.discover(module).path, toplevel(module))


class OutsideRepo(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        self._old_cwd = os.getcwd()
        os.chdir(self.outside)

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._tmp.cleanup()

    def test_outside_repo_returns_4_not_git_repo_without_model_or_tool_calls(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CODEAGENT_LITE_MODEL_")}
        env["HOME"] = str(self.home)
        env["USERPROFILE"] = str(self.home)
        with patch.dict(os.environ, env, clear=True):
            for argv, isatty in ((["exec", "--model", "mock", "task"], False),
                                 (["--model", "mock", "task"], True)):
                with self.subTest(argv=argv):
                    out, err = io.StringIO(), io.StringIO()
                    code = cli.main_entry(argv, io.StringIO(""), out, err, isatty)
                    self.assertEqual(code, 4)
                    self.assertIn("not_git_repo", err.getvalue())
                    self.assertNotIn("invalid_config", err.getvalue())
                    self.assertNotIn("Traceback", err.getvalue())
                    self.assertFalse((self.home / ".codeagent-lite").exists())


if __name__ == "__main__":
    unittest.main()
