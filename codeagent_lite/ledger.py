from dataclasses import dataclass


@dataclass(frozen=True)
class Event:
    seq: int
    turn: int
    call_id: int
    tool: str
    decision: str
    stage: str
    executed: bool
    code: str
    source: str
    charge: int
    used: int
    limit: int


_FIRST = {"allow": "executing", "deny": "denied", "ask": "waiting"}
_NEXT = {"waiting": ("executing", "canceled", "denied"),
         "executing": ("succeeded", "failed")}
_CODES = {"ok", "pending", "approved", "tool_error", "max_turns", "unknown_tool",
          "invalid_arguments", "out_of_scope", "policy_denied", "confirmation_declined",
          "confirmation_unavailable", "invalid_confirmation", "search_budget_exceeded"}


class Ledger:
    def __init__(self, source="offline", limit=0):
        if source not in ("offline", "bocha") or type(limit) is not int or limit < 0:
            raise ValueError("invalid_config")
        self.source = source
        self.limit = limit
        self.used = 0
        self._events = []
        self._last = {}

    @property
    def next_id(self):
        return len(self._last) + 1

    def append(self, turn, call_id, tool, decide, stage, code):
        if (type(turn) is not int or turn < 1 or type(call_id) is not int
                or code not in _CODES or decide not in _FIRST):
            raise ValueError("invalid_event")
        if tool not in ("read_snippet", "mark_reviewed", "web_search"):
            tool = "unknown"
        prev = self._last.get(call_id)
        if prev is None:
            if call_id != self.next_id or stage != _FIRST[decide]:
                raise ValueError("invalid_transition")
        elif ((prev.turn, prev.tool, prev.decision) != (turn, tool, decide)
              or stage not in _NEXT.get(prev.stage, ())):
            raise ValueError("invalid_transition")
        source = self.source if tool == "web_search" else ""
        charge = int(source == "bocha" and stage == "executing")
        self.used += charge
        event = Event(len(self._events) + 1, turn, call_id, tool, decide, stage,
                      stage in ("executing", "succeeded", "failed"), code,
                      source, charge, self.used, self.limit)
        self._events.append(event)
        self._last[call_id] = event

    def view(self):
        return tuple(self._events)
