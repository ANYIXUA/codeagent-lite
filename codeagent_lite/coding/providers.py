"""002 模型提供者。

当前切片只提供离线 `MockModel`：它不读取环境变量、不联网、不启动子进程，
让默认测试和 `exec --model mock` 无需任何密钥即可运行。

为什么 MockModel 同时保留 `decide(task)` 与 `next(context, catalog)`：
S1 的单轮骨架和已有测试通过 `decide` 返回最终答复；S2 运行时循环需要按回合
拿到“多个工具调用或最终答复”，因此用 `next` 走脚本化决策，`decide` 只作为
向后兼容的简单答复入口。脚本条目是字符串（最终答复）或工具调用字典/列表。
"""

from dataclasses import dataclass, field

DEFAULT_FINAL_MESSAGE = "mock final reply"


@dataclass(frozen=True)
class ToolCall:
    """模型发出的单个工具调用（不含处理器引用）。"""

    tool: str
    arguments: dict = field(default_factory=dict)
    call_id: str = ""


@dataclass(frozen=True)
class TurnDecision:
    """一次模型调用的决策结果：工具调用列表或最终答复。"""

    tool_requests: tuple = ()
    final_message: object = None


class MockModel:
    def __init__(self, reply=DEFAULT_FINAL_MESSAGE, script=None):
        self.reply = reply
        self.script = list(script) if script is not None else None
        self._index = 0
        # 记录每次 next 调用看到的上下文与目录，供测试断言仓库根/沙箱/六工具。
        self.calls = []

    def decide(self, task):
        return self.reply

    def next(self, context, catalog):
        self.calls.append((context, catalog))
        if self.script is None:
            return TurnDecision(final_message=self.reply)
        if self._index >= len(self.script):
            # 脚本耗尽视为模型协议错误，由运行时映射为稳定码而非回退默认答复。
            raise RuntimeError("script_exhausted")
        entry = self.script[self._index]
        self._index += 1
        if isinstance(entry, str):
            return TurnDecision(final_message=entry)
        if isinstance(entry, TurnDecision):
            return TurnDecision(
                tool_requests=tuple(_as_tool_call(item)
                                    for item in entry.tool_requests),
                final_message=entry.final_message,
            )
        if isinstance(entry, (dict, ToolCall)) or _is_tool_call_like(entry):
            entry = [entry]
        if isinstance(entry, (list, tuple)):
            return TurnDecision(
                tool_requests=tuple(_as_tool_call(item) for item in entry))
        raise RuntimeError("invalid_script")


def _is_tool_call_like(item):
    """兼容网关 ToolRequest 等只暴露 tool/arguments/call_id 的调用对象。

    providers 不导入 gateway，避免模型层反向依赖网关结构；只需按字段鸭子
    类型归一为 ToolCall，运行时再转回自己的请求对象，处理器引用永不可见。
    """
    return (hasattr(item, "tool") and hasattr(item, "arguments")
            and hasattr(item, "call_id"))


def _as_tool_call(item):
    if isinstance(item, ToolCall):
        return item
    if isinstance(item, dict):
        return ToolCall(
            tool=item.get("tool", ""),
            arguments=item.get("arguments", {}),
            call_id=item.get("call_id", ""),
        )
    if _is_tool_call_like(item):
        return ToolCall(
            tool=getattr(item, "tool"),
            arguments=getattr(item, "arguments"),
            call_id=getattr(item, "call_id", ""),
        )
    raise RuntimeError("invalid_script")
