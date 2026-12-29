from dataclasses import replace
from types import MappingProxyType

from .contracts import Observation, Pending
from .ledger import Ledger


class ToolPolicyGateway:
    def __init__(self, task, limits, tools):
        self._task = task
        self._limits = limits
        self._tools = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError("invalid_config")
            self._tools[tool.name] = tool
        search = self._tools.get("web_search")
        self._ledger = Ledger(search.source, search.limit) if search else Ledger()
        self._read = False
        self._pending = None
        self._started = False

    def start(self, task, limits):
        if self._started or self.view() or task != self._task or limits != self._limits:
            return False
        self._started = True
        return True

    def catalog(self):
        return tuple((t.name, t.field, t.description) for t in self._tools.values()
                     if t.name == "read_snippet"
                     or (t.name == "mark_reviewed" and self._task.review)
                     or (t.name == "web_search" and self._task.search))

    def view(self):
        return self._ledger.view()

    def _check(self, call, turn):
        if self._pending is not None:
            return "policy_denied"
        if turn >= self._limits.max_turns:
            return "max_turns"
        if type(call.name) is not str or call.name not in self._tools:
            return "unknown_tool"
        tool = self._tools[call.name]
        if not isinstance(call.args, MappingProxyType) or set(call.args) != {tool.field}:
            return "invalid_arguments"
        value = call.args[tool.field]
        if type(value) is not str or not value.strip():
            return "invalid_arguments"
        try:
            size = len(value.encode())
        except UnicodeError:
            return "invalid_arguments"
        if call.name == "web_search":
            if not self._task.search or tool.policy != "allow":
                return "policy_denied"
            if tool.source == "bocha" and self._ledger.used >= tool.limit:
                return "search_budget_exceeded"
            return None
        if not 1 <= size <= 64:
            return "invalid_arguments"
        if value != self._task.path:
            return "out_of_scope"
        if call.name == "read_snippet" and tool.policy == "allow":
            return None
        if (call.name == "mark_reviewed" and tool.policy == "ask" and self._read
                and self._task.review and not self._task.read_only and tool.available()):
            return None
        return "policy_denied"

    def dispatch(self, call, turn):
        cid = self._ledger.next_id
        reason = self._check(call, turn)
        if reason:
            self._ledger.append(turn, cid, call.name, "deny", "denied", reason)
            return Observation(reason, call_id=cid)
        if self._tools[call.name].policy == "ask":
            self._pending = Pending(call, cid, turn)
            self._ledger.append(turn, cid, call.name, "ask", "waiting", "pending")
            return self._pending
        return self._execute(call, turn, cid)

    def resolve(self, reply):
        pending, self._pending = self._pending, None
        if pending is None:
            return Observation("invalid_confirmation")
        call, turn, cid = pending.call, pending.turn, pending.call_id
        stage, reason = "canceled", "invalid_confirmation"
        if reply.pending is pending:
            if reply.code == "approved":
                reason = self._check(call, turn)
                if not reason:
                    return self._execute(call, turn, cid)
                stage = "denied"
            elif reply.code in ("confirmation_declined", "confirmation_unavailable"):
                reason = reply.code
        self._ledger.append(turn, cid, call.name, "ask", stage, reason)
        return Observation(reason, call_id=cid)

    def _execute(self, call, turn, cid):
        tool = self._tools[call.name]
        code = "approved" if tool.policy == "ask" else "ok"
        self._ledger.append(turn, cid, call.name, tool.policy, "executing", code)
        try:
            result = tool.handler(call.args[tool.field])
        except Exception:
            self._ledger.append(turn, cid, call.name, tool.policy, "failed", "tool_error")
            return Observation("tool_error", call_id=cid)
        self._ledger.append(turn, cid, call.name, tool.policy, "succeeded", "ok")
        if call.name == "read_snippet":
            self._read = True
        return replace(result, call_id=cid)
