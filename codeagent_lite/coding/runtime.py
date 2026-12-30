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
import hashlib
import secrets
import time

from . import diff as diff_module
from .audit import AuditError, CommandAudit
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


class _AuditCapture:
    """透传审计端口并保留本次运行事件副本，供规则式 Verifier 按序核对证据。

    为什么不直接读取审计文件或依赖某个具体审计实现：运行时可能被注入内存
    审计、写盘审计或测试桩，统一在端口层记录已成功提交的事件，既保留真实
    的 `seq`（审计实现返回时），也保证审计写入失败的事件不会被当作证据。
    """

    def __init__(self, inner):
        self.inner = inner
        self.records = []
        self._seq = 0

    def append(self, event):
        record = self.inner.append(event)
        if isinstance(record, dict):
            captured = dict(record)
        else:
            captured = dict(event)
        seq = captured.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            self._seq += 1
            captured["seq"] = self._seq
        else:
            self._seq = max(self._seq, seq)
        if "event" not in captured and isinstance(event, dict):
            captured["event"] = event.get("event")
        self.records.append(captured)
        return record


def _empty_baseline():
    """空基线的稳定结构：无状态清单、无文件哈希、digest 为空 diff 的哈希。"""
    return {
        "status": [],
        "summary": {
            "files_changed": 0,
            "added": 0,
            "removed": 0,
            "truncated": False,
            "omitted_sensitive": 0,
            "digest": hashlib.sha256(b"").hexdigest(),
        },
        "hashes": {},
        "truncated": False,
    }


def empty_diff():
    """空的最终 diff 结构：本次会话改动与会话开始前基线两段均为空。"""
    return {
        "session": {
            "files": [],
            "diff": "",
            "truncated": False,
            "omitted_sensitive": 0,
        },
        "baseline": _empty_baseline(),
        "truncated": False,
    }


# Verifier 的固定完成声称模式与测试类命令清单（REQ-23）。规则判定不调用模型：
# 任务是否“测试通过/已修复”只由本次 run 的安全审计证据核对，不用模型自评，
# 避免模型在测试失败时仅靠一句“测试通过”绕过完成条件。
_CLAIM_PATTERNS = ("测试通过", "测试全部通过", "已修复",
                   "tests pass", "all tests pass")
_TEST_COMMAND_KINDS = frozenset({
    "python -m unittest", "python -m pytest", "pytest",
    "npm test", "cargo test", "go test",
})
# 测试类命令之外的 git status 等只读命令即使退出 0 也不能算测试证据：
# 它们不运行测试，只看工作区状态。
# 为什么以最后一次成功 apply_patch 的审计 seq 为界：补丁前的测试通过不能证明
# 补丁后代码仍通过；若本 run 没有成功补丁，则以 run_started 为界，防止引用
# 本次运行之前的历史测试记录。
_EVIDENCE_LABELS = ("missing_test_pass", "last_test_failed",
                    "diff_not_captured")


def _has_completion_claim(final_message):
    if not isinstance(final_message, str):
        return False
    lowered = final_message.casefold()
    return any(pattern.casefold() in lowered for pattern in _CLAIM_PATTERNS)


