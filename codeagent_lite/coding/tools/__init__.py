"""002 工具注册表：恰好六个工具、严格参数 Schema、处理器私有。

为什么处理器引用只交给网关：模型和运行时只能看到工具目录（纯数据）与结构化
观察；如果处理器引用暴露给运行时或模型，任何提示注入或代码路径都可以绕过
网关直接调用文件读写/命令执行。因此注册表把处理器保存在私有 `_handlers`，
只提供 `handler_for_gateway` 给网关装配时取用，`catalog()` 只返回名称、描述
与参数 Schema 的深拷贝。

为什么注册表恰为六工具且不含搜索：002 新命令面禁止联网搜索/网页抓取；工具
总数固定为 `list_files`、`read_file`、`search_text`、`apply_patch`、
`run_command`、`git_diff`，审计查询是 CLI 命令而不是第七个工具。

为什么 Schema 严格拒绝额外字段/类型/范围：宽松校验会让模型用额外字段夹带
未预期内容，或把 bool 当 int、把字符串当行号；严格 Schema 在权限预检之后、
幂等/预算/审批之前拒绝 `invalid_arguments`，不调用处理器也不扣预算。
"""

from .common import (
    OBSERVATION_LIMIT,
    ToolError,
    byte_size,
    envelope_error,
    envelope_ok,
    finalize_observation,
    fit_observation,
    json_bytes,
)

TOOL_NAMES = ("list_files", "read_file", "search_text", "apply_patch",
              "run_command", "git_diff")

_DESCRIPTIONS = {
    "list_files": "List files and directories under a repository path.",
    "read_file": "Read a UTF-8 text file range from the repository.",
    "search_text": "Literal, case-sensitive UTF-8 substring search in the repository.",
    "apply_patch": "Apply structured edits (update or create) to workspace files.",
    "run_command": "Run an allowlisted command without a shell in the repository.",
    "git_diff": "Show a read-only unified diff of the repository.",
}

_PROPERTIES = {
    "list_files": {
        "path": {"type": "string"},
        "depth": {"type": "integer", "minimum": 1, "maximum": 3},
        "limit": {"type": "integer", "minimum": 1, "maximum": 500},
    },
    "read_file": {
        "path": {"type": "string"},
        "start_line": {"type": "integer", "minimum": 1},
        "end_line": {"type": "integer", "minimum": 1},
    },
    "search_text": {
        "query": {"type": "string"},
        "path": {"type": "string"},
        "glob": {"type": "string"},
        "max_results": {"type": "integer", "minimum": 1, "maximum": 200},
    },
    "apply_patch": {
        "edits": {"type": "array", "minItems": 1, "maxItems": 100},
    },
    "run_command": {
        "command": {"type": "string"},
        "args": {"type": "array", "items": {"type": "string"}},
        "cwd": {"type": "string"},
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 600},
    },
    "git_diff": {
        "path": {"type": "string"},
        "staged": {"type": "boolean"},
    },
}

_REQUIRED = {
    "list_files": (),
    "read_file": ("path",),
    "search_text": ("query",),
    "apply_patch": ("edits",),
    "run_command": ("command", "args"),
    "git_diff": (),
}


def schema_for(tool):
    props = _PROPERTIES[tool]
    return {
        "type": "object",
        "properties": {key: dict(value) for key, value in props.items()},
        "required": list(_REQUIRED[tool]),
        "additionalProperties": False,
    }


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _check_string(value, *, allow_empty=False):
    if not isinstance(value, str):
        return False
    if not allow_empty and not value:
        return False
    try:
        if len(value.encode("utf-8")) > 4096:
            return False
    except UnicodeEncodeError:
        return False
    return True


