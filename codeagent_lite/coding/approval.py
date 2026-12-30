"""002 审批按键语义、提示字段与会话授权作用域。

为什么按键语义严格区分精确小写 `y` / `a` / `n`：审批是高风险边界，不能接受
`yes`、`Y`、`A`、带空格或多字符输入这类范围模糊的确认；只有精确 `y` 允许
一次、精确 `a` 建立本会话授权、其余（含 `n`、回车、空行、大写与多字符）一律
按拒绝处理。空行（用户直接回车）与真正 EOF 是两件事：空行是拒绝观察，EOF
表示输入流已结束，由审批端口返回 `eof`，运行时据此停止任务（`approval_eof`），
而不是让模型误以为只是被拒绝一次。

为什么 `apply_patch` 与 `run_command` 的会话授权粒度不同：`apply_patch` 是
结构化的文本补丁，授权覆盖当前仓库工作区内的非敏感文件即可，但仍要逐次
按真实路径校验工作区边界与敏感文件，`danger-full-access` 下也不能扩大到
仓库外；`run_command` 的副作用完全取决于可执行文件与参数，任何参数变化都
可能改变行为，因此只对完全相同的 `command` + `args` 免再询问，不按可执行名
或前缀泛化。

为什么授权不跨 resume、沙箱切换与新会话：授权是本次会话内存中的用户决定，
持久化会让恢复后的任务在用户不知情时自动获批；切换沙箱（尤其是切到
`danger-full-access`）会改变权限边界，旧授权不能沿用；新会话没有用户同意
过任何事情。因此三种情况都清空授权。

为什么只记录选择（`choice`/`scope`）而不记录原始按键：原始按键可能包含用户
误输入的敏感串或终端控制字符；账本/审计/会话只应保留归一后的选择与作用域，
不保留原始输入字符串。审批请求只展示工具名、目标摘要、影响范围、沙箱与
是否持久化，同样不把完整参数正文带进审计。

为什么本模块不依赖终端库：按键解析与作用域判断必须能用内存流测试，也避免
非 TTY/`--json` 路径意外加载 `rich`/`prompt_toolkit`；交互 TTY 的渲染与
输入由后续终端边界惰性封装。`--full-auto` 不在本模块绕过审批，它只会在
策略层把 `ask` 提升为 `allow`，不改变沙箱、不越过只读/敏感/白名单。
"""

from dataclasses import dataclass
import io
import os

from . import workspace
from .workspace import WorkspaceError

CHOICES = ("once", "session", "deny", "unavailable", "eof", "canceled")
SCOPE_APPLY_PATCH = "apply_patch_workspace"
SCOPE_COMMAND = "command_exact"
WRITE_TOOLS = ("apply_patch", "run_command")


def parse_key(raw):
    """解析单行审批输入：仅精确小写 y→once、a→session，其余一律 deny。"""
    if not isinstance(raw, str):
        return "deny"
    if raw.endswith("\r\n"):
        text = raw[:-2]
    elif raw.endswith("\n") or raw.endswith("\r"):
        text = raw[:-1]
    else:
        text = raw
    if text == "y":
        return "once"
    if text == "a":
        return "session"
    return "deny"


@dataclass(frozen=True)
class ApprovalRequest:
    """审批请求的展示模型：只含安全摘要字段，不含参数正文或原始输入。"""

    dispatch_id: object
    tool: str
    target: str
    impact: str
    sandbox: str
    persistent: bool = False

    def to_pending(self):
        return {
            "dispatch_id": self.dispatch_id,
            "tool": self.tool,
            "target": self.target,
            "target_summary": self.target,
            "impact": self.impact,
            "sandbox": self.sandbox,
            "persistent": bool(self.persistent),
        }


def _command_target(arguments):
    """命令目标摘要：可执行文件 + 首个/次个参数，避免输出完整 argv。"""
    command = arguments.get("command")
    args = arguments.get("args")
    # pytest 没有固定子命令，首个参数可能是私有路径，不能当成摘要显示。
    if command == "pytest":
        return command
    parts = [command]
    if isinstance(args, list) and args and isinstance(args[0], str):
        parts.append(args[0])
        if command == "python" and len(args) > 1 and isinstance(args[1], str):
            parts.append(args[1])
    return " ".join(parts)[:200]


def build_approval_request(tool, arguments, sandbox, dispatch_id=""):
    """从工具请求构造审批展示对象（工具名/目标/影响范围/沙箱/持久化）。"""
    arguments = arguments if isinstance(arguments, dict) else {}
    if tool == "apply_patch":
        edits = arguments.get("edits")
        paths = []
        if isinstance(edits, list):
            for item in edits:
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    paths.append(item["path"])
        target = ", ".join(paths)[:200]
        impact = f"writes {len(paths)} workspace file(s) via structured patch"
    elif tool == "run_command":
        target = _command_target(arguments)
        args = arguments.get("args")
        count = len(args) if isinstance(args, list) else 0
        impact = f"runs allowlisted command with {count} arg(s)"
    else:
        target = ""
        impact = "read-only tool"
    return ApprovalRequest(
        dispatch_id=dispatch_id,
        tool=tool,
        target=target,
        impact=impact,
        sandbox=sandbox,
        # 审批授权仅本会话生效，不写入会话文件，也不跨 resume。
        persistent=False,
    )


