"""002 最小运行时：Run/Step 状态机、多工具循环、审计事件与稳定失败映射。

为什么显式实现 Run/Step 状态机并逐次写 `state_transition` 审计事件：
S2 起会话恢复、审批等待、停止/阻断都依赖明确的终态语义（终态不再迁移）；
把每次迁移（scope/from/to/reason/step）落到审计里，事后可以从审计还原
“任务为什么停在这里”，而不是只看到最终状态。Run 状态为 created/running/
waiting_approval/completed/stopped/blocked/failed/interrupted，Step 为每个
模型回合。

为什么同轮多个工具调用按模型给出的顺序串行过网关：每个调用都要单独分配
dispatch_id、单独走完整六阶段、单独审批与扣费；串行保证账本、审计与观察顺序
可复现，也保证等待审批期间不会并发执行第二个写操作。任一调用被拒只影响它
自己，不阻断同轮其他调用。

为什么 `tool_error` 不是终态而内部未预期异常才是 `failed`：`tool_error` 是
工具层的结构化观察，模型可以据此换路径或修正参数继续；只有运行时自身无法
继续的内部异常才映射为 `failed/internal_error`（退出码 1），且不把异常原文
写进结果或审计。

为什么审计事件在这里只发不直接写文件：`coding/audit.py` 是唯一写审计文件的
模块；运行时只通过注入的 audit 端口提交事件。审计写入失败时记录
`audit_unavailable` 警告并继续（写/命令的 fail-closed 由网关执行）。

为什么只读任务不触发审批：权限矩阵把 `list_files`、`read_file`、`search_text`、
`git_diff` 在所有沙箱下都判为 `allow`，网关只在权限结果为 `ask` 时才进入审批；
因此只读任务在无终端的 `exec` 下也能直接执行，不读取确认输入，也不会触发
`approval_unavailable`。
"""

import copy
from dataclasses import dataclass
import secrets
import time

from .audit import AuditError, MemoryAudit
from .config import CodingLimits
from .context import ContextAssembler, ContextStop
from .gateway import CodingGateway, ToolRequest
from .ledger import Ledger
from .providers import TurnDecision

RUN_STATES = ("created", "running", "waiting_approval", "completed", "stopped",
              "blocked", "failed", "interrupted")
TERMINAL_STATES = ("completed", "stopped", "blocked", "failed", "interrupted")
_TRANSITIONS = {
    "created": frozenset({"running", "failed"}),
    "running": frozenset({"waiting_approval", "completed", "stopped", "blocked",
                          "failed", "interrupted"}),
    "waiting_approval": frozenset({"running", "stopped", "blocked", "failed",
                                   "interrupted"}),
    "completed": frozenset(),
    "stopped": frozenset(),
    "blocked": frozenset(),
    "failed": frozenset(),
    "interrupted": frozenset(),
}


class StateTransitionError(Exception):
    """非法状态迁移（终态不再迁移）。"""


class RunStateMachine:
    """Run/Step 共用的状态机：只允许合法迁移，终态不可再迁移。"""

    def __init__(self):
        self.state = "created"

    def transition(self, to_state, reason=""):
        if to_state not in RUN_STATES:
            raise StateTransitionError(to_state)
        if to_state not in _TRANSITIONS[self.state]:
            raise StateTransitionError(f"{self.state}->{to_state}")
        previous = self.state
        self.state = to_state
        return previous


@dataclass(frozen=True)
class TaskResult:
    status: str
    reason: str
    exit_code: int
    final_message: str
    full_auto: bool
    session_id: str
    diff: dict
    ledger: list
    warnings: tuple = ()
    verifier: object = None
    root: str = ""


class _UnavailableAudit:
    """审计文件无法创建时的降级端口：每次追加都失败，触发网关 fail-closed。"""

    def append(self, event):
        raise AuditError("audit_unavailable")


def empty_diff():
    """空的最终 diff 结构：本次会话改动与会话开始前基线两段均为空。"""
    return {
        "session": {
            "files": [],
            "truncated": False,
            "omitted_sensitive": 0,
        },
        "baseline": {
            "status": [],
            "summary": {
                "files_changed": 0,
                "added": 0,
                "removed": 0,
                "truncated": False,
                "omitted_sensitive": 0,
            },
            "diff": "",
            "truncated": False,
        },
        "truncated": False,
    }


def new_session_id():
    """时间前缀 + 随机安全串，保证安全字符集且不含路径分隔符或 `..`。"""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return stamp + "-" + secrets.token_hex(4)


