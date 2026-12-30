import contextlib
import ctypes
import os
from pathlib import Path
import signal
import subprocess
import time
from unittest.mock import patch

from codeagent_lite.coding.tools import command
from test_coding_run_command import CommandCase


def stopped(pid):
    if os.name == "nt":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 87  # PID 已不存在
        try:
            return kernel.WaitForSingleObject(handle, 1000) == 0
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    stat = Path(f"/proc/{pid}/stat")
    return stat.exists() and stat.read_text().split(") ")[-1].startswith("Z ")


class Timeouts(CommandCase):
    def tree(self):
        self.fixture("import subprocess\n"
                     "Path('parent.pid').write_text(str(os.getpid()))\n"
                     "subprocess.run([sys.executable, '-m', 'unittest', 'child'], check=True)")
        (self.root / "child.py").write_text(
            "import os, subprocess, sys\nfrom pathlib import Path\n"
            "Path('child.pid').write_text(str(os.getpid()))\n"
            "subprocess.run([sys.executable, '-m', 'unittest', 'leaf'], check=True)\n",
            encoding="utf-8")
        (self.root / "leaf.py").write_text(
            "import os, time, signal\nfrom pathlib import Path\n"
            "if os.name == 'posix': signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "Path('leaf.pid').write_text(str(os.getpid()))\n"
            "time.sleep(5)\nPath('late').touch()\n", encoding="utf-8")

    def test_timeout_kills_process_tree_returns_timeout_once_charges_once_and_spawn_failed(self):
        self.tree()
        with patch("subprocess.Popen", wraps=subprocess.Popen) as spawn:
            start = time.monotonic()
            obs = self.execute(timeout_seconds=2)
            self.assertEqual((obs["status"], obs["code"]), ("error", "timeout"))
            self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(sum("-m" in call.args[0] for call in spawn.call_args_list), 1)
        self.assertTrue(obs["data"]["timed_out"])
        self.assertEqual(self.ledger.tool_calls_used, 1)
        for event in ("tool_finished", "side_effect_receipt"):
            row, = self.records(event)
            self.assertIs(row["timed_out"], True)
        self.assertEqual(self.records("tool_finished")[0]["code"], "timeout")
        for name in ("parent", "child", "leaf"):
            pid = int((self.root / (name + ".pid")).read_text())
            self.assertTrue(stopped(pid), name)
        self.assertFalse((self.root / "late").exists())
        with patch("subprocess.Popen", side_effect=OSError("PRIVATE_OS_ERROR")) as spawn:
            failed = self.execute()
            spawn.assert_called_once()
        self.assertEqual(failed["code"], "spawn_failed")
        self.assertNotIn("PRIVATE_OS_ERROR", str(failed) + str(self.records()))
        self.assertEqual(self.ledger.tool_calls_used, 2)

    def test_windows_taskkill_command_uses_slash_t_slash_f_slash_pid(self):
        make_argv = getattr(command, "taskkill_argv", None)
        self.assertTrue(callable(make_argv))
        self.assertEqual(make_argv(12345), ["taskkill", "/T", "/F", "/PID", "12345"])

    def test_npm_cmd_shim_resolved_from_path_without_shell_string_concat(self):
        name = "npm.cmd" if os.name == "nt" else "npm"
        (self.root / name).write_text("not a valid shim", encoding="ascii")
        shim = self.home / name
        shim.write_text("@echo selected %1\n" if os.name == "nt" else
                        '#!/bin/sh\necho "selected $1"\n', encoding="ascii")
        shim.chmod(0o755)
        with contextlib.chdir(self.root), patch.dict(os.environ, PATH=str(self.home)), \
                patch("subprocess.Popen", wraps=subprocess.Popen) as spawn:
            obs = self.issue("npm", "test")
            self.assertEqual(obs["data"]["stdout"].strip(), "selected test")
            self.assertEqual(spawn.call_args.args[0], [str(shim), "test"])
            self.assertIs(spawn.call_args.kwargs["shell"], False)
            self.assertEqual(self.issue(str(self.root / name), "test")["code"],
                             "command_not_allowed")
            spawn.assert_called_once()

    def test_posix_executable_resolution_and_process_group_kill(self):
        self.tree()
        with contextlib.ExitStack() as stack:
            spawn = stack.enter_context(patch("subprocess.Popen", wraps=subprocess.Popen))
            if os.name == "posix":
                killpg = stack.enter_context(patch("os.killpg", wraps=os.killpg))
            obs = self.execute(timeout_seconds=2)
        self.assertEqual(obs["code"], "timeout")
        parent = int((self.root / "parent.pid").read_text())
        if os.name == "posix":
            self.assertTrue(spawn.call_args.kwargs["start_new_session"])
            self.assertEqual([c.args for c in killpg.call_args_list],
                             [(parent, signal.SIGTERM), (parent, signal.SIGKILL)])
        else:
            self.assertEqual(spawn.call_args.args[0], ["taskkill", "/T", "/F", "/PID", str(parent)])
            self.assertIs(spawn.call_args.kwargs["shell"], False)
        self.assertTrue(stopped(int((self.root / "leaf.pid").read_text())))

    def test_default_and_max_timeout_and_invalid_limits_before_launch(self):
        self.fixture()
        for options, expected in (({}, 120), ({"timeout_seconds": 600}, 600)):
            with patch.object(subprocess.Popen, "communicate", autospec=True,
                              side_effect=subprocess.Popen.communicate) as communicate:
                self.assertEqual(self.execute(**options)["status"], "ok")
                self.assertEqual(communicate.call_args.kwargs.get("timeout"), expected)
        with patch("subprocess.Popen") as spawn:
            for value in (0, 601, True, 1.5):
                self.assertEqual(self.execute(timeout_seconds=value)["code"], "invalid_arguments")
            spawn.assert_not_called()
