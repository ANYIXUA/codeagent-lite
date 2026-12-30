"""002 工具网关：六阶段固定管线、派发/语义幂等、预算预检与审计 fail-closed。

为什么阶段顺序固定为 权限 → Schema → 幂等 → 预算预检 → 审批 → 执行扣费：
权限阶段先挡掉沙箱不允许的工具和越界/敏感/非白名单参数，避免把明显非法的
请求继续送进后面的审批与执行；Schema 在权限预检之后把形态不完整的参数统一
拒绝为 invalid_arguments；幂等阶段在预算与审批之前短路重复派发与重复补丁，
避免重复调用再消耗审批交互和预算；预算预检必须在审批之前，否则用户为一个
注定因预算耗尽而无法执行的调用做了无意义的确认；审批通过后才进入执行并扣费。
任一阶段拒绝都立即返回，不进入后续阶段、不调用处理器、不扣工具调用预算。

为什么拒绝/取消/审批不可用/幂等重放不扣预算：这些路径都没有调用处理器、没有
产生副作用；若也扣费，拒绝和重放会挤占正常任务的预算，与“拒绝不扣预算”的
安全语义相反。扣费只在进入执行阶段、即将调用处理器时发生一次，即使随后超时
或失败也不退还（见 ledger.py）。

为什么 dispatch_id 只由 ledger 分配、model_call_id 不作幂等依据：dispatch_id
是会话内唯一且单调递增的派发编号，只有 ledger 能保证跨恢复后的唯一性；模型
给出的 call_id 只是关联字段，兼容服务每轮都复用 call_0，若拿它做幂等键会把
第二轮的新调用误判成重放，跳过审批与执行。幂等表按 (session_id, dispatch_id)
记录终态观察，同一派发重复提交直接返回已记录的终态观察，不再审批/执行/扣费；
恢复时遇到无终态结果的记录只能标记未知，不自动重放。

为什么幂等阶段先查 (session_id, dispatch_id) 再查语义键：前者解决同一次派发被
重复提交，后者解决同会话内等价参数（如重复 apply_patch）再次提交；apply_patch
命中语义键时直接返回已有回执观察（replayed=true、原文件哈希与 receipt_dispatch_id），
不重复审批/执行/扣费；run_command 只记回执不拦截（改代码后重跑测试是合法行为）；
只读工具不建回执；失败补丁不建回执，允许修正后重试。

为什么 tool_executing 先落盘、tool_finished 后落盘：只有先成功写入“开始执行”
记录，崩溃后才能据此把该 dispatch_id 标记为结果未知而不是静默重放；执行结束后
再写耗时、退出码、变更文件数、观察字节数等结果摘要。审计写入失败、审计文件
被删除或尾校验失败时进入降级：apply_patch/run_command 一律 fail-closed 返回
audit_unavailable（不调用处理器、不扣预算），四个只读工具可继续但必须带
audit_unavailable 警告，不能静默通过。

为什么处理器引用只存网关内部：模型和运行时只能看到工具目录与结构化观察；处理器
引用只在网关执行阶段按名字取出，运行时/模型拿不到，避免提示注入绕过网关直接
读写文件或执行命令。
"""

import copy
from dataclasses import dataclass
import time

from . import policy
from .approval import (
    ApprovalPolicy,
    approval_event,
    build_approval_request,
    scope_for_tool,
)
from .audit import AuditError, canonical_json, sha256_hex
from .ledger import Ledger
from .tools.command import finalize_command
from .tools import (
    ToolError,
    envelope_error,
    envelope_ok,
    finalize_observation,
    json_bytes,
    validate_arguments,
)

STAGES = ("permission", "schema", "idempotency", "budget_precheck", "approval",
          "execute")
WRITE_TOOLS = ("apply_patch", "run_command")


@dataclass(frozen=True)
class ToolRequest:
    """模型发出的单次工具请求；call_id 只作为 model_call_id 关联记录。"""

    tool: str
    arguments: dict
    call_id: str = ""


