"""002 命令面解析、帮助与用法错误。

顶层只依赖标准库与 coding.errors；demo 适配与运行时装配都在函数体内惰性导入，
这样 demo 路径不会加载第三方库或 002 运行时模块。
"""

from dataclasses import dataclass
import math

from .errors import (
    INVALID_OPTION,
    INVALID_OPTION_VALUE,
    INVALID_USAGE,
    TASK_REQUIRED,
    TTY_REQUIRED,
    UsageError,
)

SANDBOXES = ("read-only", "workspace-write", "danger-full-access")
NEW_MODELS = ("live", "mock")
DEMO_MODELS = ("live",)
DEMO_TASKS = ("demo", "review")

# 需要取值的选项；预扫描子命令时要跳过它们的值，否则会把选项值误当成位置参数。
VALUE_OPTIONS = {
    "--sandbox", "--model", "--model-timeout",
    "--search", "--search-limit", "--search-timeout",
}
SUBCOMMANDS = ("exec", "resume", "demo")


@dataclass(frozen=True)
class Command:
    kind: str
    target: str = ""
    task: str = ""
    session_id: str = ""
    sandbox: str = "workspace-write"
    model: str = "live"
    model_timeout: float = 120.0
    json: bool = False
    full_auto: bool = False
    search: str = ""
    search_limit: int = None
    search_timeout: float = 10.0


def _positive_float(raw, code=INVALID_OPTION_VALUE):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise UsageError(code) from None
    if not math.isfinite(value) or value <= 0:
        raise UsageError(code)
    return value


def _positive_int(raw):
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise UsageError(INVALID_OPTION_VALUE) from None
    if value < 1:
        raise UsageError(INVALID_OPTION_VALUE)
    return value


def _scan(argv):
    """定位子命令，同时识别顶层帮助。

    只有第一个位置参数恰为 exec/resume/demo 时才按子命令解析；`--` 之后一律是
    字面任务，避免把 `codeagent -- exec` 误解析成子命令。
    """
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--":
            return "plain", None
        if token in ("-h", "--help"):
            return "help_top", None
        if token.startswith("--"):
            name = token.split("=", 1)[0]
            if name in VALUE_OPTIONS and "=" not in token:
                i += 2
            else:
                i += 1
            continue
        if token.startswith("-") and token != "-":
            # 未知选项交给后面的解析器返回 4，不在预扫描阶段猜测其参数形态。
            return "plain", None
        if token in SUBCOMMANDS:
            return "subcommand", (token, i)
        return "plain", None
    return "plain", None


def _parse_tokens(tokens, allowed_values, allowed_flags):
    options = {}
    positionals = []
    literal = False
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if literal:
            positionals.append(token)
            i += 1
            continue
        if token == "--":
            literal = True
            i += 1
            continue
        if token in ("-h", "--help"):
            return "help", None
        if token.startswith("--"):
            name, eq, value = token.partition("=")
            if name in allowed_flags:
                if eq:
                    raise UsageError(INVALID_OPTION_VALUE)
                options[name] = True
                i += 1
                continue
            if name in allowed_values:
                if eq:
                    val = value
                else:
                    if i + 1 >= len(tokens):
                        raise UsageError(INVALID_OPTION_VALUE)
                    val = tokens[i + 1]
                    i += 1
                options[name] = val
                i += 1
                continue
            raise UsageError(INVALID_OPTION)
        if token.startswith("-") and token != "-":
            raise UsageError(INVALID_OPTION)
        positionals.append(token)
        i += 1
    return options, positionals


def parse(argv):
    """解析 argv 为 Command；任何参数非法抛 UsageError（退出码 4）。

    解析阶段不做任何仓库、配置或会话副作用，保证参数错误不会启动模型、调用工具
    或写入会话目录。
    """
    argv = list(argv)
    mode, found = _scan(argv)
    if mode == "help_top":
        return Command(kind="help", target="top")

    command = "plain"
    if mode == "subcommand":
        command, index = found
        del argv[index]
        allowed_values = {"--sandbox", "--model", "--model-timeout"}
        allowed_flags = set()
        if command == "exec":
            # --json 与 --full-auto 只属于非交互 exec；一次性命令、resume、
            # demo 使用这些标志时在解析阶段按非法选项返回 4，不产生副作用。
            allowed_flags = {"--json", "--full-auto"}
        elif command == "demo":
            allowed_values = {"--model", "--model-timeout", "--search",
                              "--search-limit", "--search-timeout"}
    else:
        allowed_values = {"--sandbox", "--model", "--model-timeout"}
        allowed_flags = set()

    parsed = _parse_tokens(argv, allowed_values, allowed_flags)
    if parsed[0] == "help":
        return Command(kind="help", target=command if command != "plain" else "top")
    options, positionals = parsed

    if command == "demo":
        return _build_demo(options, positionals)
    return _build_new(command, options, positionals)