def format_prompt(pending):
    """渲染审批提示；字段与按键说明必须完整，不显示原始参数正文。"""
    if isinstance(pending, ApprovalRequest):
        pending = pending.to_pending()
    if not isinstance(pending, dict):
        pending = {}
    target = pending.get("target", pending.get("target_summary", ""))
    persistent = "true" if pending.get("persistent") else "false"
    return (
        "approval required\n"
        f"tool: {pending.get('tool', '')}\n"
        f"target: {target}\n"
        f"impact: {pending.get('impact', '')}\n"
        f"sandbox: {pending.get('sandbox', '')}\n"
        f"persistent: {persistent}\n"
        "y=允许一次  a=本会话都允许  n/回车=拒绝\n"
    )


class ApprovalPort:
    """审批端口：从输入流读取一次按键并返回 choice；不依赖终端库。

    `available=False` 或没有输入流时返回 `unavailable`（用于非 TTY 一次性
    命令的拒绝观察）；读到的流结束返回 `eof`；其余交给 `parse_key`。
    端口不保存原始输入行，只返回归一后的选择。
    """

    def __init__(self, stream=None, output=None, *, available=True):
        self._stream = stream
        self._output = output
        self._available = bool(available) and stream is not None

    @classmethod
    def from_input(cls, text, output=None):
        """内存流测试入口：用字符串构造一个文本输入流审批端口。"""
        return cls(io.StringIO(text), output=output)

    def ask(self, pending):
        if not self._available:
            return "unavailable"
        if self._output is not None:
            try:
                self._output.write(format_prompt(pending))
                flush = getattr(self._output, "flush", None)
                if flush is not None:
                    flush()
            except OSError:
                pass
        try:
            line = self._stream.readline()
        except Exception:
            return "unavailable"
        if line is None or line == "" or line == b"":
            return "eof"
        if isinstance(line, (bytes, bytearray)):
            try:
                line = bytes(line).decode("utf-8")
            except UnicodeDecodeError:
                return "deny"
        return parse_key(line)


def approval_event(dispatch_id, tool, choice, *, scope=None):
    """构造安全审批事件：只记录归一选择与作用域，绝不记录原始按键。"""
    if choice not in CHOICES:
        choice = "deny"
    if choice == "session":
        resolved_scope = scope if scope in (SCOPE_APPLY_PATCH, SCOPE_COMMAND) \
            else scope_for_tool(tool)
    else:
        resolved_scope = None
    return {
        "event": "approval",
        "dispatch_id": dispatch_id,
        "tool": tool,
        "choice": choice,
        "scope": resolved_scope,
    }


def scope_for_tool(tool):
    if tool == "apply_patch":
        return SCOPE_APPLY_PATCH
    if tool == "run_command":
        return SCOPE_COMMAND
    return None


class ApprovalPolicy:
    """本会话审批授权：按工具作用域记录，沙箱切换/resume/新会话清空。"""

    def __init__(self, root="", sandbox="workspace-write", session_id=""):
        self.root = os.fspath(root) if root else ""
        self.sandbox = sandbox
        self.session_id = session_id
        self._apply_patch_granted = False
        self._command_grants = set()

    # --- 授权记录 ---

    def grant(self, tool, arguments):
        """记录一次会话授权，返回作用域名；目标不合法时不建立授权。"""
        if tool == "apply_patch":
            if not self._apply_patch_allowed(arguments):
                return None
            self._apply_patch_granted = True
            return SCOPE_APPLY_PATCH
        if tool == "run_command":
            key = self._command_key(arguments)
            if key is None:
                return None
            self._command_grants.add(key)
            return SCOPE_COMMAND
        return None

    def check(self, tool, arguments):
        """检查当前请求是否被已有会话授权覆盖。"""
        if tool == "apply_patch":
            return self._apply_patch_granted and \
                self._apply_patch_allowed(arguments)
        if tool == "run_command":
            key = self._command_key(arguments)
            return key is not None and key in self._command_grants
        return False

    def clear(self):
        self._apply_patch_granted = False
        self._command_grants.clear()

    # --- 上下文失效 ---

    def switch_sandbox(self, sandbox):
        """沙箱档位变化时清空全部授权；同一档位不算切换。"""
        if sandbox != self.sandbox:
            self.clear()
            self.sandbox = sandbox

    def resume(self, session_id=None, sandbox=None):
        """resume 不恢复授权：清空并采用恢复后的上下文。"""
        self.clear()
        if session_id is not None:
            self.session_id = session_id
        if sandbox is not None:
            self.sandbox = sandbox

    def new_session(self, session_id, sandbox=None):
        """新会话没有任何已授予的授权。"""
        self.clear()
        self.session_id = session_id
        if sandbox is not None:
            self.sandbox = sandbox

    # --- 内部判定 ---

    def _apply_patch_allowed(self, arguments):
        # 会话授权只覆盖当前仓库工作区内非敏感文件：每次都用真实路径重验，
        # 避免通过符号链接、大小写变体或 danger-full-access 扩大范围。
        if not self.root or not isinstance(arguments, dict):
            return False
        edits = arguments.get("edits")
        if not isinstance(edits, list) or not edits:
            return False
        for item in edits:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                return False
            try:
                validated = workspace.validate_path(
                    item["path"], self.root, self.sandbox,
                    must_be_in_workspace=True)
            except WorkspaceError:
                return False
            if validated.rel_path in ("", "."):
                return False
        return True

    @staticmethod
    def _command_key(arguments):
        if not isinstance(arguments, dict):
            return None
        command = arguments.get("command")
        args = arguments.get("args")
        if not isinstance(command, str) or not command:
            return None
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            return None
        return (command, tuple(args))
