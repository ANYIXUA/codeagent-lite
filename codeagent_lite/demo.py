import json

from .contracts import Call, Constraint, Finish, Task


SNIPPET = "return n < 3"
EXPECTED = False


def sample(review):
    goal = ("When n = 3, does the condition you read from demo/limit.py evaluate to true? "
            "Do not check whether the source text contains the character '3'.")
    scope = Constraint("scope", "scope", "demo/limit.py", "Only access demo/limit.py")
    if review:
        return Task(goal + " Read it and mark it reviewed before finishing.", (scope,), review=True)
    return Task(goal, (scope, Constraint("ro", "read_only", True, "Read only")))


class SimulatedModel:
    def decide(self, input):
        data = json.loads(input)
        path = next(c["value"] for c in data["constraints"] if c["kind"] == "scope")
        observations = {g["request"]["name"]: g["result"]["data"] for g in data["groups"]}
        if "read_snippet" not in observations:
            return Call("read_snippet", {"path": path})
        if ("mark_reviewed" in {name for name, *_ in data["catalog"]}
                and "mark_reviewed" not in observations):
            return Call("mark_reviewed", {"path": path})
        return Finish("return n <= 3" in observations["read_snippet"].splitlines())


def verifier(expected):
    def verified(task, groups, finish):
        facts = {g.call.name for g in groups if g.result.code == "ok"
                 and g.call.args.get("path") == task.path}
        return (finish.includes_three is expected and "read_snippet" in facts
                and (not task.review or "mark_reviewed" in facts))

    return verified
