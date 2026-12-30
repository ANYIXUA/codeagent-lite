import hashlib
import json
import unittest

from codeagent_lite.coding.ledger import Ledger, canonical_json, semantic_key


class DispatchAllocation(unittest.TestCase):
    def test_allocate_dispatch_id_is_monotonic_and_only_in_ledger(self):
        ledger = Ledger(max_tool_calls=5)
        ids = [ledger.allocate_dispatch() for _ in range(4)]
        self.assertEqual(ids, [1, 2, 3, 4])
        self.assertEqual(len(set(ids)), len(ids))
        # 新的账本从 1 开始；分配只发生在 ledger 内，外部不能回退或重置序号。
        self.assertEqual(Ledger(max_tool_calls=1).allocate_dispatch(), 1)
        self.assertEqual(ledger.allocate_dispatch(), 5)


class BudgetCharging(unittest.TestCase):
    def test_executing_charges_once_even_on_timeout_or_failure(self):
        ledger = Ledger(max_tool_calls=3)
        dispatch_id = ledger.allocate_dispatch()
        ledger.charge_execution(turn=1, dispatch_id=dispatch_id, tool="run_command")
        self.assertEqual(ledger.tool_calls_used, 1)
        # 同一 dispatch_id 重复扣费只生效一次。
        ledger.charge_execution(turn=1, dispatch_id=dispatch_id, tool="run_command")
        self.assertEqual(ledger.tool_calls_used, 1)
        # 执行后超时/失败只是记录结果，不再改变已扣预算。
        ledger.record(dispatch_id=dispatch_id, tool="run_command", decision="allow",
                      stage="execute", code="timeout", executed=True, charge=1, turn=1)
        self.assertEqual(ledger.tool_calls_used, 1)
        ledger.record(dispatch_id=dispatch_id, tool="run_command", decision="allow",
                      stage="execute", code="tool_error", executed=True, charge=1, turn=1)
        self.assertEqual(ledger.tool_calls_used, 1)
        self.assertEqual(ledger.view()[-1]["limit"], 3)

    def test_denied_canceled_unavailable_replay_do_not_charge(self):
        ledger = Ledger(max_tool_calls=3)
        cases = [
            ("deny", "permission", "sandbox_denied"),
            ("deny", "approval", "approval_denied"),
            ("canceled", "approval", "approval_canceled"),
            ("unavailable", "approval", "approval_unavailable"),
            ("replay", "idempotency", "dispatch_replay"),
            ("deny", "budget_precheck", "max_tool_calls"),
        ]
        for index, (decision, stage, code) in enumerate(cases, start=1):
            dispatch_id = ledger.allocate_dispatch()
            ledger.record(dispatch_id=dispatch_id, tool="apply_patch",
                          decision=decision, stage=stage, code=code,
                          executed=False, charge=0, turn=1)
        self.assertEqual(ledger.tool_calls_used, 0)
        self.assertEqual(len(ledger.view()), len(cases))
        for event in ledger.view():
            self.assertEqual(event["charge"], 0)
            self.assertFalse(event["executed"])
            self.assertEqual(event["used"], 0)


class SafeView(unittest.TestCase):
    def test_safe_view_excludes_raw_arguments_and_bodies(self):
        ledger = Ledger(max_tool_calls=4)
        ledger.record(
            dispatch_id=1, tool="apply_patch", decision="allow", stage="execute",
            code="ok", executed=True, charge=1, turn=1,
            arguments={"edits": [{"old_text": "SENTINEL_OLD",
                                  "new_text": "SENTINEL_NEW"}]},
            old_text="SENTINEL_OLD", new_text="SENTINEL_NEW",
            content="SENTINEL_FILE_BODY", confirmation_input="SENTINEL_CONFIRM",
            exception_text="SENTINEL_EXCEPTION", api_key="SENTINEL_KEY",
        )
        view = ledger.view()
        self.assertEqual(len(view), 1)
        serialized = json.dumps(view, ensure_ascii=False)
        for sentinel in ("SENTINEL_OLD", "SENTINEL_NEW", "SENTINEL_FILE_BODY",
                         "SENTINEL_CONFIRM", "SENTINEL_EXCEPTION", "SENTINEL_KEY"):
            self.assertNotIn(sentinel, serialized)
        allowed = {"seq", "turn", "dispatch_id", "tool", "decision", "stage",
                   "code", "executed", "charge", "used", "limit"}
        self.assertTrue(set(view[0]).issubset(allowed))


class Restore(unittest.TestCase):
    def test_restore_continues_after_max_dispatch_id(self):
        ledger = Ledger(max_tool_calls=5)
        ledger.restore([
            {"dispatch_id": 2, "used": 1, "charge": 1, "executed": True},
            {"dispatch_id": 5, "used": 3, "charge": 1, "executed": True},
            {"dispatch_id": 3, "used": 2, "charge": 1, "executed": True},
        ])
        self.assertEqual(ledger.allocate_dispatch(), 6)
        self.assertEqual(ledger.tool_calls_used, 3)
        empty = Ledger(max_tool_calls=5)
        empty.restore([])
        self.assertEqual(empty.allocate_dispatch(), 1)


class SemanticKey(unittest.TestCase):
    def test_semantic_key_is_session_tool_and_canonical_args_sha256(self):
        args_a = {"path": "a.txt", "edits": [{"path": "a.txt", "old_text": "x",
                                              "new_text": "y"}]}
        args_b = {"edits": [{"new_text": "y", "old_text": "x", "path": "a.txt"}],
                  "path": "a.txt"}
        expected = hashlib.sha256(canonical_json(args_a).encode("utf-8")).hexdigest()
        key = semantic_key("sess-1", "apply_patch", args_a)
        self.assertEqual(key, f"sess-1:apply_patch:{expected}")
        # 对象键重排不影响语义键。
        self.assertEqual(key, semantic_key("sess-1", "apply_patch", args_b))
        # 数组顺序不同则语义键不同。
        reordered_array = {"path": "a.txt",
                           "edits": [{"path": "a.txt", "old_text": "x", "new_text": "y"},
                                     {"path": "a.txt", "old_text": "y", "new_text": "x"}]}
        self.assertNotEqual(
            semantic_key("sess-1", "apply_patch", reordered_array),
            semantic_key("sess-1", "apply_patch",
                         {"path": "a.txt",
                          "edits": [{"path": "a.txt", "old_text": "x", "new_text": "y"}]}))
        # session / tool / 参数任一变化都改变语义键。
        self.assertNotEqual(key, semantic_key("sess-2", "apply_patch", args_a))
        self.assertNotEqual(key, semantic_key("sess-1", "run_command", args_a))
        self.assertNotEqual(key, semantic_key("sess-1", "apply_patch", {"path": "b.txt"}))
        # dispatch_id 不参与语义键。
        self.assertEqual(key, Ledger(session_id="sess-1").semantic_key("apply_patch", args_a))
        self.assertNotIn("dispatch", key)


if __name__ == "__main__":
    unittest.main()