def _build_demo(options, positionals):
    if len(positionals) > 1 or (positionals and positionals[0] not in DEMO_TASKS):
        raise UsageError(INVALID_USAGE)
    model = options.get("--model", "mock")
    if "--model" in options and model not in DEMO_MODELS:
        raise UsageError(INVALID_OPTION_VALUE)
    search = options.get("--search", "")
    if search and search != "bocha":
        raise UsageError(INVALID_OPTION_VALUE)
    search_limit = options.get("--search-limit")
    if search_limit is not None:
        search_limit = _positive_int(search_limit)
    return Command(
        kind="demo",
        target=positionals[0] if positionals else "demo",
        model=model,
        model_timeout=_positive_float(options.get("--model-timeout", 120)),
        search=search,
        search_limit=search_limit,
        search_timeout=_positive_float(options.get("--search-timeout", 10)),
    )


def _build_new(command, options, positionals):
    sandbox = options.get("--sandbox", "workspace-write")
    if sandbox not in SANDBOXES:
        raise UsageError(INVALID_OPTION_VALUE)
    model = options.get("--model", "live")
    if model not in NEW_MODELS:
        raise UsageError(INVALID_OPTION_VALUE)
    timeout = _positive_float(options.get("--model-timeout", 120))
    json_flag = bool(options.get("--json"))
    full_auto = bool(options.get("--full-auto"))

    if command == "exec":
        if not positionals:
            raise UsageError(TASK_REQUIRED)
        if len(positionals) > 1:
            raise UsageError(INVALID_USAGE)
        return Command(kind="exec", task=positionals[0], sandbox=sandbox, model=model,
                       model_timeout=timeout, json=json_flag, full_auto=full_auto)
    if command == "resume":
        if len(positionals) > 1:
            raise UsageError(INVALID_USAGE)
        return Command(kind="resume", session_id=positionals[0] if positionals else "",
                       sandbox=sandbox, model=model, model_timeout=timeout)
    if not positionals:
        return Command(kind="interactive", sandbox=sandbox, model=model,
                       model_timeout=timeout)
    if len(positionals) > 1:
        raise UsageError(INVALID_USAGE)
    return Command(kind="oneshot", task=positionals[0], sandbox=sandbox, model=model,
                   model_timeout=timeout)


_TOP_HELP = """usage: codeagent [options] [<task>]
       codeagent exec [options] <task>
       codeagent resume [options] [SESSION_ID]
       codeagent demo [demo|review] [options]

Commands:
  <no task>   start an interactive session (requires a terminal)
  <task>      run a one-shot task
  exec        run a non-interactive task
  resume      resume a saved session (requires a terminal)
  demo        run the 001 compatibility demo (default) or review

Options:
  -h, --help           show this help and exit
  --sandbox SANDBOX    read-only | workspace-write (default) | danger-full-access
  --model MODEL        live (default) | mock
  --model-timeout SEC  positive timeout in seconds (default 120)
  --json               exec only: print one JSON object
  --full-auto          exec only: auto-approve policy-allowed writes and commands

This is a policy boundary, not an OS sandbox.
"""

_SUB_HELP = {
    "exec": """usage: codeagent exec [options] <task>

Options:
  -h, --help           show this help and exit
  --sandbox SANDBOX    read-only | workspace-write (default) | danger-full-access
  --model MODEL        live (default) | mock
  --model-timeout SEC  positive timeout in seconds (default 120)
  --json               print one JSON object
  --full-auto          auto-approve policy-allowed writes and commands

This is a policy boundary, not an OS sandbox.
""",
    "resume": """usage: codeagent resume [options] [SESSION_ID]

Options:
  -h, --help           show this help and exit
  --sandbox SANDBOX    read-only | workspace-write (default) | danger-full-access
  --model MODEL        live (default) | mock
  --model-timeout SEC  positive timeout in seconds (default 120)

This is a policy boundary, not an OS sandbox.
""",
    "demo": """usage: codeagent demo [demo|review] [options]

Options:
  -h, --help             show this help and exit
  --model live           use the live model (default: offline mock)
  --model-timeout SEC    positive timeout in seconds (default 120)
  --search bocha         enable the Bocha search entry
  --search-limit N       positive per-run search limit
  --search-timeout SEC   positive timeout in seconds (default 10)
""",
}


def help_text(target):
    if target == "top":
        return _TOP_HELP
    return _SUB_HELP.get(target, _TOP_HELP)