def _verify_evidence(final_message, records):
    """按本次 run 的审计事件做规则式证据核对，返回安全的 verifier 结果对象。"""
    claim = _has_completion_claim(final_message)
    patch_records = [
        record for record in records
        if isinstance(record, dict)
        and record.get("event") == "tool_finished"
        and record.get("tool") == "apply_patch"
        and record.get("status") == "ok"
    ]
    last_patch = patch_records[-1] if patch_records else None
    if last_patch is not None:
        boundary = last_patch.get("seq", 0)
    else:
        run_started = next(
            (record for record in records
             if isinstance(record, dict)
             and record.get("event") == "run_started"),
            None)
        boundary = run_started.get("seq", 0) if run_started else 0

    test_records = []
    for record in records:
        if not isinstance(record, dict):
            continue
        if record.get("event") != "tool_finished" \
                or record.get("tool") != "run_command":
            continue
        if record.get("command_kind") not in _TEST_COMMAND_KINDS:
            continue
        seq = record.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            continue
        if seq > boundary:
            test_records.append(record)
    last_test = test_records[-1] if test_records else None

    diff_captured = any(
        isinstance(record, dict)
        and record.get("event") == "diff_captured"
        and record.get("trigger") == "final_capture"
        and record.get("status") == "ok"
        for record in records
    )
    missing = []
    if claim:
        if last_test is None:
            missing.append("missing_test_pass")
        elif last_test.get("timed_out") is not False \
                or last_test.get("exit_code") != 0:
            missing.append("last_test_failed")
        if not diff_captured:
            missing.append("diff_not_captured")

    if not claim:
        result = "no_claim"
    elif missing:
        result = "unverified"
    else:
        result = "verified"
    return {
        "claim": bool(claim),
        "result": result,
        "missing_evidence": missing,
        "last_patch_dispatch_id": (last_patch.get("dispatch_id")
                                   if last_patch else None),
        "last_test_dispatch_id": (last_test.get("dispatch_id")
                                  if last_test else None),
        "last_test_exit_code": (last_test.get("exit_code")
                                if last_test else None),
        "diff_captured": bool(diff_captured),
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


# 网关拒绝/策略拒绝的稳定码：只要最后一次这类拒绝之后没有任何 status=ok
# 观察就收尾，任务不能假装正常完成（blocked_after_denial，退出码 3）。执行期
# 失败码（tool_error/patch_write_failed/timeout）既不算成功也不算策略拒绝，
# 不清除之前的拒绝标记；run_command 非零退出码仍是 status=ok，算成功观察。
_DENIAL_CODES = frozenset({
    "sandbox_denied", "invalid_arguments", "out_of_scope",
    "sensitive_file_denied", "command_not_allowed", "cwd_out_of_scope",
    "invalid_glob", "max_tool_calls", "approval_denied",
    "approval_unavailable", "approval_canceled", "approval_eof",
    "audit_unavailable",
})


def run_exec(model, task, root, sandbox, full_auto, *, approver=None,
             audit_factory=None, registry=None, limits=None,
             approval_unavailable_blocks=False):
    """执行一次任务循环：上下文装配 → 模型调用 → 串行工具派发 → 结束判定。

    `completed` 只表示模型给出了最终答复、最终 diff 已捕获且规则式 Verifier
    未判为 unverified；它不代表测试通过或任务目标已达成。异常只映射到稳定码，
    不把异常原文带进结果。
    `approval_unavailable_blocks` 只由非交互 `exec` 开启：审批不可用时直接
    终态 blocked/approval_unavailable（3）；一次性命令保持为拒绝观察返回模型，
    等待审批期间不派发第二个调用、不扣预算、不消耗回合。
    """
    session_id = new_session_id()
    limits = limits or CodingLimits()
    warnings = []

    def add_warning(code):
        if code not in warnings:
            warnings.append(code)

    if audit_factory is None:
        inner_audit = CommandAudit(session_id)
    else:
        try:
            inner_audit = audit_factory(session_id)
        except AuditError:
            inner_audit = _UnavailableAudit()
            add_warning("audit_unavailable")
    # 在端口层包一层副本收集：既保留真实审计返回的 seq，又只把成功落盘/提交的
    # 事件交给 Verifier 当证据，审计写入失败的事件不会被误当作测试或补丁证据。
    audit = _AuditCapture(inner_audit)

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

    # 本次 run 的审计切片起点：Verifier 只能引用本次 run 的事件，不能把同一
    # 审计文件里更早会话/更早 run 的测试通过记录当作当前证据。
    audit_start = len(audit.records)
    transition("run", sm, "running", "start", 0)
    emit({
        "event": "run_started",
        "sandbox": sandbox,
        "full_auto": bool(full_auto),
        "max_turns": limits.max_turns,
        "max_tool_calls": limits.max_tool_calls,
    })

    # 会话开始前的基线：只保存状态清单、摘要与按文件内容哈希，不保存完整
    # 基线 diff 全文。基线采集失败不阻断模型循环（例如仓库临时不可读），
    # 结束时仍会尝试最终捕获并按要求以 diff_unavailable 收尾。
    try:
        baseline = diff_module.capture_baseline(root, sandbox)
    except Exception:
        baseline = _empty_baseline()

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
    denied_since_success = False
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
                # 回合/工具预算，退出码 2。Run 终态统一在最终 diff 捕获与
                # Verifier 之后迁移，避免先进入终态再被新的结果覆盖。
                transition("step", step_sm, "stopped", projection.code, step_no)
                status, reason, exit_code = "stopped", projection.code, 2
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
                break
            tool_requests, message = _normalize_decision(decision)
            if tool_requests:
                if last_turn:
                    transition("step", step_sm, "stopped", "max_turns", step_no)
                    status, reason, exit_code = "stopped", "max_turns", 2
                    break
                budget_stop = False
                approval_stop = None
                tool_records = []
                for call in tool_requests:
                    gateway.turn = step_no
                    request = ToolRequest(tool=call.tool,
                                          arguments=call.arguments,
                                          call_id=call.call_id)
                    # 串行逐个过完整网关：任一调用被拒只返回它自己的观察，
                    # 继续同轮后续调用；只有预算耗尽/审批 EOF/exec 审批不可用
                    # 等终止码才跳出停止。
                    observation = gateway.dispatch(request)
                    tool_records.append({
                        "tool": call.tool,
                        "arguments": copy.deepcopy(call.arguments),
                        "call_id": call.call_id,
                        "observation": copy.deepcopy(observation),
                    })
                    code = observation.get("code")
                    if observation.get("status") == "ok":
                        denied_since_success = False
                    elif code in _DENIAL_CODES:
                        denied_since_success = True
                    if code == "max_tool_calls":
                        # 预算耗尽：停止，不再调用后续模型或工具。
                        budget_stop = True
                        break
                    if code == "approval_eof":
                        # 等待审批时输入流结束：不执行该调用、不扣预算，
                        # 直接停止（退出码 2），不能把它当成普通拒绝继续。
                        approval_stop = ("stopped", "approval_eof", 2)
                        break
                    if code == "approval_unavailable" \
                            and approval_unavailable_blocks:
                        # 非交互 exec 无审批路径：直接阻断（退出码 3）。
                        approval_stop = ("blocked", "approval_unavailable", 3)
                        break
                if tool_records:
                    # 同一回合的全部工具调用/观察作为完整交互组进入历史，
                    # 后续预算丢弃时整组保留或整组丢弃，不拆半组。
                    history.append({"turn": step_no,
                                    "tool_calls": tool_records})
                if approval_stop is not None:
                    stop_status, stop_reason, stop_code = approval_stop
                    transition("step", step_sm, stop_status, stop_reason,
                               step_no)
                    status, reason, exit_code = stop_status, stop_reason, stop_code
                    break
                if budget_stop:
                    transition("step", step_sm, "stopped", "max_tool_calls",
                               step_no)
                    status, reason, exit_code = "stopped", "max_tool_calls", 2
                    break
                transition("step", step_sm, "completed", "done", step_no)
                continue
            if not isinstance(message, str) or not message.strip():
                transition("step", step_sm, "failed", "invalid_decision", step_no)
                status, reason, exit_code = "failed", "invalid_decision", 1
                break
            final_message = message
            transition("step", step_sm, "completed", "done", step_no)
            if denied_since_success:
                # 模型收尾前最后一次拒绝之后没有任何 status=ok 观察：任务以
                # blocked_after_denial 结束（退出码 3），保留答复供核对。
                status = "blocked"
                reason = "blocked_after_denial"
                exit_code = 3
            else:
                status, reason, exit_code = "completed", "completed", 0
            break
    except Exception:
        if current_step_sm is not None \
                and current_step_sm.state not in TERMINAL_STATES:
            try:
                transition("step", current_step_sm, "failed", "internal_error",
                           step_no)
            except StateTransitionError:
                pass
        status, reason, exit_code = "failed", "internal_error", 1
        final_message = ""

    # 最终 diff 只读捕获：不审批、不经网关、不扣工具调用预算，但必须记账本
    # 内部事件与审计事件。捕获失败时不得沿用 completed，统一停止为
    # stopped/diff_unavailable（2），已发生的写入不回滚，供用户核对部分生效。
    capture_ok = True
    try:
        captured_diff = diff_module.capture_final(root, baseline, sandbox)
    except Exception:
        capture_ok = False
        captured_diff = empty_diff()
    if capture_ok:
        session_diff = captured_diff["session"]
        diff_hash = hashlib.sha256(
            str(session_diff.get("diff", "")).encode("utf-8")).hexdigest()
        ledger.record(turn=0, dispatch_id=None, tool="internal_diff",
                      decision="capture", stage="final_capture", code="ok",
                      executed=False, charge=0)
        emit({
            "event": "diff_captured",
            "trigger": "final_capture",
            "status": "ok",
            "files_changed": len(session_diff.get("files") or []),
            "diff_hash": diff_hash,
            "truncated": bool(captured_diff.get("truncated")),
            "omitted_sensitive": int(
                session_diff.get("omitted_sensitive", 0)),
        })
    else:
        ledger.record(turn=0, dispatch_id=None, tool="internal_diff",
                      decision="capture", stage="final_capture",
                      code="diff_unavailable", executed=False, charge=0)
        emit({
            "event": "diff_captured",
            "trigger": "final_capture",
            "status": "error",
            "code": "diff_unavailable",
            "files_changed": 0,
            "diff_hash": None,
            "truncated": False,
            "omitted_sensitive": 0,
        })
        status, reason, exit_code = "stopped", "diff_unavailable", 2

    # 规则式 Verifier：在最终 diff 捕获之后、run_finished 之前运行，不调用
    # 模型。证据边界取本次 run 最后一次成功 apply_patch 的审计 seq；若没有
    # 成功补丁则以 run_started 为界，防止引用补丁前或本次运行之前的历史测试。
    # 只认白名单测试类 run_command 的最后一条结果；git status 等只读命令退出 0
    # 不算测试证据。缺少证据或最后测试失败时不得 completed，统一
    # stopped/unverified（2）并保留缺失证据稳定码；diff 捕获失败优先保持
    # diff_unavailable，不被 verifier 覆盖。每次判断都写 verifier_result 审计。
    run_records = audit.records[audit_start:]
    verifier = _verify_evidence(final_message, run_records)
    emit({
        "event": "verifier_result",
        "claim": bool(verifier["claim"]),
        "result": verifier["result"],
        "missing_evidence": list(verifier["missing_evidence"]),
        "last_patch_dispatch_id": verifier["last_patch_dispatch_id"],
        "last_test_dispatch_id": verifier["last_test_dispatch_id"],
        "last_test_exit_code": verifier["last_test_exit_code"],
        "diff_captured": bool(verifier["diff_captured"]),
    })
    if capture_ok and status == "completed" \
            and verifier["result"] == "unverified":
        status, reason, exit_code = "stopped", "unverified", 2

    for code in gateway.warnings:
        add_warning(code)
    if sm.state not in TERMINAL_STATES:
        try:
            transition("run", sm, status,
                       "done" if status == "completed" else reason, 0)
        except StateTransitionError:
            pass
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
        diff=captured_diff,
        ledger=ledger.view(),
        warnings=tuple(warnings),
        verifier=verifier,
        root=root,
    )
