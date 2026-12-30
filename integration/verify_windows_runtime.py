"""Windows 实机验证。仅显式运行，使用临时仓库、临时 HOME 和本地命令。"""

import contextlib
import ctypes
from ctypes import wintypes
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from codeagent_lite.coding import cli
from codeagent_lite.coding.audit import read_records, verify_chain
from codeagent_lite.coding.providers import MockModel


def _stopped(pid):
    # Linux 上断言 argv 无法证明 Windows 已终止子孙进程。只请求同步权限，
    # 由内核判定 PID 已不存在或进程句柄已触发；访问被拒不能当成已退出。
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        return ctypes.get_last_error() == 87
    try:
        return kernel.WaitForSingleObject(handle, 1000) == 0
    finally:
        kernel.CloseHandle(handle)


def _cleanup_pids(pids):
    """仅在断言记录完成后兜底回收残留测试进程，避免临时目录清理被占用。"""
    taskkill_exe = os.path.join(os.environ["SystemRoot"], "System32", "taskkill.exe")
    for pid in pids:
        if not _stopped(pid):
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(pid)],
                executable=taskkill_exe,
                shell=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )


def _prepare(repo, bin_dir):
    repo.mkdir()
    bin_dir.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, capture_output=True, check=True)
    # 真正经过 Windows 的 .cmd 启动路径，不安装 npm 包，不依赖用户项目脚本。
    (bin_dir / "npm.cmd").write_text("@echo PATH-SHIM %1 %2\n", encoding="ascii")
    (repo / "npm.cmd").write_text("@echo WRONG-SHIM\n", encoding="ascii")
    for name, child in (("parent", "child"), ("child", "leaf"), ("leaf", None)):
        action = (f"subprocess.run([sys.executable, '-m', 'unittest', '{child}'], check=True)"
                  if child else "time.sleep(20)")
        (repo / (name + ".py")).write_text(
            "import os, sys, time, subprocess, unittest\nfrom pathlib import Path\n"
            "class Tree(unittest.TestCase):\n"
            "    def test_tree(self):\n"
            f"        Path('{name}.pid').write_text(str(os.getpid()), encoding='ascii')\n"
            f"        {action}\n", encoding="utf-8")


def _call(name, *args, **extra):
    return {"tool": "run_command", "arguments": dict(command=name, args=list(args), **extra)}


