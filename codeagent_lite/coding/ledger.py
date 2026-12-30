"""002 账本：预算计数、dispatch_id 分配、安全事件视图与语义幂等回执。

为什么 `executing` 即扣费（含随后超时/失败）：工具调用预算约束的是“真正启动过
副作用”的次数；一旦进入执行阶段，即使处理器超时或失败，也已经消耗了一次调用
机会，事后退款会让无限重试绕过预算。因此扣费发生在执行开始，而不是成功之后。

为什么拒绝/取消/审批不可用/幂等重放不扣费：这些路径都没有调用处理器，没有
产生副作用；若也扣费，拒绝和重放会挤占正常任务的预算，且与“拒绝不扣预算”
的安全语义相反。

为什么恢复时从最大 dispatch_id 续增且不得复用：dispatch_id 是会话内派发去重
的键；恢复后如果复用旧编号，新的调用会被误判成旧调用的重放而直接返回旧结果，
跳过审批与执行。因此恢复时取历史最大值 + 1，且分配只在本模块发生，网关和
运行时都不能自行生成编号。

为什么语义键与 dispatch_id 并存：dispatch_id 解决“同一次派发被重复提交”的
去重；语义键 `session_id:tool:sha256(canonical_json(arguments))` 解决“同会话
内等价参数再次提交”的副作用核对。对象键排序、数组保序保证等价参数得到相同
语义键，而数组顺序不同（例如多次编辑顺序不同）仍是不同操作。

为什么只对 apply_patch 成功建立回执、run_command 只记不拦截、只读工具不建
回执：apply_patch 重复应用同一补丁会二次改文件，必须用回执短路；run_command
在改代码后重跑同一测试是合法行为，只能记录不能拦截；只读工具没有副作用，建
回执只会增加噪音。失败的 patch 不建回执，允许修正后重试。

为什么安全视图只放白名单字段：账本会进入 `--json.ledger` 与输出，绝不能包含
原始参数（补丁正文、命令 argv）、文件正文、确认输入或异常原文。
"""

import hashlib
import json

SAFE_FIELDS = (
    "seq", "turn", "dispatch_id", "tool", "decision", "stage",
    "code", "executed", "charge", "used", "limit",
)

RECEIPT_TOOLS = ("apply_patch", "run_command")


def canonical_json(value):
    """与审计一致的规范化 JSON：对象键排序、数组保序、无多余空白、UTF-8。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def semantic_key(session_id, tool, arguments):
    digest = hashlib.sha256(canonical_json(arguments).encode("utf-8")).hexdigest()
    return f"{session_id}:{tool}:{digest}"


class Ledger:
    def __init__(self, max_tool_calls=60, max_turns=30, session_id=""):
        self.session_id = session_id
        self.max_tool_calls = max_tool_calls
        self.max_turns = max_turns
        self.tool_calls_used = 0
        self.turns_used = 0
        self._last_dispatch = 0
        self._seq = 0
        self._events = []
        self._charged = set()
        self._receipts = {}

    def allocate_dispatch(self):
        """唯一分配 dispatch_id 的入口：会话内唯一、单调递增。"""
        self._last_dispatch += 1
        return self._last_dispatch

    def observe_dispatch(self, dispatch_id):
        """记录外部传入的 dispatch_id（重放/恢复），保证后续分配仍单调递增。

        为什么不在网关里自增：dispatch_id 的唯一分配入口始终是 ledger；外部
        指定已有或更大的编号时只同步水位线，不重排、不复用旧编号。
        """
        if isinstance(dispatch_id, int) and not isinstance(dispatch_id, bool):
            self._last_dispatch = max(self._last_dispatch, dispatch_id)

    def semantic_key(self, tool, arguments):
        return semantic_key(self.session_id, tool, arguments)

    def charge_execution(self, *, turn, dispatch_id, tool):
        """执行开始时扣一次工具调用预算；同一 dispatch_id 只扣一次。"""
        if dispatch_id in self._charged:
            return False
        if self.tool_calls_used >= self.max_tool_calls:
            return False
        self.tool_calls_used += 1
        self._charged.add(dispatch_id)
        self.record(turn=turn, dispatch_id=dispatch_id, tool=tool,
                    decision="allow", stage="execute", code="ok",
                    executed=True, charge=1)
        return True

    def record(self, *, turn=0, dispatch_id=None, tool="", decision="",
               stage="", code="", executed=False, charge=0, **extra):
        """记录安全事件；只保留白名单字段，原始参数/正文一律丢弃。"""
        self._seq += 1
        event = {
            "seq": self._seq,
            "turn": turn,
            "dispatch_id": dispatch_id,
            "tool": tool,
            "decision": decision,
            "stage": stage,
            "code": code,
            "executed": bool(executed),
            "charge": int(charge),
            "used": self.tool_calls_used,
            "limit": self.max_tool_calls,
        }
        self._events.append(event)
        return event

    def view(self):
        return [dict(event) for event in self._events]

    # --- 副作用回执 ---

    def store_receipt(self, *, tool, arguments, dispatch_id, files_changed=None,
                      file_hashes=None, exit_code=None, timed_out=None):
        if tool not in RECEIPT_TOOLS:
            return None
        key = self.semantic_key(tool, arguments)
        receipt = {
            "semantic_key": key,
            "tool": tool,
            "dispatch_id": dispatch_id,
            "files_changed": list(files_changed or []),
            "file_hashes": dict(file_hashes or {}),
            "exit_code": exit_code,
            "timed_out": timed_out,
        }
        self._receipts[key] = receipt
        return dict(receipt)

    def receipt_for(self, tool, arguments):
        key = self.semantic_key(tool, arguments)
        receipt = self._receipts.get(key)
        return dict(receipt) if receipt is not None else None

    def receipt_by_key(self, key):
        receipt = self._receipts.get(key)
        return dict(receipt) if receipt is not None else None

    def receipts(self):
        return [dict(receipt) for receipt in self._receipts.values()]

    # --- 恢复 ---

    def restore(self, events):
        """从会话/账本事件恢复计数器、dispatch_id 序号与回执表。"""
        max_dispatch = 0
        max_used = 0
        for event in events or ():
            if not isinstance(event, dict):
                continue
            dispatch_id = event.get("dispatch_id")
            if isinstance(dispatch_id, int) and not isinstance(dispatch_id, bool):
                max_dispatch = max(max_dispatch, dispatch_id)
            used = event.get("used")
            if isinstance(used, int) and not isinstance(used, bool):
                max_used = max(max_used, used)
            kind = event.get("type") or event.get("event") or event.get("kind")
            if kind == "side_effect_receipt" and not event.get("replayed"):
                self._restore_receipt(event)
        self._last_dispatch = max(self._last_dispatch, max_dispatch)
        self.tool_calls_used = min(max(self.tool_calls_used, max_used),
                                   self.max_tool_calls)

    def _restore_receipt(self, event):
        key = event.get("semantic_key")
        if not isinstance(key, str) or not key:
            return
        tool = event.get("tool")
        if tool not in RECEIPT_TOOLS:
            return
        self._receipts[key] = {
            "semantic_key": key,
            "tool": tool,
            "dispatch_id": event.get("dispatch_id"),
            "files_changed": list(event.get("files_changed") or []),
            "file_hashes": dict(event.get("file_hashes") or {}),
            "exit_code": event.get("exit_code"),
            "timed_out": event.get("timed_out"),
        }