def validate_arguments(tool, arguments):
    """严格 Schema 校验；通过返回 None，否则返回 invalid_arguments。"""
    if tool not in TOOL_NAMES or not isinstance(arguments, dict):
        return "invalid_arguments"
    allowed = set(_PROPERTIES[tool])
    if set(arguments) - allowed:
        return "invalid_arguments"
    for key in _REQUIRED[tool]:
        if key not in arguments:
            return "invalid_arguments"
    if tool == "list_files":
        if "path" in arguments and not _check_string(arguments["path"]):
            return "invalid_arguments"
        if "depth" in arguments:
            value = arguments["depth"]
            if not _is_int(value) or not 1 <= value <= 3:
                return "invalid_arguments"
        if "limit" in arguments:
            value = arguments["limit"]
            if not _is_int(value) or not 1 <= value <= 500:
                return "invalid_arguments"
        return None
    if tool == "read_file":
        if not _check_string(arguments["path"]):
            return "invalid_arguments"
        for key in ("start_line", "end_line"):
            if key in arguments:
                value = arguments[key]
                if not _is_int(value) or value < 1:
                    return "invalid_arguments"
        return None
    if tool == "search_text":
        if not isinstance(arguments["query"], str):
            return "invalid_arguments"
        if "path" in arguments and not _check_string(arguments["path"]):
            return "invalid_arguments"
        if "glob" in arguments and not _check_string(arguments["glob"]):
            return "invalid_arguments"
        if "max_results" in arguments:
            value = arguments["max_results"]
            if not _is_int(value) or not 1 <= value <= 200:
                return "invalid_arguments"
        return None
    if tool == "apply_patch":
        edits = arguments["edits"]
        if not isinstance(edits, list) or not 1 <= len(edits) <= 100:
            return "invalid_arguments"
        total = 0
        for item in edits:
            if not isinstance(item, dict):
                return "invalid_arguments"
            keys = set(item)
            if keys == {"path", "old_text", "new_text"}:
                if not _check_string(item["path"]):
                    return "invalid_arguments"
                if not isinstance(item["old_text"], str) or not item["old_text"]:
                    return "invalid_arguments"
                if not isinstance(item["new_text"], str):
                    return "invalid_arguments"
                total += len(item["old_text"].encode("utf-8"))
                total += len(item["new_text"].encode("utf-8"))
            elif keys == {"path", "create_text"}:
                if not _check_string(item["path"]):
                    return "invalid_arguments"
                if not isinstance(item["create_text"], str):
                    return "invalid_arguments"
                total += len(item["create_text"].encode("utf-8"))
            else:
                return "invalid_arguments"
        if total > 256 * 1024:
            return "invalid_arguments"
        return None
    if tool == "run_command":
        if not _check_string(arguments["command"]):
            return "invalid_arguments"
        args = arguments["args"]
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            return "invalid_arguments"
        if "cwd" in arguments and not _check_string(arguments["cwd"]):
            return "invalid_arguments"
        if "timeout_seconds" in arguments:
            value = arguments["timeout_seconds"]
            if not _is_int(value) or not 1 <= value <= 600:
                return "invalid_arguments"
        return None
    if tool == "git_diff":
        if "path" in arguments and not _check_string(arguments["path"]):
            return "invalid_arguments"
        if "staged" in arguments and not isinstance(arguments["staged"], bool):
            return "invalid_arguments"
        return None
    return "invalid_arguments"


def _unavailable_handler(name):
    def handler(arguments):
        return envelope_error("tool_error", {"tool": name})
    return handler


class ToolRegistry:
    def __init__(self, root, sandbox, handlers=None):
        self.root = root
        self.sandbox = sandbox
        defaults = self._default_handlers()
        overrides = handlers or {}
        self._handlers = {}
        for name in TOOL_NAMES:
            handler = overrides.get(name, defaults.get(name))
            if handler is not None:
                self._handlers[name] = handler

    def _default_handlers(self):
        from .command import build_run_command_handler
        handlers = {"run_command": build_run_command_handler(self.root, self.sandbox)}
        try:
            from .read import build_read_handlers
            handlers.update(build_read_handlers(self.root, self.sandbox))
        except ImportError:
            pass
        try:
            from .patch import build_apply_patch_handler
            handlers["apply_patch"] = build_apply_patch_handler(
                self.root, self.sandbox)
        except ImportError:
            pass
        try:
            from ..diff import build_git_diff_handler
            handlers["git_diff"] = build_git_diff_handler(self.root, self.sandbox)
        except ImportError:
            pass
        for name in TOOL_NAMES:
            handlers.setdefault(name, _unavailable_handler(name))
        return handlers

    def catalog(self):
        return [
            {
                "name": name,
                "description": _DESCRIPTIONS[name],
                "parameters": schema_for(name),
            }
            for name in TOOL_NAMES
        ]

    def handler_for_gateway(self, name):
        return self._handlers.get(name)
