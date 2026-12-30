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
import shutil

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


def _validate_path_code(raw, root, sandbox, *, must_be_in_workspace=False):
    try:
        workspace.validate_path(raw, root, sandbox,
                                must_be_in_workspace=must_be_in_workspace)
    except WorkspaceError as exc:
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
        cwd = arguments.get("cwd", ".")
        if not isinstance(cwd, str):
            return None
        return check_command(command, args, root, sandbox, cwd=cwd)
    return None


def resolve_executable(command):
    """只查显式 PATH 目录，避免 Windows 的隐式当前目录搜索命中仓库伪造的垫片。"""
    if command not in _COMMAND_NAMES:
        return None
    name = command
    if os.name == "nt":
        # npm.cmd 仍可能经系统批处理解释器，只允许固定的 test / --silent。
        # 这里限制启动形态，不提供 OS 沙箱或对仓库测试代码的隔离。
        name += ".cmd" if command == "npm" else ".exe"
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory or not os.path.isabs(directory):
            continue
        candidate = os.path.join(directory, name)
        found = shutil.which(candidate)
        if found and os.path.normcase(found) == os.path.normcase(candidate):
            return found
    return None


def _sensitive_segment(text):
    # Windows 会丢弃段尾空格和点；目录名也要逐段查，不能只看末尾文件名。
    return any(workspace.is_sensitive(part.rstrip(" ."))
               for part in re.split(r"[/\\:=]", text))


def command_cwd(raw, root, sandbox):
    try:
        cwd = workspace.validate_path(raw, root, sandbox)
    except WorkspaceError:
        return None
    if _sensitive_segment(raw) or _sensitive_segment(cwd.abs_path):
        return None
    return cwd


_DENIED = "command_not_allowed"
_GIT_FLAGS = {
    "status": {"--short", "-s", "--branch", "-b", "--porcelain"},
    "log": {"--oneline", "--decorate", "--stat", "--name-only"},
    "show": {"--oneline", "--stat", "--name-only", "--no-patch"},
}
_FLAGS = {
    "unittest": {"-v", "-q", "-f", "discover"},
    "pytest": {"-q", "-v", "-x", "-s", "--tb=short", "--tb=long", "--tb=line"},
    "cargo": {"-q", "--all", "--workspace", "--lib", "--bins", "--tests",
              "--no-fail-fast"},
    "go": {"-v", "-race", "-short"},
}
_VALUES = {
    "unittest": {"-k", "-s", "-p", "-t"},
    "pytest": {"-k", "-m"},
    "go": {"-run"},
    "log": {"-n"},
}


def _operand(token, kind, option, root, sandbox, cwd):
    if not token.strip() or (token.startswith(("-", "@")) and kind != "cargo_tail"):
        return _DENIED
    if option == "-n":
        return None if re.fullmatch("[0-9]+", token) else _DENIED
    if kind == "go" and not option and not token.startswith("./"):
        return _DENIED
    # -k 等只取单个字面值，不把管道等独立结构当成位置参数。pytest 的
    # @文件会在解析选项前扩展，不能让文件内容绕开这里的逐项检查。
    literal = option in ("-k", "-m", "-run", "-p")
    if not literal:
        if re.search(r'[;&|<>$"!\x60()%]', token) or "=" in token:
            return _DENIED
        if kind in _GIT_FLAGS and re.search(r"[*?\[\]{}]", token):
            return _DENIED
    elif not re.search(r"[/\\:]", token) and not token.startswith("."):
        return None
    # POSIX 不会把字面反斜杠当目录分隔符，不能校验 a/b 后实际传入另一个 a\b。
    if os.name == "posix" and "\\" in token and not literal:
        return "out_of_scope"
    code = _check_operand_path(token, kind, root, sandbox, cwd)
    if code or kind != "unittest" or option not in (None, "-s"):
        return code
    # unittest 按点分模块逐级导入包，不能只检查字面名。包目录和同名 .py
    # 都可能是指向仓库外的链接；危险档只放开根边界，仍逐段检查敏感文件。
    # discover -s 也可接受模块名。后缀无效时加载器仍会尝试导入前缀，
    # 因此不能用整个名称是否合法来决定是否检查包目录。
    prefix = ""
    for part in token.split("."):
        if not part:
            break
        prefix = os.path.join(prefix, part)
        for candidate in (prefix, prefix + ".py"):
            code = _check_operand_path(candidate, kind, root, sandbox, cwd)
            if code:
                return code
        if not os.path.isdir(os.path.join(cwd.abs_path, prefix)):
            break
    return None


