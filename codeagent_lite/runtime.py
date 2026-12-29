from .context import ContextBuilder
from .contracts import InvalidDecision, Finish, Group, Limits, ModelProvider, Pending, RunResult, Task, decision


class AgentRuntime:
    def __init__(self, model: ModelProvider, gateway, confirm, verify):
        self.model = model
        self.gateway = gateway
        self.confirm = confirm
        self.verify = verify

    def run(self, task: Task, limits: Limits) -> RunResult:
        if not self.gateway.start(task, limits):
            return RunResult("failed", "invalid_config", 0, ())
        groups = []
        dropped = []
        turns = 0
        builder = ContextBuilder()

        def end(status, reason, conclusion=None):
            return RunResult(status, reason, turns, self.gateway.view(), conclusion, tuple(dropped))

        while True:
            try:
                projection = builder.build(task, task.constraints, groups,
                                           self.gateway.catalog(), limits)
            except ValueError as error:
                if str(error) in ("constraint_budget_exceeded", "context_budget_exceeded"):
                    return end("stopped", str(error))
                return end("failed", "invalid_config")
            dropped.append(projection.dropped)
            turns += 1
            try:
                raw = self.model.decide(projection.input)
            except InvalidDecision:
                return end("failed", "invalid_decision")
            except Exception:
                return end("failed", "model_error")
            try:
                action = decision(raw)
            except ValueError:
                return end("failed", "invalid_decision")
            if isinstance(action, Finish):
                if self.verify(task, groups, action):
                    return end("completed", "verified", action.includes_three)
                return end("stopped", "unverified")

            result = self.gateway.dispatch(action, turns)
            if isinstance(result, Pending):
                result = self.gateway.resolve(self.confirm.ask(result))
            if result.code != "ok":
                status = {"tool_error": "failed", "max_turns": "stopped"}
                return end(status.get(result.code, "blocked"), result.code)
            groups.append(Group(action, result))
