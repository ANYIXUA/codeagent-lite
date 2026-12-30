"""002 三档沙箱策略矩阵、路径/敏感预检与命令白名单匹配。

为什么集中在这里：权限矩阵（三档 × 六工具）和参数预检是网关权限阶段的唯一
依据；把策略放在独立纯函数模块里，便于测试锁定“只读档永远拒绝写/命令”、
“--full-auto 只提升 ask 不改变沙箱”等边界，也避免模型输入或 AGENTS.md 影响
策略判定。

为什么敏感文件在所有档位拒绝：danger-full-access 只解除读与命令的工作区路径
边界，不解除敏感文件规则、命令白名单、审批与账本；否则一个危险档就等于把
密钥文件暴露给模型。

为什么 apply_patch 在所有档位都只写工作区内：写操作的影响是持久的，即使
danger-full-access 也不允许改工作区外文件；这条边界独立于读/命令的路径放宽。

为什么命令白名单必须按“可执行文件 + 固定子命令/参数模式”匹配并做参数侧检查：
只匹配可执行名会被 `python -c`、`npm run <任意脚本>` 绕过；参数中的 `:`
（如 git 的 `rev:path`）和敏感路径段必须拒绝，因为 `git show/log` 的输出不做
敏感过滤。另注意：这是策略边界，不是 OS 沙箱；run_command 执行仓库测试本身
会运行仓库代码，白名单不能阻止恶意仓库代码。

为什么 --full-auto 只把 ask 提升为 allow：它只是本次 exec 运行的显式预授权，
不改变沙箱档位、不越过 read-only、敏感文件、路径边界和命令白名单，也不持久化。
"""

import os
import re

from . import workspace
from .workspace import WorkspaceError

TOOLS = ("list_files", "read_file", "search_text", "apply_patch", "run_command",
         "git_diff")
READONLY_TOOLS = ("list_files", "read_file", "search_text", "git_diff")
WRITE_TOOLS = ("apply_patch", "run_command")

_COMMAND_NAMES = ("python", "pytest", "npm", "cargo", "go", "git")


def permission(tool, sandbox, full_auto=False):
    """三档 × 六工具权限矩阵：allow / ask / deny。"""
    if tool not in TOOLS:
        return "deny"
    if tool in READONLY_TOOLS:
        return "allow"
    if sandbox == "read-only":
        # read-only 下写文件和执行命令永远拒绝，审批与 --full-auto 都不能覆盖。
        return "deny"
    if full_auto:
        # --full-auto 只把 ask 提升为 allow，不改变沙箱档位。
        return "allow"
    return "ask"


def _validate_path_code(raw, root, sandbox, *, must_be_in_workspace=False,
                        cwd=False):
    try:
        workspace.validate_path(raw, root, sandbox,
                                must_be_in_workspace=must_be_in_workspace)
    except WorkspaceError as exc:
        if cwd and exc.code == "out_of_scope":
            return "cwd_out_of_scope"
        if cwd and exc.code == "invalid_arguments":
            return "cwd_out_of_scope"
        return exc.code
    return None


def validate_glob(pattern, root, sandbox):
    """校验 search_text 的 glob：拒绝空/畸形与越界/敏感模式。"""
    if not isinstance(pattern, str) or not pattern.strip():
        return "invalid_glob"
    if "\x00" in pattern or any(ord(ch) < 32 for ch in pattern):
        return "invalid_glob"
    if pattern.count("[") != pattern.count("]"):
        return "invalid_glob"
    posix = pattern.replace("\\", "/")
    if posix.startswith("/") or re.match(r"^[A-Za-z]:", pattern) or ":" in pattern:
        return "out_of_scope"
    if any(seg == ".." for seg in posix.split("/")):
        return "out_of_scope"
    if workspace.is_sensitive(pattern):
        return "sensitive_file_denied"
    return None


def check_arguments(tool, arguments, root, sandbox):
    """权限阶段的参数预检；参数形态不足以判断时返回 None 交给 Schema。"""
    if not isinstance(arguments, dict):
        return None
    if tool in ("list_files", "read_file", "git_diff"):
        path = arguments.get("path")
        if isinstance(path, str):
            return _validate_path_code(path, root, sandbox)
        return None
    if tool == "search_text":
        path = arguments.get("path")
        if isinstance(path, str):
            code = _validate_path_code(path, root, sandbox)
            if code:
                return code
        glob = arguments.get("glob")
        if isinstance(glob, str):
            return validate_glob(glob, root, sandbox)
        return None
    if tool == "apply_patch":
        edits = arguments.get("edits")
        if not isinstance(edits, list):
            return None
        for item in edits:
            if isinstance(item, dict) and isinstance(item.get("path"), str):
                # 所有沙箱档位（含 danger-full-access）都只允许写工作区内。
                code = _validate_path_code(item["path"], root, sandbox,
                                           must_be_in_workspace=True)
                if code:
                    return code
        return None
    if tool == "run_command":
        command = arguments.get("command")
        args = arguments.get("args")
        if not isinstance(command, str):
            return None
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            return None
        cwd = arguments.get("cwd")
        if isinstance(cwd, str):
            code = _validate_path_code(cwd, root, sandbox, cwd=True)
            if code:
                return code
        return check_command(command, args, root, sandbox)
    return None