def _check_operand_path(token, kind, root, sandbox, cwd):
    # 路径由子进程从 cwd 解释，裸文件名也可能是链接。把真实 cwd 拼回仓库
    # 相对路径，避免错查根下的同名文件，同时保留绝对路径/盘符的词法拒绝。
    if re.match(r"^(?:[A-Za-z]:|[/\\])", token):
        path = token
    else:
        path = os.path.join(cwd.rel_path, token)
    try:
        checked = workspace.validate_path(path, root, sandbox)
    except WorkspaceError as exc:
        if kind in _GIT_FLAGS and exc.code == "sensitive_file_denied":
            return _DENIED
        return exc.code
    if _sensitive_segment(checked.abs_path):
        return _DENIED if kind in _GIT_FLAGS else "sensitive_file_denied"
    return None


def _match_arguments(kind, tokens, root, sandbox, cwd):
    flags = _GIT_FLAGS.get(kind, _FLAGS.get(kind, set()))
    values = _VALUES.get(kind, set())
    # show 默认包含 patch，且 show/log 输出不按敏感文件过滤。必须显式
    # 抑制 patch，并逐项拒绝 -p、--output、外部 diff 等未列选项。
    if kind == "show" and not {"--stat", "--name-only", "--no-patch"}.intersection(tokens):
        return _DENIED
    pending = None
    for token in tokens:
        if pending is None:
            if token in flags:
                continue
            if token in values:
                pending = token
                continue
            if kind == "pytest" and re.fullmatch("--maxfail=[0-9]+", token):
                continue
            if kind == "go" and re.fullmatch("-count=[0-9]+", token):
                continue
            if kind == "cargo" and token == "--":
                kind, flags = "cargo_tail", set()
                continue
        if kind == "cargo_tail" and token.startswith("-"):
            # 分隔符后是测试程序的 argv。带值选项也要检查等号右侧的路径。
            key, sep, value = token.partition("=")
            if not re.fullmatch(r"--?[\w-]+", key) or key in (
                    "-c", "-e", "-exec", "--manifest-path", "--output",
                    "--ext-diff", "--textconv", "-Command"):
                return _DENIED
            if not sep:
                continue
            token = value
        code = _operand(token, kind, pending, root, sandbox, cwd)
        if code:
            return code
        pending = None
    return _DENIED if pending else None


def check_command(command, args, root, sandbox, *, cwd="."):
    """7.4 只放行固定前缀及对应的选项、值和位置参数。"""
    if command not in _COMMAND_NAMES or not isinstance(args, list):
        return _DENIED
    directory = command_cwd(cwd, root, sandbox)
    if directory is None:
        return "cwd_out_of_scope"
    for arg in args:
        if not isinstance(arg, str) or re.search(r"[\x00-\x1f\x7f-\x9f]", arg):
            return _DENIED
        # git 还能把 rev:path 当成对象读取；即使带 --stat 也能泄漏文件，
        # 因此对所有 git 参数先封住冒号和敏感路径段。
        if command == "git" and (":" in arg or _sensitive_segment(arg)):
            return _DENIED
        if _sensitive_segment(arg):
            return "sensitive_file_denied"

    if command == "python":
        if len(args) < 2 or args[0] != "-m" or args[1] not in ("unittest", "pytest"):
            return _DENIED
        kind, tokens = args[1], args[2:]
    elif command == "pytest":
        kind, tokens = command, args
    elif command == "git":
        if not args or args[0] not in _GIT_FLAGS:
            return _DENIED
        kind, tokens = args[0], args[1:]
    elif command == "npm":
        if args not in (["test"], ["test", "--silent"]):
            return _DENIED
        kind, tokens = command, []
    else:
        if not args or args[0] != "test":
            return _DENIED
        kind, tokens = command, args[1:]

    code = _match_arguments(kind, tokens, root, sandbox, directory)
    if code:
        return code
    return None if resolve_executable(command) else _DENIED
