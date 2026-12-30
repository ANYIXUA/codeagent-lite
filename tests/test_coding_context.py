import json
import unittest

from codeagent_lite.coding.context import (
    SYSTEM_CONSTRAINTS,
    ContextAssembler,
    ContextStop,
    Projection,
)
from codeagent_lite.coding.tools import TOOL_NAMES


def _catalog():
    return [
        {
            "name": name,
            "description": f"description for {name}",
            "parameters": {"type": "object", "properties": {}},
        }
        for name in TOOL_NAMES
    ]


def _state(**overrides):
    state = {
        "task": "修复失败测试并解释原因",
        "root": "/tmp/example-repo",
        "sandbox": "workspace-write",
        "full_auto": False,
        "catalog": _catalog(),
        "history": [],
        "remaining": {"turns": 29, "tool_calls": 59},
        "last_turn": False,
    }
    state.update(overrides)
    return state


def _stable_bytes(value):
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":")).encode("utf-8"))


def _group(turn, marker, calls=2, pad=500):
    tool_calls = []
    for index in range(calls):
        tool_calls.append({
            "tool": "read_file",
            "arguments": {"path": f"{marker.lower()}-{index}.txt"},
            "call_id": f"call_{turn}_{index}",
            "observation": {
                "status": "ok",
                "code": "ok",
                "data": {
                    "marker": f"{marker}-{index}",
                    "content": (marker + "x") * pad,
                },
            },
        })
    return {"turn": turn, "tool_calls": tool_calls}


class ContextAssembly(unittest.TestCase):
    def build(self, state, budget=10 * 1024 * 1024):
        return ContextAssembler(budget).build(state)

    def test_hard_constraints_never_truncated_and_present(self):
        state = _state(
            task="修复失败测试：保留完整任务原文 🚀 中文",
            root="/tmp/real-repo-root",
            sandbox="read-only",
            history=[_group(i, f"GROUP{i}") for i in range(1, 5)],
        )
        # Use a budget that forces some old history to be dropped but leaves the
        # hard constraints untouched.
        full = self.build(state)
        self.assertIsInstance(full, Projection)
        budget = max(full.bytes // 2, full.bytes - 600)
        result = ContextAssembler(budget).build(state)
        self.assertIsInstance(result, Projection)
        context = result.context
        self.assertEqual(context["task"], state["task"])
        self.assertEqual(context["root"], state["root"])
        self.assertEqual(context["sandbox"], "read-only")
        self.assertEqual(context["system"], SYSTEM_CONSTRAINTS)
        self.assertIn("policy boundary", context["system"].lower())
        self.assertIn("not an os sandbox", context["system"].lower())
        self.assertEqual([entry["name"] for entry in context["catalog"]],
                         list(TOOL_NAMES))
        self.assertEqual(context["agents_md"], "")

    def test_oldest_groups_dropped_but_latest_complete_tool_interaction_kept(self):
        groups = [_group(i, f"GROUP{i}") for i in range(1, 5)]
        state = _state(history=groups)
        full = self.build(state)
        self.assertIsInstance(full, Projection)
        only_latest_state = _state(history=[groups[-1]])
        latest_only = self.build(only_latest_state)
        self.assertIsInstance(latest_only, Projection)
        # This budget is smaller than every group's size so some oldest groups
        # must be dropped, while the latest groups still fit.
        budget = latest_only.bytes + 50
        result = ContextAssembler(budget).build(state)
        self.assertIsInstance(result, Projection)
        self.assertGreater(result.dropped, 0)
        self.assertLess(result.dropped, len(groups))
        self.assertEqual(result.context["dropped_groups"], result.dropped)
        self.assertEqual(result.context["history"], groups[result.dropped:])
        self.assertEqual(result.context["history"][-1], groups[-1])
        self.assertNotIn("GROUP1-0", json.dumps(result.context,
                                               ensure_ascii=False))
        self.assertIn("GROUP4-1", json.dumps(result.context, ensure_ascii=False))
        self.assertEqual(result.bytes, _stable_bytes(result.context))

    def test_stops_when_hard_constraints_or_latest_interaction_do_not_fit(self):
        state = _state()
        base = self.build(state)
        self.assertIsInstance(base, Projection)
        self.assertEqual(base.bytes, _stable_bytes(base.context))

        stopped = ContextAssembler(base.bytes - 1).build(state)
        self.assertIsInstance(stopped, ContextStop)
        self.assertEqual(stopped.code, "context_budget_exceeded")
        self.assertGreater(stopped.required_bytes, stopped.limit)

        exact = ContextAssembler(base.bytes).build(state)
        self.assertIsInstance(exact, Projection)

        latest = _group(1, "LATEST", calls=3, pad=900)
        older = _group(2, "OLD", calls=1, pad=200)
        latest_state = _state(history=[latest])
        latest_fit = self.build(latest_state)
        self.assertIsInstance(latest_fit, Projection)
        result = ContextAssembler(latest_fit.bytes - 1).build(
            _state(history=[older, latest]))
        self.assertIsInstance(result, ContextStop)
        self.assertEqual(result.code, "context_budget_exceeded")
        self.assertGreater(result.required_bytes, result.limit)

    def test_utf8_byte_measurement_and_stable_serialization(self):
        multibyte = "中文🚀é" * 40
        state = _state(
            task=f"任务：{multibyte}",
            history=[{
                "turn": 1,
                "tool_calls": [{
                    "tool": "read_file",
                    "arguments": {"path": "说明.txt"},
                    "observation": {
                        "status": "ok",
                        "code": "ok",
                        "data": {"content": multibyte},
                    },
                }],
            }],
        )
        first = self.build(state)
        second = self.build(state)
        self.assertIsInstance(first, Projection)
        self.assertIsInstance(second, Projection)
        serialized = json.dumps(first.context, ensure_ascii=False,
                                sort_keys=True, separators=(",", ":"))
        encoded = serialized.encode("utf-8")
        self.assertEqual(first.bytes, len(encoded))
        self.assertGreater(first.bytes, len(serialized))
        self.assertEqual(first.context, second.context)
        self.assertEqual(first.bytes, second.bytes)

        exact = ContextAssembler(first.bytes).build(state)
        self.assertIsInstance(exact, Projection)
        self.assertEqual(exact.bytes, first.bytes)
        one_short = ContextAssembler(first.bytes - 1).build(state)
        self.assertIsInstance(one_short, ContextStop)
        self.assertEqual(one_short.code, "context_budget_exceeded")

    def test_last_turn_catalog_is_empty(self):
        state = _state(last_turn=True)
        result = self.build(state)
        self.assertIsInstance(result, Projection)
        self.assertEqual(result.context["catalog"], [])

        normal = self.build(_state(last_turn=False))
        self.assertIsInstance(normal, Projection)
        self.assertEqual(
            [entry["name"] for entry in normal.context["catalog"]],
            list(TOOL_NAMES),
        )
        self.assertEqual(len(normal.context["catalog"]), 6)


if __name__ == "__main__":
    unittest.main()