def _exercise(home, repo, bin_dir, checks):
    # 仅注入脚本化模型并旁观 Popen，保留真实策略、审批、审计、处理器及系统调用。
    invalid = [_call("npm", "test", "--silent" + ch) for ch in '&|<>^%!"()\r\n']
    calls = invalid + [_call("npm", "test", "--silent"),
                       _call("python", "-m", "unittest", "parent", timeout_seconds=5),
                       _call("git", "status", "--short")]
    model = MockModel(script=[calls, "done"])
    launches, kills, persisted = [], [], []
    start = subprocess.Popen
    audit_dir = home / ".codeagent-lite" / "audit"
    expected_taskkill = os.path.join(os.environ["SystemRoot"], "System32", "taskkill.exe")

    def observe(argv, **kwargs):
        name = Path(argv[0]).name.lower()
        if name == "taskkill":
            process = start(argv, **kwargs)
            kills.append((argv, kwargs.get("shell"), kwargs.get("executable"), process))
            return process
        if name in ("npm.cmd", "python.exe") or argv[1:] == ["status", "--short"]:
            launches.append((argv, kwargs.get("shell")))
            files = list(audit_dir.glob("*.jsonl"))
            if len(files) == 1:
                records = read_records(files[0])
                persisted.append(verify_chain(records).valid
                                 and records[-1]["event"] == "tool_executing"
                                 and records[-1]["dispatch_id"] == len(invalid) + len(launches))
            else:
                persisted.append(False)
        return start(argv, **kwargs)

    out, err = io.StringIO(), io.StringIO()
    with patch.object(cli, "build_model", return_value=model), \
            patch.object(shutil, "which", wraps=shutil.which) as lookup, \
            patch.object(subprocess, "Popen", side_effect=observe):
        code = cli.main_entry(["exec", "--model", "mock", "--full-auto", "--sandbox",
                               "workspace-write", "--json", "verify"],
                              io.StringIO(), out, err, False)
    data = json.loads(out.getvalue())
    observations = []
    if len(model.calls) >= 2 and model.calls[1][0].get("history"):
        observations = [item["observation"] for item in model.calls[1][0]["history"][0]["tool_calls"]]
    expected_obs = len(invalid) + 3
    npm, timeout, status = (observations[-3:] if len(observations) == expected_obs
                            else (None, None, None))
    checks["metacharacters"] = (
        len(launches) == 3
        and len(observations) == expected_obs
        and all(o["code"] == "command_not_allowed" for o in observations[:len(invalid)])
        and all(row["stage"] == "permission" and row["charge"] == 0
                for row in data["ledger"][:len(invalid)]))
    shim = bin_dir / "npm.cmd"
    # 裸 which 在 Windows 可能优先返回当前目录的假垫片。核对生产代码
    # 实际查找的 PATH 候选、启动的绝对路径及垫片输出，三者必须一致。
    checks["npm_cmd"] = (len(launches) >= 1
                         and npm is not None
                         and any(c.args == (str(shim),) for c in lookup.call_args_list)
                         and launches[0] == ([str(shim), "test", "--silent"], False)
                         and npm["data"]["exit_code"] == 0
                         and npm["data"]["stdout"].strip() == "PATH-SHIM test --silent")
    pid_files = [repo / f"{name}.pid" for name in ("parent", "child", "leaf")]
    pids = [int(p.read_text(encoding="ascii")) for p in pid_files if p.is_file()]
    try:
        checks["taskkill"] = (len(kills) == 1
                              and len(pids) == 3
                              and kills[0][1] is False
                              and kills[0][2] is not None
                              and os.path.normcase(kills[0][2]) == os.path.normcase(expected_taskkill)
                              and kills[0][0] == ["taskkill", "/T", "/F", "/PID", str(pids[0])]
                              and kills[0][3].returncode == 0)
        checks["tree_stopped"] = (timeout is not None
                                  and timeout["code"] == "timeout"
                                  and timeout["data"]["timed_out"]
                                  and len(set(pids)) == 3
                                  and all(_stopped(pid) for pid in pids))
    finally:
        _cleanup_pids(pids)
    checks["exec_full_auto"] = (code == data["exit_code"] == 0
                                and data["status"] == "completed"
                                and data["full_auto"] is True
                                and err.getvalue() == ""
                                and status is not None
                                and status["data"]["exit_code"] == 0
                                and sum(r["charge"] for r in data["ledger"]) == 3)
    records = read_records(audit_dir / (data["session_id"] + ".jsonl"))
    checks["audit_before_spawn"] = (persisted == [True] * 3 and verify_chain(records).valid
                                    and sum(r["event"] == "tool_finished" for r in records) == 3)


def run():
    if os.name != "nt":
        return {"status": "BLOCKED", "exit_code": 1, "checks": {}}
    checks = {}
    try:
        with tempfile.TemporaryDirectory(prefix="codeagent-s4-") as directory:
            home = Path(directory)
            repo, bin_dir = home / "repo", home / "bin"
            path = os.pathsep.join((str(bin_dir), str(Path(sys.executable).parent),
                                    os.environ["PATH"]))
            with patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home), PATH=path,
                            PYTHONDONTWRITEBYTECODE="1"):
                _prepare(repo, bin_dir)
                with contextlib.chdir(repo):
                    _exercise(home, repo, bin_dir, checks)
        checks["cleanup"] = not home.exists()
    except Exception as exc:
        # 未完成的检查不能推断为通过，也不打印系统异常原文或调用参数。
        return {"status": "FAIL", "exit_code": 1, "checks": checks,
                "error_type": type(exc).__name__}
    passed = all(checks.values())
    return {"status": "PASS" if passed else "FAIL", "exit_code": 0 if passed else 1,
            "checks": checks}


if __name__ == "__main__":
    result = run()
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(result["exit_code"])