def main_entry(argv, stdin, stdout, stderr, isatty):
    """002 命令入口：解析、帮助、终端前置检查，再分派到具体命令。

    命令行参数非法与环境/配置非法是两类错误：前者返回 4（usage），后者返回 1
    （failed/invalid_config）。这里只处理前者，且必须在任何仓库读取、配置读取或
    会话写入之前完成，避免参数错误产生副作用。
    """
    try:
        cmd = parse(argv)
    except UsageError as exc:
        print(f"usage {exc.code}", file=stderr)
        return 4

    if cmd.kind == "help":
        print(help_text(cmd.target), file=stdout, end="")
        return 0

    # 交互与 resume 需要真实终端；非 TTY 属于用法前置条件不满足，必须在读取配置、
    # 探测仓库或创建会话之前返回 4，避免把配置缺失误报成 1 或留下会话文件。
    if cmd.kind in ("interactive", "resume") and not isatty:
        print(f"usage {TTY_REQUIRED}", file=stderr)
        return 4

    # demo 子命令走隔离适配：不读 002 配置、不探测 Git 仓库、不创建会话。
    if cmd.kind == "demo":
        from .demo_cli import run_demo
        return run_demo(argv, stdin, stdout, stderr, isatty)

    return _dispatch(cmd, stdin, stdout, stderr, isatty)


def _dispatch(cmd, stdin, stdout, stderr, isatty):
    # 配置校验必须在探测仓库、创建会话和调用模型之前完成：环境/配置非法属于
    # 退出码 1，与命令行参数非法（4）严格区分，且不产生任何副作用。
    from .config import ConfigError, load_model_config
    import os

    try:
        config = load_model_config(os.environ, cmd.model, cmd.model_timeout)
    except ConfigError as exc:
        if exc.missing:
            print("failed invalid_config missing " + " ".join(exc.missing), file=stderr)
        else:
            print("failed invalid_config", file=stderr)
        return 1

    # 仓库根必须在配置校验之后、会话创建和模型/工具调用之前确定；不在 Git
    # 工作区时直接返回 4 not_git_repo，不留下会话文件。
    from .workspace import RepoRoot, WorkspaceError
    try:
        root = RepoRoot.discover(os.getcwd())
    except WorkspaceError as exc:
        print(f"usage {exc.code}", file=stderr)
        return 4

    if cmd.kind in ("exec", "oneshot"):
        from . import runtime
        from .approval import ApprovalPort
        from .output import render_human, render_json
        if cmd.kind == "exec":
            # exec 永不提示确认；--full-auto 仅作用于本次运行（不写入会话、
            # 不跨恢复保留），审批不可用直接 blocked/approval_unavailable（3）。
            approver = None
            approval_unavailable_blocks = True
        elif isatty:
            # 一次性命令在真实终端：提示写 stderr，从 stdin 读一行选择；
            # EOF 由运行时按 approval_eof 停止（退出码 2）。
            approver = ApprovalPort(stream=stdin, output=stderr)
            approval_unavailable_blocks = False
        else:
            # 一次性命令 stdin 非 TTY：审批不可用作为拒绝观察返回模型，
            # 不直接 blocked（只有最终答复前无 status=ok 才 blocked_after_denial）。
            approver = ApprovalPort(available=False)
            approval_unavailable_blocks = False
        try:
            model = build_model(config)
            result = runtime.run_exec(
                model, cmd.task, root.path, cmd.sandbox, cmd.full_auto,
                approver=approver, audit_factory=build_audit,
                approval_unavailable_blocks=approval_unavailable_blocks)
        except Exception:
            # 未预期异常只输出稳定码与脱敏结果，不输出异常原文或 traceback；
            # 失败结果仍绑定已探测的仓库根，便于 JSON 输出核对运行位置。
            result = runtime.failed_result("internal_error", cmd.full_auto,
                                           root=root.path)
        warnings = list(getattr(result, "warnings", ()) or ())
        if cmd.json:
            # JSON 模式下警告只进入 JSON 的 warnings 数组，保证 stdout 是单个对象、
            # stderr 不混入额外输出。
            stdout.write(render_json(result))
        else:
            stdout.write(render_human(result))
            # 人读模式把审计降级等警告写 stderr，不得静默通过。
            for code in warnings:
                print(f"warning {code}", file=stderr)
        return result.exit_code

    # 交互/resume 的完整运行时在后续切片接入；当前返回稳定用法错误，
    # 不产生任何副作用。
    print(f"usage {INVALID_USAGE}", file=stderr)
    return 4


def build_model(config):
    """模型工厂：S1 只接 mock；测试通过 patch 本函数注入脚本化 MockModel。

    不提供隐藏 CLI 选项或环境变量；live 模型接入在 S6，当前安全失败，不回退到 mock。
    """
    from .providers import MockModel
    if config.model == "mock":
        return MockModel()
    raise RuntimeError("live model unavailable")


def build_audit(session_id):
    """审计端口工厂：S2 使用内存审计，S5 接入落盘审计时改由本函数返回 AuditWriter。

    测试通过 patch 本函数注入失败审计端口；生产不提供跳过审计或放宽 fail-closed
    的 CLI 选项或环境变量。
    """
    from .audit import MemoryAudit
    return MemoryAudit(session_id)
