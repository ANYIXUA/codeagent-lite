"""结构化白名单命令；处理器只由网关在审批和执行审计成功后调用。"""

import os
import subprocess

from .. import policy
from ..context import redact_text
from .common import (OBSERVATION_LIMIT, byte_size, envelope_error, envelope_ok,
                     finalize_observation)


def child_env():
    # 测试会运行仓库代码，模型、博查密钥及以后新增的 CODEAGENT_* 配置都
    # 不应交给它。保留其余父环境，不能据此宣称隔离了用户权限或网络。
    return {key: value for key, value in os.environ.items()
            if not key.upper().startswith("CODEAGENT_")}


def build_run_command_handler(root, sandbox):
    def run_command(arguments):
        # 审批等待期间路径或链接可能改变，启动前再查一次，不能信任旧的解析。
        code = policy.check_arguments("run_command", arguments, root, sandbox)
        if code:
            return envelope_error(code)
        cwd = policy.command_cwd(arguments.get("cwd", "."), root, sandbox)
        executable = policy.resolve_executable(arguments["command"])
        if cwd is None or executable is None:
            return envelope_error("command_not_allowed")
        # 逐项直传避免 Shell 二次解释。关闭 stdin，避免测试读走后续审批输入。
        # communicate 同时排空两路管道，避免只读一路时另一路写满造成死锁。
        try:
            process = subprocess.Popen(
                [executable, *arguments["args"]], shell=False, cwd=cwd.abs_path,
                env=child_env(), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except (OSError, ValueError, subprocess.SubprocessError):
            return envelope_error("spawn_failed", {"exit_code": None, "timed_out": False})
        stdout, stderr = process.communicate()
        # 非零退出是测试失败等正常命令结果，仍然提供证据给模型与 Verifier。
        return envelope_ok({
            "exit_code": process.returncode, "timed_out": False,
            "stdout": stdout.decode("utf-8", "replace"),
            "stderr": stderr.decode("utf-8", "replace"),
            "stdout_truncated": False, "stderr_truncated": False,
        })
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
