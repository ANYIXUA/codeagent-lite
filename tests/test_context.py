import json
import unittest
from dataclasses import asdict

from codeagent_lite.context import ContextBuilder
from codeagent_lite.contracts import Call, Group, Limits, Observation, Task
from test_runtime import PATH, READ_ONLY, SCOPE


def encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


class Budget(unittest.TestCase):
    def setUp(self):
        self.task = Task('中文 "3"\\\n', (SCOPE, READ_ONLY))
        self.builder = ContextBuilder()
        self.catalog = (("read_snippet", "path", "Read"),)
        self.groups = tuple(Group(Call("read_snippet", {"path": PATH}),
                                  Observation("ok", body, i))
                            for i, body in enumerate(("a", "x" * 500, '中"\\'), 1))

    def build(self, size, constraints=(), groups=()):
        return self.builder.build(self.task, constraints, groups, self.catalog, Limits(5, size))

    def test_exact_and_short(self):
        for constraints, groups, reason in (
            ((), (), "context_budget_exceeded"),
            (self.task.constraints, (), "constraint_budget_exceeded"),
            (self.task.constraints, self.groups[-1:], "context_budget_exceeded"),
        ):
            with self.subTest(reason=reason, groups=len(groups)):
                view = self.build(4096, constraints, groups)
                self.assertIsNotNone(view)
                data = json.loads(view.input)
                self.assertEqual(data["goal"], self.task.goal)
                self.assertEqual(data["constraints"], list(map(asdict, constraints)))
                self.assertEqual(data["catalog"], [list(self.catalog[0])])
                self.assertIn("includes_three", data["system"])
                self.assertEqual(len(data["groups"]), len(groups))
                if groups:
                    self.assertEqual(data["groups"][0]["result"]["data"], '中"\\')
                raw = encode(data)
                self.assertEqual(raw, view.input.encode())
                self.assertEqual(view.size, len(raw))
                self.assertEqual(self.build(len(raw), constraints, groups), view)
                with self.assertRaisesRegex(ValueError, reason):
                    self.build(len(raw) - 1, constraints, groups)

    def test_drop_prefix_at_first_gap(self):
        original = repr(self.groups)
        args = (self.task.constraints, self.groups)
        full = self.build(4096, *args)
        self.assertIsNotNone(full)
        ids = lambda view: [g["result"]["call_id"] for g in json.loads(view.input)["groups"]]
        self.assertEqual(ids(full), [1, 2, 3])
        size = len(encode(json.loads(full.input))) - 400
        small = self.build(size, *args)
        self.assertEqual((ids(small), small.dropped), ([3], 2))
        self.assertEqual(self.build(size, *args), small)
        self.assertEqual(repr(self.groups), original)
