"""结构化白名单命令；处理器只由网关在审批和执行审计成功后调用。"""

import os
import signal
import subprocess
import time

from .. import policy
from ..context import redact_text
from .common import (OBSERVATION_LIMIT, byte_size, envelope_error, envelope_ok,
                     finalize_observation)


def child_env():
    # 测试会运行仓库代码，模型、博查密钥及以后新增的 CODEAGENT_* 配置都
    # 不应交给它。保留其余父环境，不能据此宣称隔离了用户权限或网络。
    return {key: value for key, value in os.environ.items()
            if not key.upper().startswith("CODEAGENT_")}


def taskkill_argv(pid):
    return ["taskkill", "/T", "/F", "/PID", str(pid)]


def _terminate_tree(process):
    # 测试可能派生编译器或其他测试进程。Windows 仅 kill 父进程会留下子进程，
    # 故用系统 taskkill /T /F；脱离进程树的后代仍可能存活，不承诺 OS 隔离。
    if os.name == "nt":
        try:
            subprocess.run(
                taskkill_argv(process.pid), shell=False, timeout=5,
                executable=os.path.join(os.environ["SystemRoot"], "System32", "taskkill.exe"),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, env=child_env(), check=False)
        except (KeyError, OSError, subprocess.SubprocessError):
            pass
    else:
        # 新会话让组号等于子进程 PID，避免误杀调用者。即使组长已退出，
        # 仍需向忽略 TERM 的后代发送 KILL。
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                break
            except OSError:
                continue
            if sig == signal.SIGTERM:
                time.sleep(0.15)
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass
    # 脱离的后代可能继续持有管道，回收时也不能无限阻塞。
    try:
        return process.communicate(timeout=2)
    except subprocess.TimeoutExpired as exc:
        process.poll()
        return exc.output or b"", exc.stderr or b""


def build_run_command_handler(root, sandbox):
    def run_command(arguments):
        # 审批等待期间路径或链接可能改变，启动前再查一次，不能信任旧的解析。
        # danger-full-access 只解除读和命令的根边界，不能跳过敏感与白名单
        # 检查。网关的审批和审计也不能把运行仓库代码变成 OS 沙箱。
        code = policy.check_arguments("run_command", arguments, root, sandbox)
        if code:
            return envelope_error(code)
        cwd = policy.command_cwd(arguments.get("cwd", "."), root, sandbox)
        executable = policy.resolve_executable(arguments["command"])
        if cwd is None or executable is None:
            return envelope_error("command_not_allowed")
        # 逐项直传避免 Shell 二次解释。关闭 stdin，避免测试读走后续审批输入。
        # communicate 同时排空两路管道，避免只读一路时另一路写满造成死锁。
        # Windows 上 npm.cmd 由系统按批处理语义启动，解释器仍可能介入。
        # 只传 PATH 解析的固定垫片与已校验的 test/--silent，不拼接 cmd /c。
        try:
            process = subprocess.Popen(
                [executable, *arguments["args"]], shell=False, cwd=cwd.abs_path,
                env=child_env(), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                start_new_session=(os.name == "posix"))
        except (OSError, ValueError, subprocess.SubprocessError):
            return envelope_error("spawn_failed", {"exit_code": None, "timed_out": False})
        timed_out = False
        try:
            stdout, stderr = process.communicate(timeout=arguments.get("timeout_seconds", 120))
        except subprocess.TimeoutExpired:
            # 超时前测试可能已有副作用，不能重试，也不退还 executing 的预算。
            timed_out = True
            stdout, stderr = _terminate_tree(process)
        # 非零退出是测试失败等正常命令结果，仍然提供证据给模型与 Verifier。
        data = {
            "exit_code": process.returncode, "timed_out": timed_out,
            "stdout": stdout.decode("utf-8", "replace"),
            "stderr": stderr.decode("utf-8", "replace"),
            "stdout_truncated": False, "stderr_truncated": False,
        }
        return envelope_error("timeout", data) if timed_out else envelope_ok(data)
    return run_command


def finalize_command(observation, dispatch_id, session_id):
    """先交给 S2 归档完整结果，再把命令证据与脱敏后的末尾窗口放回摘要。"""
    raw = observation["data"]
    streams = ("stdout", "stderr")
    if not all(isinstance(raw.get(key), str) for key in streams):
        return finalize_observation(observation, dispatch_id, session_id)
    safe = {key: redact_text(raw[key]) for key in streams}
    if byte_size(observation) <= OBSERVATION_LIMIT:
        raw.update(safe)
        if byte_size(observation) <= OBSERVATION_LIMIT:
            return observation
    summary = finalize_observation(observation, dispatch_id, session_id)
    data = summary["data"]
    data.update(exit_code=raw.get("exit_code"), timed_out=raw.get("timed_out"))
    # 极长单行可能已占满 S2 摘要。保留行数与行首，给两个流的末尾留出空间；
    # 测试结论通常在末尾，单个大流不应挤掉另一个流的短错误信息。
    if byte_size(summary) > OBSERVATION_LIMIT // 2:
        for key in ("head", "tail", "error_lines"):
            data[key] = [line[:64] for line in data.get(key, [])]

    def retain(count):
        for key, value in safe.items():
            data[key] = value[-count:] if count else ""
            data[key + "_truncated"] = len(value) > count

    # 按字符切分防止截断 UTF-8，按实际 JSON 字节（含转义和信封）校验总上限。
    lo, hi = 0, OBSERVATION_LIMIT
    while lo < hi:
        mid = (lo + hi + 1) // 2
        retain(mid)
        if byte_size(summary) <= OBSERVATION_LIMIT:
            lo = mid
        else:
            hi = mid - 1
    retain(lo)
    return summary