def command_kind(arguments):
    """run_command 的短摘要：可执行文件 + 子命令，不含完整 argv 正文。"""
    if not isinstance(arguments, dict):
        return ""
    command = arguments.get("command")
    args = arguments.get("args")
    if not isinstance(command, str):
        return ""
    # pytest 没有固定子命令，首个参数可能就是私有测试路径。
    if command == "pytest":
        return command
    parts = [command]
    if isinstance(args, list) and args and isinstance(args[0], str):
        parts.append(args[0])
        if command == "python" and len(args) > 1 and isinstance(args[1], str):
            parts.append(args[1])
    return " ".join(parts)


def _target_summary(tool, arguments):
    """目标摘要：路径列表或命令短名，截断到安全长度，不含参数正文。"""
    if not isinstance(arguments, dict):
        return ""
    if tool == "apply_patch":
        edits = arguments.get("edits")
        paths = []
        if isinstance(edits, list):
            for item in edits:
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    paths.append(item["path"])
        text = ",".join(paths)
    elif tool == "run_command":
        text = command_kind(arguments)
    else:
        path = arguments.get("path")
        text = path if isinstance(path, str) else "."
    return text[:200]


def _args_hash(arguments):
    return sha256_hex(canonical_json(arguments))


def _int_or_none(value):
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _bool_or_none(value):
    return value if isinstance(value, bool) else None


