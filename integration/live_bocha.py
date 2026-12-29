"""Explicit, potentially billable, one-request Bocha smoke test."""
from dataclasses import replace
import sys

from codeagent_lite.__main__ import bocha, display
from codeagent_lite.contracts import Call, Limits
from codeagent_lite.demo import SNIPPET, sample, verifier
from codeagent_lite.gateway import ToolPolicyGateway
from codeagent_lite.runtime import AgentRuntime
from codeagent_lite.tools import Memory, definitions


class SearchTwice:
    def decide(self, input):
        return Call("web_search", {"query": "Python unittest documentation"})


def main():
    try:
        search = bocha(1)
    except ValueError:
        print("invalid_config")
        return 1
    task = replace(sample(False), goal="Search twice to check the local budget", search=True)
    # The probe checks the second dispatch even when a full result exceeds demo size.
    limits = Limits(max_bytes=sys.maxsize)
    gateway = ToolPolicyGateway(task, limits, definitions(Memory(SNIPPET), search))
    result = AgentRuntime(SearchTwice(), gateway, None, verifier(False)).run(task, limits)
    display(result, sys.stdout)
    return int(result.reason != "search_budget_exceeded" or result.events[-1].used != 1
               or [e.stage for e in result.events] != ["executing", "succeeded", "denied"])


if __name__ == "__main__":
    raise SystemExit(main())
