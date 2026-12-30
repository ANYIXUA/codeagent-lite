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
        if isinstance(entry, dict):
            entry = [entry]
        if isinstance(entry, (list, tuple)):
            calls = []
            for item in entry:
                if isinstance(item, ToolCall):
                    calls.append(item)
                elif isinstance(item, dict):
                    calls.append(ToolCall(
                        tool=item.get("tool", ""),
                        arguments=item.get("arguments", {}),
                        call_id=item.get("call_id", ""),
                    ))
                else:
                    raise RuntimeError("invalid_script")
            return TurnDecision(tool_requests=tuple(calls))
        raise RuntimeError("invalid_script")