class CodingGateway:
    """固定六阶段管线的唯一工具执行入口。"""

    def __init__(self, session_id, ledger, registry, root, sandbox,
                 full_auto=False, approver=None, audit=None, state_hook=None,
                 run_id=1, approval_policy=None):
        self.session_id = session_id
        self.ledger = ledger
        self.registry = registry
        self.root = root
        self.sandbox = sandbox
        self.full_auto = bool(full_auto)
        self._approver = approver
        self._audit = audit
        self._state_hook = state_hook
        self.run_id = run_id
        self.turn = 0
        self.warnings = []
        self._audit_ok = True
        self._pending = None
        self._terminal = {}
        self._approval_policy = approval_policy or ApprovalPolicy(
            root=root, sandbox=sandbox, session_id=session_id)

    # --- 审计端口 ---

    def _degrade(self):
        self._audit_ok = False
        if "audit_unavailable" not in self.warnings:
            self.warnings.append("audit_unavailable")

    def _emit(self, event):
        """发一条审计事件；写入失败进入降级并返回 False（不抛异常给上层）。"""
        if self._audit is None:
            return True
        payload = dict(event)
        payload.setdefault("run_id", self.run_id)
        payload.setdefault("step", self.turn)
        try:
            self._audit.append(payload)
            return True
        except AuditError:
            self._degrade()
            return False

    def _decision(self, dispatch_id, tool, stage, result, code):
        self._emit({
            "event": "gateway_decision",
            "dispatch_id": dispatch_id,
            "tool": tool,
            "stage": stage,
            "result": result,
            "code": code,
        })

    # --- 对外接口 ---

    def catalog(self):
        return self.registry.catalog()

    def view(self):
        return self.ledger.view()

    def restore(self, events):
        self.ledger.restore(events)

    def dispatch(self, request, dispatch_id=None):
        """按固定六阶段处理一次工具请求，返回结构化观察（信封）。"""
        # 等待审批期间拒绝新的派发：审批未解决前不能执行第二个调用，也不消耗
        # 新的 dispatch_id；第二调用由运行时在审批结束后再提交。
        if self._pending is not None:
            return envelope_error("approval_pending")
        if not isinstance(request, ToolRequest):
            return envelope_error("invalid_arguments")
        tool = request.tool
        arguments = request.arguments if isinstance(request.arguments, dict) else {}

        if dispatch_id is None:
            dispatch_id = self.ledger.allocate_dispatch()
        else:
            if hasattr(self.ledger, "observe_dispatch"):
                self.ledger.observe_dispatch(dispatch_id)

        # 1) 权限阶段：工具级矩阵判定 + 形态可读参数的路径/敏感/命令预检。
        # --full-auto 只在本运行把 ask 提升为 allow，不改变 sandbox 档位；
        # 提升后仍继续做下面的路径/敏感/命令白名单预检，read-only 仍为 deny，
        # 因此这次显式预授权不会越过只读档、敏感文件、写边界或白名单。
        perm = policy.permission(tool, self.sandbox, self.full_auto)
        if perm == "deny":
            self._decision(dispatch_id, tool, "permission", "deny", "sandbox_denied")
            return self._finish_denied(dispatch_id, tool, "permission",
                                       "sandbox_denied")
        code = policy.check_arguments(tool, arguments, self.root, self.sandbox)
        if code:
            self._decision(dispatch_id, tool, "permission", "deny", code)
            return self._finish_denied(dispatch_id, tool, "permission", code)
        self._decision(dispatch_id, tool, "permission", perm, "ok")

        # 2) Schema 阶段：严格拒绝额外字段/类型/范围。
        schema_code = validate_arguments(tool, arguments)
        if schema_code:
            self._decision(dispatch_id, tool, "schema", "deny", schema_code)
            return self._finish_denied(dispatch_id, tool, "schema", schema_code)
        self._decision(dispatch_id, tool, "schema", "allow", "ok")

        # 3) 幂等阶段：先查 (session_id, dispatch_id) 终态表，再查语义键回执。
        terminal_key = (self.session_id, dispatch_id)
        if terminal_key in self._terminal:
            self._decision(dispatch_id, tool, "idempotency", "hit",
                           "dispatch_replay")
            self.ledger.record(turn=self.turn, dispatch_id=dispatch_id, tool=tool,
                               decision="replay", stage="idempotency",
                               code="dispatch_replay", executed=False, charge=0)
            return copy.deepcopy(self._terminal[terminal_key])

        if tool == "apply_patch":
            receipt = self.ledger.receipt_for(tool, arguments)
            if receipt is not None:
                self._decision(dispatch_id, tool, "idempotency", "hit",
                               "semantic_receipt")
                self._emit_receipt(tool, dispatch_id, receipt, replayed=True)
                self.ledger.record(turn=self.turn, dispatch_id=dispatch_id,
                                   tool=tool, decision="replay",
                                   stage="idempotency", code="semantic_receipt",
                                   executed=False, charge=0)
                observation = envelope_ok({
                    "replayed": True,
                    "receipt_dispatch_id": receipt["dispatch_id"],
                    "files_changed": copy.deepcopy(receipt["files_changed"]),
                    "file_hashes": copy.deepcopy(receipt["file_hashes"]),
                })
                self._terminal[terminal_key] = observation
                return copy.deepcopy(observation)
        self._decision(dispatch_id, tool, "idempotency", "miss", "ok")

        # 4) 预算预检：必须在审批之前；预算不足直接拒绝，不询问审批。
        if self.ledger.tool_calls_used >= self.ledger.max_tool_calls:
            self._decision(dispatch_id, tool, "budget_precheck", "deny",
                           "max_tool_calls")
            return self._finish_denied(dispatch_id, tool, "budget_precheck",
                                       "max_tool_calls")
        self._decision(dispatch_id, tool, "budget_precheck", "allow", "ok")

        # 审计已降级时，写操作/命令在审批前 fail-closed，不浪费用户确认。
        if tool == "run_command" and self._audit is None:
            # 处理器已能启动真实进程，缺少审计端口也必须按写入失败处理。
            self._degrade()
        if tool in WRITE_TOOLS and not self._audit_ok:
            return self._finish_denied(dispatch_id, tool, "execute",
                                       "audit_unavailable")

        # 5) 审批阶段：只有权限矩阵给出 ask 的写操作/命令才进入。
        if perm == "ask":
            # 已有本会话授权直接放行，不再询问审批；作用域校验由 ApprovalPolicy
            # 按完整请求重验（工作区/敏感/精确命令参数），不扩大到授权范围外。
            if self._approval_policy.check(tool, arguments):
                self._decision(dispatch_id, tool, "approval", "allow",
                               "session_grant")
            else:
                choice = self._ask(dispatch_id, tool, arguments)
                if choice == "once":
                    self._emit(approval_event(dispatch_id, tool, "once"))
                    self._decision(dispatch_id, tool, "approval", "allow", "ok")
                elif choice == "session":
                    scope = self._approval_policy.grant(tool, arguments)
                    if scope is None:
                        scope = scope_for_tool(tool)
                    self._emit(approval_event(dispatch_id, tool, "session",
                                              scope=scope))
                    self._decision(dispatch_id, tool, "approval", "allow", "ok")
                else:
                    reason = {
                        "deny": "approval_denied",
                        "canceled": "approval_canceled",
                        "eof": "approval_eof",
                    }.get(choice, "approval_unavailable")
                    self._emit(approval_event(dispatch_id, tool, choice))
                    self._decision(dispatch_id, tool, "approval", "deny", reason)
                    return self._finish_denied(dispatch_id, tool, "approval",
                                               reason)

        # 6) 执行阶段：先写 tool_executing（落盘成功才调用处理器），执行后写
        #    tool_finished，再按需记副作用回执。
        return self._execute(dispatch_id, tool, arguments, terminal_key)

    # --- 内部阶段 ---

    def _ask(self, dispatch_id, tool, arguments):
        pending = build_approval_request(
            tool, arguments, self.sandbox, dispatch_id=dispatch_id).to_pending()
        pending["args_hash"] = _args_hash(arguments)
        pending["target_summary"] = pending.get("target_summary",
                                                _target_summary(tool, arguments))
        self._pending = pending
        if self._state_hook is not None:
            self._state_hook("waiting_approval", "approval_requested")
        try:
            if self._approver is None:
                return "unavailable"
            try:
                choice = self._approver.ask(pending)
            except Exception:
                # 审批端口异常一律视为不可用，不泄露异常原文。
                return "unavailable"
            if not isinstance(choice, str):
                return "unavailable"
            if choice in ("always", "run"):
                # 兼容旧审批桩的会话级返回值。
                return "session"
            if choice in ("once", "session", "deny", "unavailable", "eof",
                          "canceled"):
                return choice
            return "unavailable"
        finally:
            self._pending = None
            if self._state_hook is not None:
                self._state_hook("running", "approval_resolved")

    def _execute(self, dispatch_id, tool, arguments, terminal_key):
        self._decision(dispatch_id, tool, "execute", "allow", "ok")

        executing_event = {
            "event": "tool_executing",
            "dispatch_id": dispatch_id,
            "tool": tool,
            "args_hash": _args_hash(arguments),
            "target_summary": _target_summary(tool, arguments),
            "sandbox": self.sandbox,
        }
        # 串行预检已通过。先审计本次预计用量与执行意图，两条都成功后才扣费，
        # 否则预算事件写失败也可能让命令在审计降级下启动。
        self._emit({
            "event": "budget_charge",
            "dispatch_id": dispatch_id,
            "tool": tool,
            "used": self.ledger.tool_calls_used + 1,
            "limit": self.ledger.max_tool_calls,
        })
        if self._audit_ok:
            self._emit(executing_event)
        if tool in WRITE_TOOLS and not self._audit_ok:
            return self._finish_denied(dispatch_id, tool, "execute",
                                       "audit_unavailable")

        if not self.ledger.charge_execution(turn=self.turn,
                                            dispatch_id=dispatch_id, tool=tool):
            return self._finish_denied(dispatch_id, tool, "budget_precheck",
                                       "max_tool_calls")

        handler = self.registry.handler_for_gateway(tool)
        started = time.monotonic()
        if handler is None:
            observation = envelope_error("tool_error")
        else:
            try:
                observation = handler(copy.deepcopy(arguments))
            except ToolError as exc:
                # 处理器只允许用稳定码失败；异常原文不进入观察或审计。
                observation = envelope_error(exc.code)
            except Exception:
                # 非 ToolError 是处理器内部未预期异常，不得伪装成可恢复的
                # tool_error 观察；只记稳定失败事件后上抛，由运行时映射为
                # failed/internal_error（退出码 1），且不带异常原文。
                self.ledger.record(turn=self.turn, dispatch_id=dispatch_id,
                                   tool=tool, decision="error",
                                   stage="execute", code="internal_error",
                                   executed=True, charge=0)
                raise
        duration_ms = max(0, int(round((time.monotonic() - started) * 1000)))
        if not isinstance(observation, dict) or "status" not in observation:
            observation = envelope_error("tool_error")

        # 统一观察出口：≤32 KiB 原样，超限走摘要+归档（REQ-22）。
        finalize = finalize_command if tool == "run_command" else finalize_observation
        observation = finalize(observation, dispatch_id, self.session_id)
        data = observation.get("data")
        if not isinstance(data, dict):
            data = {}
        archived = isinstance(data.get("archive"), dict)
        exit_code = _int_or_none(data.get("exit_code"))
        timed_out = _bool_or_none(data.get("timed_out"))
        if timed_out is None and observation.get("code") == "timeout":
            timed_out = True
        files_changed = data.get("files_changed")
        files_changed_count = len(files_changed) if isinstance(files_changed, list) else 0
        observation_bytes = len(json_bytes(observation))

        # 观察的稳定状态/错误码（安全短字符串，不含正文）也记入 tool_finished，
        # 供规则式 Verifier 区分成功补丁与 patch_write_failed/tool_error：
        # 失败补丁不能重置证据边界，只有 status=ok 的 apply_patch 才算成功。
        obs_status = observation.get("status")
        obs_code = observation.get("code")
        self._emit({
            "event": "tool_finished",
            "dispatch_id": dispatch_id,
            "tool": tool,
            "status": obs_status if isinstance(obs_status, str) else None,
            "code": obs_code if isinstance(obs_code, str) else None,
            "duration_ms": int(duration_ms),
            "exit_code": exit_code,
            "timed_out": timed_out,
            "command_kind": command_kind(arguments) if tool == "run_command" else None,
            "files_changed": files_changed_count,
            "diff_hash": sha256_hex(canonical_json(observation)),
            "observation_bytes": int(observation_bytes),
            "archived": bool(archived),
        })

        # 副作用回执：仅 apply_patch 成功与 run_command 记录。
        if tool == "apply_patch" and observation.get("status") == "ok":
            receipt = self.ledger.store_receipt(
                tool="apply_patch", arguments=arguments,
                dispatch_id=dispatch_id,
                files_changed=data.get("files_changed"),
                file_hashes=data.get("file_hashes"))
            if receipt is not None:
                self._emit_receipt("apply_patch", dispatch_id, receipt,
                                   replayed=False)
        elif tool == "run_command":
            receipt = self.ledger.store_receipt(
                tool="run_command", arguments=arguments,
                dispatch_id=dispatch_id,
                exit_code=exit_code, timed_out=timed_out)
            if receipt is not None:
                self._emit_receipt("run_command", dispatch_id, receipt,
                                   replayed=False)

        self._terminal[terminal_key] = copy.deepcopy(observation)
        return observation

    def _emit_receipt(self, tool, dispatch_id, receipt, *, replayed):
        self._emit({
            "event": "side_effect_receipt",
            "dispatch_id": dispatch_id,
            "tool": tool,
            "semantic_key": receipt.get("semantic_key"),
            "receipt_dispatch_id": receipt.get("dispatch_id"),
            "files_changed": copy.deepcopy(receipt.get("files_changed") or []),
            "file_hashes": copy.deepcopy(receipt.get("file_hashes") or {}),
            "replayed": bool(replayed),
            "exit_code": receipt.get("exit_code"),
            "timed_out": receipt.get("timed_out"),
        })

    def _finish_denied(self, dispatch_id, tool, stage, code):
        self.ledger.record(turn=self.turn, dispatch_id=dispatch_id, tool=tool,
                           decision="deny", stage=stage, code=code,
                           executed=False, charge=0)
        observation = envelope_error(code)
        self._terminal[(self.session_id, dispatch_id)] = copy.deepcopy(observation)
        return observation
