from dataclasses import dataclass
from typing import Callable

from .contracts import Observation, SearchProvider


@dataclass
class Memory:
    snippet: str
    marked: bool = False

    def read(self, path):
        self.snippet.encode("utf-8")
        return Observation("ok", self.snippet)

    def mark(self, path):
        self.marked = True
        return Observation("ok", "marked")


@dataclass(frozen=True)
class Tool:
    name: str
    field: str
    description: str
    policy: str | None
    handler: Callable[[str], Observation]
    source: str = ""
    limit: int = 0
    available: Callable[[], bool] = lambda: True


def definitions(memory, search: SearchProvider):
    return (
        Tool("read_snippet", "path", "Read the virtual snippet", "allow", memory.read),
        Tool("mark_reviewed", "path", "Mark in memory with approval", "ask",
             memory.mark, available=lambda: not memory.marked),
        Tool("web_search", "query", "Search for public information", "allow",
             search.search, search.source, search.limit),
    )