def _arg_path_code(arg, root, sandbox):
    if "\x00" in arg or any(ord(ch) < 32 for ch in arg):
        return "command_not_allowed"
    # 含冒号参数（git rev:path、Windows ADS 等）一律拒绝。
    if ":" in arg:
        return "command_not_allowed"
    segments = re.split(r"[/\\=]", arg)
    for segment in segments:
        if workspace.is_sensitive(segment):
            return "sensitive_file_denied"
    posix = arg.replace("\\", "/")
    looks_like_path = ("/" in posix or "\\" in arg or arg.startswith(".")
                       or posix.startswith("/") or re.match(r"^[A-Za-z]:", arg))
    if not looks_like_path:
        return None
    if any(seg == ".." for seg in posix.split("/")):
        return "out_of_scope"
    if posix.startswith("/"):
        if sandbox != "danger-full-access":
            return "out_of_scope"
        return _validate_path_code(arg, root, sandbox)
    return _validate_path_code(arg, root, sandbox)


def _option_values(args, options_with_value):
    """把 --opt value 形式归一为 (option, value) 检查；返回剩余 token 列表或错误。"""
    tokens = []
    i = 0
    while i < len(args):
        token = args[i]
        if token in options_with_value:
            if i + 1 >= len(args):
                return None, "command_not_allowed"
            tokens.append((token, args[i + 1]))
            i += 2
            continue
        tokens.append((token, None))
        i += 1
    return tokens, None


def _check_pytest_args(args):
    allowed_flags = {"-q", "-v", "-x", "-s"}
    allowed_tb = {"--tb=short", "--tb=long", "--tb=line"}
    i = 0
    while i < len(args):
        token = args[i]
        if token in allowed_flags or token in allowed_tb:
            i += 1
            continue
        if token.startswith("--maxfail="):
            if not token[len("--maxfail="):].isdigit():
                return "command_not_allowed"
            i += 1
            continue
        if token in ("-k", "-m"):
            if i + 1 >= len(args):
                return "command_not_allowed"
            i += 2
            continue
        if token.startswith("-p") or token == "--pyargs":
            return "command_not_allowed"
        if token.startswith("-"):
            return "command_not_allowed"
        i += 1
    return None


def check_command(command, args, root, sandbox):
    """7.4 命令白名单的基础匹配器；未列出的组合一律 command_not_allowed。"""
    if not isinstance(command, str) or not command:
        return "command_not_allowed"
    if "/" in command or "\\" in command or ":" in command:
        return "command_not_allowed"
    if command not in _COMMAND_NAMES:
        return "command_not_allowed"
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return "command_not_allowed"
    # 参数侧路径/敏感检查对所有白名单命令统一生效。
    for arg in args:
        code = _arg_path_code(arg, root, sandbox)
        if code:
            return code

    if command == "python":
        if len(args) < 2 or args[0] != "-m" or args[1] not in ("unittest", "pytest"):
            return "command_not_allowed"
        if args[1] == "unittest":
            rest = args[2:]
            i = 0
            while i < len(rest):
                token = rest[i]
                if token in ("-v", "-q", "-f", "discover"):
                    i += 1
                    continue
                if token in ("-s", "-p", "-t", "-k"):
                    if i + 1 >= len(rest):
                        return "command_not_allowed"
                    i += 2
                    continue
                if token.startswith("-"):
                    return "command_not_allowed"
                i += 1
            return None
        return _check_pytest_args(args[2:])
    if command == "pytest":
        return _check_pytest_args(args)
    if command == "npm":
        if not args or args[0] != "test":
            return "command_not_allowed"
        if len(args) == 1 or (len(args) == 2 and args[1] == "--silent"):
            return None
        return "command_not_allowed"
    if command == "cargo":
        if not args or args[0] != "test":
            return "command_not_allowed"
        allowed = {"-q", "--all", "--workspace", "--lib", "--bins", "--tests",
                   "--no-fail-fast", "--"}
        after_sep = False
        for token in args[1:]:
            if after_sep:
                continue
            if token == "--":
                after_sep = True
                continue
            if token in allowed:
                continue
            if token.startswith("-"):
                return "command_not_allowed"
        return None
    if command == "go":
        if not args or args[0] != "test":
            return "command_not_allowed"
        i = 1
        while i < len(args):
            token = args[i]
            if token in ("-v", "-race", "-short", "./..."):
                i += 1
                continue
            if token == "-run":
                if i + 1 >= len(args):
                    return "command_not_allowed"
                i += 2
                continue
            if token.startswith("-count="):
                if not token[len("-count="):].isdigit():
                    return "command_not_allowed"
                i += 1
                continue
            if token.startswith("-"):
                return "command_not_allowed"
            i += 1
        return None
    if command == "git":
        if not args or args[0] not in ("status", "log", "show"):
            return "command_not_allowed"
        sub = args[0]
        rest = args[1:]
        if sub == "status":
            allowed = {"--short", "-s", "--branch", "-b", "--porcelain"}
            for token in rest:
                if token.startswith("-") and token not in allowed:
                    return "command_not_allowed"
            return None
        if sub == "log":
            allowed = {"--oneline", "--decorate", "--stat", "--name-only"}
            i = 0
            while i < len(rest):
                token = rest[i]
                if token in allowed:
                    i += 1
                    continue
                if token == "-n":
                    if i + 1 >= len(rest) or not rest[i + 1].isdigit():
                        return "command_not_allowed"
                    i += 2
                    continue
                if token.startswith("-"):
                    return "command_not_allowed"
                i += 1
            return None
        # git show 输出默认是 patch，且输出不做敏感过滤，因此必须带抑制 patch
        # 的选项之一（--stat/--name-only/--no-patch），否则拒绝。
        allowed = {"--stat", "--oneline", "--name-only", "--no-patch"}
        suppress = False
        for token in rest:
            if token in ("--stat", "--name-only", "--no-patch"):
                suppress = True
                continue
            if token in allowed:
                continue
            if token.startswith("-"):
                return "command_not_allowed"
        if not suppress:
            return "command_not_allowed"
        return None
    return "command_not_allowed"
