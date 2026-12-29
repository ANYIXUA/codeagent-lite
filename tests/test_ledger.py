import unittest
from dataclasses import FrozenInstanceError

from codeagent_lite.ledger import Ledger


class Events(unittest.TestCase):
    def test_transitions_and_snapshot(self):
        ledger = Ledger()
        def add(stage):
            ledger.append(1, 1, "read_snippet", "allow", stage, "ok")

        with self.assertRaises(ValueError):
            add("succeeded")
        add("executing")
        snapshot = ledger.view()
        with self.assertRaises(ValueError):
            add("executing")
        with self.assertRaises(ValueError):
            ledger.append(1, 1, "mark_reviewed", "ask", "succeeded", "ok")
        add("succeeded")
        with self.assertRaises(ValueError):
            add("failed")
        self.assertEqual(len(snapshot), 1)
        with self.assertRaises(FrozenInstanceError):
            snapshot[0].executed = False
        self.assertIsInstance(snapshot, tuple)
        self.assertEqual([(e.seq, e.call_id, e.executed) for e in ledger.view()],
                         [(1, 1, True), (2, 1, True)])
        self.assertEqual(Ledger().view(), ())

    def test_denied_and_redaction(self):
        ledger = Ledger()
        ledger.append(1, 1, "PRIVATE", "deny", "denied", "unknown_tool")
        self.assertNotIn("PRIVATE", repr(ledger.view()))
        self.assertTrue(ledger.view())
        self.assertFalse(ledger.view()[0].executed)
        self.assertEqual(ledger.view()[0].tool, "unknown")
        for field in ("decide", "stage", "code"):
            item = dict(decide="deny", stage="denied", code="policy_denied")
            item[field] = "PRIVATE"
            with self.assertRaises(ValueError):
                ledger.append(2, 2, "read_snippet", **item)
        self.assertNotIn("PRIVATE", repr(ledger.view()))
