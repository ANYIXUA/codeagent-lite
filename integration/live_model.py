"""Explicit, potentially billable, single-turn model probe."""
from codeagent_lite.__main__ import live_model
from codeagent_lite.providers import OfflineSearch
from codeagent_lite.context import ContextBuilder
from codeagent_lite.contracts import Call, InvalidDecision, Limits, decision
from codeagent_lite.demo import SNIPPET, sample
from codeagent_lite.gateway import ToolPolicyGateway
from codeagent_lite.tools import Memory, definitions


def main():
    try:
        model = live_model()
    except ValueError:
        print("invalid_config")
        return 1
    task, limits = sample(False), Limits()
    gateway = ToolPolicyGateway(task, limits, definitions(Memory(SNIPPET), OfflineSearch()))
    view = ContextBuilder().build(task, task.constraints, (), gateway.catalog(), limits)
    try:
        action = decision(model.decide(view.input))
    except InvalidDecision:
        print("invalid_decision")
        return 1
    except Exception:
        print("model_error")
        return 1
    if isinstance(action, Call) and gateway.dispatch(action, 1).code != "ok":
        print("invalid_decision")
        return 1
    print("valid decision")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
