from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol


@dataclass(frozen=True)
class Limits:
    max_turns: int = 4
    max_bytes: int = 4096

    def __post_init__(self):
        for n in (self.max_turns, self.max_bytes):
            if type(n) is not int or n < 1:
                raise ValueError("invalid_config")


@dataclass(frozen=True)
class Constraint:
    id: str
    kind: str
    value: str | bool
    text: str


@dataclass(frozen=True)
class Task:
    goal: str
    constraints: tuple[Constraint, ...]
    review: bool = False
    search: bool = False

    def __post_init__(self):
        if (not isinstance(self.goal, str) or not self.goal.strip()
                or type(self.review) is not bool or type(self.search) is not bool
                or not isinstance(self.constraints, tuple)):
            raise ValueError("invalid_config")
        kinds, ids = set(), set()
        for c in self.constraints:
            if (not isinstance(c, Constraint)
                    or not all(isinstance(s, str) and s.strip() for s in (c.id, c.kind, c.text))
                    or c.id in ids or c.kind in kinds
                    or c.kind not in ("scope", "read_only")
                    or (c.kind == "scope" and c.value != "demo/limit.py")
                    or (c.kind == "read_only" and type(c.value) is not bool)):
                raise ValueError("invalid_config")
            kinds.add(c.kind)
            ids.add(c.id)
        if "scope" not in kinds or (self.review and self.read_only):
            raise ValueError("invalid_config")

    @property
    def path(self):
        return next(c.value for c in self.constraints if c.kind == "scope")

    @property
    def read_only(self):
        return any(c.kind == "read_only" and c.value for c in self.constraints)


@dataclass(frozen=True)
class Call:
    name: object
    args: object

    def __post_init__(self):
        if type(self.args) in (dict, MappingProxyType):
            object.__setattr__(self, "args", MappingProxyType(dict(self.args)))


@dataclass(frozen=True)
class Finish:
    includes_three: bool


def decision(value: object) -> Call | Finish:
    if type(value) is Call or (type(value) is Finish and type(value.includes_three) is bool):
        return value
    raise ValueError("invalid_decision")


@dataclass(frozen=True)
class Observation:
    code: str
    data: str | tuple = ""
    call_id: int = 0


@dataclass(frozen=True)
class Group:
    call: Call
    result: Observation


class ModelProvider(Protocol):
    def decide(self, input: str) -> Call | Finish: ...


@dataclass(frozen=True)
class Page:
    title: str
    url: str
    summary: str


class SearchProvider(Protocol):
    source: str
    limit: int

    def search(self, query: str) -> Observation: ...


@dataclass(frozen=True, eq=False)
class Pending:
    call: Call
    call_id: int
    turn: int


@dataclass(frozen=True)
class Reply:
    pending: Pending
    code: str


@dataclass(frozen=True)
class RunResult:
    status: str
    reason: str
    turns: int
    events: tuple
    conclusion: bool | None = None
    dropped: tuple[int, ...] = ()


class InvalidDecision(ValueError):
    """The model returned a response outside the supported protocol."""