def failed_result(reason, full_auto, session_id=None, warnings=(), root=""):
    return TaskResult(
        status="failed",
        reason=reason,
        exit_code=1,
        final_message="",
        full_auto=bool(full_auto),
        session_id=session_id or new_session_id(),
        diff=empty_diff(),
        ledger=[],
        warnings=tuple(warnings),
        root=root,
    )


def _normalize_decision(decision):
    """把模型返回归一为 (ToolRequest 列表, 最终答复)。"""
    if isinstance(decision, str):
        return [], decision
    tool_requests = ()
    message = None
    if isinstance(decision, TurnDecision):
        tool_requests = decision.tool_requests or ()
        message = decision.final_message
    else:
        raw = getattr(decision, "tool_requests", None)
        if raw:
            tool_requests = raw
        message = getattr(decision, "final_message", None)
    calls = []
    for item in tool_requests:
        if isinstance(item, ToolRequest):
            calls.append(item)
        elif isinstance(item, dict):
            calls.append(ToolRequest(
                tool=item.get("tool", ""),
                arguments=item.get("arguments", {}),
                call_id=item.get("call_id", ""),
            ))
        else:
            calls.append(ToolRequest(
                tool=getattr(item, "tool", ""),
                arguments=getattr(item, "arguments", {}),
                call_id=getattr(item, "call_id", ""),
            ))
    return calls, message


def run_exec(model, task, root, sandbox, full_auto, *, approver=None,
             audit_factory=None, registry=None, limits=None):
    """执行一次任务循环：上下文装配 → 模型调用 → 串行工具派发 → 结束判定。

    `completed` 只表示模型给出了最终答复且最终 diff 已捕获（本切片为空 diff），
    不代表测试通过或任务目标已达成；异常只映射到稳定码，不把异常原文带进结果。
    """
    session_id = new_session_id()
    limits = limits or CodingLimits()
    warnings = []

    def add_warning(code):
        if code not in warnings:
            warnings.append(code)

    if audit_factory is None:
        audit = MemoryAudit(session_id)
    else:
        try:
            audit = audit_factory(session_id)
        except AuditError:
            audit = _UnavailableAudit()
            add_warning("audit_unavailable")

    def emit(event):
        payload = dict(event)
        payload.setdefault("step", 0)
        try:
            audit.append(payload)
        except AuditError:
            add_warning("audit_unavailable")

    sm = RunStateMachine()

    def transition(scope, machine, to_state, reason, step):
        previous = machine.transition(to_state, reason)
        emit({
            "event": "state_transition",
            "scope": scope,
            "from": previous,
            "to": to_state,
            "reason": reason,
            "step": step,
        })

    transition("run", sm, "running", "start", 0)
    emit({
        "event": "run_started",
        "sandbox": sandbox,
        "full_auto": bool(full_auto),
        "max_turns": limits.max_turns,
        "max_tool_calls": limits.max_tool_calls,
    })

    from .tools import ToolRegistry
    if registry is None:
        registry = ToolRegistry(root, sandbox)
    ledger = Ledger(max_tool_calls=limits.max_tool_calls,
                    max_turns=limits.max_turns, session_id=session_id)

    def state_hook(to_state, reason):
        if sm.state == to_state:
            return
        try:
            transition("run", sm, to_state, reason, 0)
        except StateTransitionError:
            pass

    gateway = CodingGateway(
        session_id, ledger, registry, root, sandbox,
        full_auto=bool(full_auto), approver=approver, audit=audit,
        state_hook=state_hook,
    )

    history = []
    final_message = ""
    status, reason, exit_code = "completed", "completed", 0
    step_no = 0
    current_step_sm = None
    assembler = ContextAssembler(limits.max_context_bytes)

    try:
        while True:
            step_no += 1
            last_turn = step_no >= limits.max_turns
            # 最后一回合只允许结束：传给模型的工具目录为空。
            catalog = [] if last_turn else registry.catalog()
            step_sm = RunStateMachine()
            current_step_sm = step_sm
            transition("step", step_sm, "running", "start", step_no)
            emit({"event": "step_started", "step": step_no})

            # 每次调用模型前先按 UTF-8 字节预算装配上下文；装配失败（硬约束
            # 或最近完整交互装不下）必须在此停止，模型与工具调用次数均为 0。
            remaining = {
                "turns": max(0, limits.max_turns - (step_no - 1)),
                "tool_calls": max(0, limits.max_tool_calls
                                  - ledger.tool_calls_used),
            }
            projection = assembler.build({
                "task": task,
                "root": root,
                "sandbox": sandbox,
                "full_auto": bool(full_auto),
                "catalog": catalog,
                "history": history,
                "remaining": remaining,
                "last_turn": last_turn,
                "agents_md": "",
            })
            if isinstance(projection, ContextStop):
                # 上下文预算不足时不能在缺约束或半截交互上继续：停止且不消耗
                # 回合/工具预算，退出码 2。
                transition("step", step_sm, "stopped", projection.code, step_no)
                status, reason, exit_code = "stopped", projection.code, 2
                transition("run", sm, "stopped", projection.code, 0)
                break
            if projection.dropped:
                # 丢弃旧交互只影响本次投影；记录审计事件便于核对模型实际看到
                # 了多少历史，会话文件中的原始记录不被删除。
                emit({
                    "event": "context_dropped",
                    "step": step_no,
                    "dropped": int(projection.dropped),
                })
            context = projection.context
            ledger.turns_used += 1
            try:
                decision = model.next(context, catalog)
            except Exception:
                # 内部未预期异常：映射为 failed/internal_error，不记录异常原文。
                transition("step", step_sm, "failed", "internal_error", step_no)
                status, reason, exit_code = "failed", "internal_error", 1
                transition("run", sm, "failed", "internal_error", 0)
                break
            tool_requests, message = _normalize_decision(decision)
            if tool_requests:
                if last_turn:
                    transition("step", step_sm, "stopped", "max_turns", step_no)
                    status, reason, exit_code = "stopped", "max_turns", 2
                    transition("run", sm, "stopped", "max_turns", 0)
                    break
                budget_stop = False
                tool_records = []
                for call in tool_requests:
                    gateway.turn = step_no
                    request = ToolRequest(tool=call.tool,
                                          arguments=call.arguments,
                                          call_id=call.call_id)
                    # 串行逐个过完整网关：任一调用被拒只返回它自己的观察，
                    # 继续同轮后续调用；只有预算耗尽等终止码才跳出停止。
                    observation = gateway.dispatch(request)
                    tool_records.append({
                        "tool": call.tool,
                        "arguments": copy.deepcopy(call.arguments),
                        "call_id": call.call_id,
                        "observation": copy.deepcopy(observation),
                    })
                    if observation.get("code") == "max_tool_calls":
                        # 预算耗尽：停止，不再调用后续模型或工具。
                        budget_stop = True
                        break
                if tool_records:
                    # 同一回合的全部工具调用/观察作为完整交互组进入历史，
                    # 后续预算丢弃时整组保留或整组丢弃，不拆半组。
                    history.append({"turn": step_no,
                                    "tool_calls": tool_records})
                if budget_stop:
                    transition("step", step_sm, "stopped", "max_tool_calls",
                               step_no)
                    status, reason, exit_code = "stopped", "max_tool_calls", 2
                    transition("run", sm, "stopped", "max_tool_calls", 0)
                    break
                transition("step", step_sm, "completed", "done", step_no)
                continue
            if not isinstance(message, str) or not message.strip():
                transition("step", step_sm, "failed", "invalid_decision", step_no)
                status, reason, exit_code = "failed", "invalid_decision", 1
                transition("run", sm, "failed", "invalid_decision", 0)
                break
            final_message = message
            transition("step", step_sm, "completed", "done", step_no)
            transition("run", sm, "completed", "done", 0)
            break
    except Exception:
        if current_step_sm is not None \
                and current_step_sm.state not in TERMINAL_STATES:
            try:
                transition("step", current_step_sm, "failed", "internal_error",
                           step_no)
            except StateTransitionError:
                pass
        if sm.state not in TERMINAL_STATES:
            try:
                transition("run", sm, "failed", "internal_error", 0)
            except StateTransitionError:
                pass
        status, reason, exit_code = "failed", "internal_error", 1
        final_message = ""

    for code in gateway.warnings:
        add_warning(code)
    emit({
        "event": "run_finished",
        "status": status,
        "reason": reason,
        "exit_code": exit_code,
    })
    return TaskResult(
        status=status,
        reason=reason,
        exit_code=exit_code,
        final_message=final_message,
        full_auto=bool(full_auto),
        session_id=session_id,
        diff=empty_diff(),
        ledger=ledger.view(),
        warnings=tuple(warnings),
        verifier=None,
        root=root,
    )
