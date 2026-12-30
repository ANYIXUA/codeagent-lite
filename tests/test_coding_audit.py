from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from codeagent_lite.coding.audit import (
    GENESIS_PREV_HASH,
    AuditError,
    AuditWriter,
    canonical_json,
    verify_chain,
)


class AuditTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.path = self.tmp / "audit" / "sess-1.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def read_lines(self):
        return [line for line in self.path.read_text(encoding="utf-8").splitlines() if line]

    def read_records(self):
        return [json.loads(line) for line in self.read_lines()]


class RecordAndChain(AuditTestCase):
    def test_audit_record_fields_canonical_serialization_and_hash_chain(self):
        writer = AuditWriter(self.path, session_id="sess-1")
        writer.append({"event": "run_started", "step": 0, "run_id": 1})
        writer.append({"event": "gateway_decision", "step": 1, "run_id": 1,
                       "dispatch_id": 1, "stage": "permission", "result": "allow",
                       "code": "ok", "target_summary": "路径/中文"})
        writer.append({"event": "run_finished", "step": 1, "run_id": 1,
                       "status": "completed", "exit_code": 0})

        lines = self.read_lines()
        self.assertEqual(len(lines), 3)
        records = self.read_records()
        prev = GENESIS_PREV_HASH
        self.assertEqual(prev, "0" * 64)
        for expected_seq, record in enumerate(records, start=1):
            for key in ("seq", "ts", "session_id", "run_id", "step", "event",
                        "prev_hash", "event_hash"):
                self.assertIn(key, record)
            self.assertEqual(record["seq"], expected_seq)
            self.assertEqual(record["session_id"], "sess-1")
            self.assertEqual(record["prev_hash"], prev)
            # ts 必须是可解析的 UTC ISO-8601 时间戳。
            self.assertIsNotNone(datetime.fromisoformat(record["ts"].replace("Z", "+00:00")))
            body = {k: v for k, v in record.items()
                    if k not in ("prev_hash", "event_hash")}
            expected_hash = hashlib.sha256(
                (prev + canonical_json(body)).encode("utf-8")).hexdigest()
            self.assertEqual(record["event_hash"], expected_hash)
            prev = record["event_hash"]
        self.assertEqual(records[1]["dispatch_id"], 1)
        self.assertNotIn("dispatch_id", records[0])
        # 规范化序列化：键排序、无多余空白、UTF-8 原文（非 \u 转义）。
        self.assertIn("路径/中文", lines[1])
        self.assertNotIn("\\u", lines[1])
        self.assertIn('"event":"gateway_decision"', lines[1])
        self.assertNotIn(": ", lines[1])
        result = verify_chain(records)
        self.assertTrue(result.valid)
        self.assertIsNone(result.broken_seq)
        self.assertEqual(result.events_checked, 3)

    def test_audit_verify_function_detects_tampered_middle_line_and_reports_seq(self):
        writer = AuditWriter(self.path, session_id="sess-1")
        for i in range(4):
            writer.append({"event": "gateway_decision", "step": i, "run_id": 1,
                           "dispatch_id": i + 1, "stage": "schema",
                           "result": "allow", "code": "ok"})
        records = self.read_records()
        self.assertTrue(verify_chain(records).valid)

        # 修改中间一行（不改行数），链校验必须定位到该 seq 且不修复文件。
        tampered = [dict(r) for r in records]
        tampered[1]["code"] = "invalid_arguments"
        lines = self.read_lines()
        lines[1] = canonical_json(tampered[1])
        before = "\n".join(lines) + "\n"
        self.path.write_text(before, encoding="utf-8")

        result = verify_chain(tampered)
        self.assertFalse(result.valid)
        self.assertEqual(result.broken_seq, 2)
        self.assertEqual(result.events_checked, 1)
        # 校验只读：文件字节保持不变。
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

        # 删除一行会破坏 seq/prev_hash 链，报告首个断裂位置。
        deleted = [records[0], records[2], records[3]]
        broken = verify_chain(deleted)
        self.assertFalse(broken.valid)
        self.assertEqual(broken.broken_seq, 3)


class SafeFields(AuditTestCase):
    def test_audit_records_only_safe_fields_no_secrets_raw_args_content_or_exception(self):
        writer = AuditWriter(self.path, session_id="sess-1")
        writer.append({
            "event": "tool_executing", "step": 1, "run_id": 1, "dispatch_id": 1,
            "tool": "apply_patch",
            "args_hash": "a" * 64,
            "target_summary": "apply_patch 2 files",
            "sandbox": "workspace-write",
            # 以下全部是禁止写入的敏感字段，写入器必须剔除。
            "arguments": {"edits": [{"old_text": "SENTINEL_OLD",
                                     "new_text": "SENTINEL_NEW"}]},
            "old_text": "SENTINEL_OLD", "new_text": "SENTINEL_NEW",
            "create_text": "SENTINEL_CREATE", "content": "SENTINEL_CONTENT",
            "command": ["python", "SENTINEL_ARGV"], "args": ["SENTINEL_ARGV"],
            "api_key": "SENTINEL_KEY", "token": "SENTINEL_TOKEN",
            "password": "SENTINEL_PASSWORD", "secret": "SENTINEL_SECRET",
            "confirmation_input": "SENTINEL_CONFIRM", "input": "SENTINEL_CONFIRM",
            "exception": "SENTINEL_EXCEPTION", "traceback": "SENTINEL_TRACE",
            "stdout": "SENTINEL_STDOUT", "stderr": "SENTINEL_STDERR",
            "diff": "SENTINEL_DIFF",
        })
        writer.append({"event": "tool_finished", "step": 1, "run_id": 1,
                       "dispatch_id": 1, "tool": "apply_patch",
                       "duration_ms": 12, "exit_code": None, "timed_out": False,
                       "command_kind": None, "files_changed": 1, "diff_hash": "b" * 64,
                       "observation_bytes": 120, "archived": False,
                       "nested": {"arguments": "SENTINEL_NESTED"}})
        raw = self.path.read_text(encoding="utf-8")
        for sentinel in ("SENTINEL_OLD", "SENTINEL_NEW", "SENTINEL_CREATE",
                         "SENTINEL_CONTENT", "SENTINEL_ARGV", "SENTINEL_KEY",
                         "SENTINEL_TOKEN", "SENTINEL_PASSWORD", "SENTINEL_SECRET",
                         "SENTINEL_CONFIRM", "SENTINEL_EXCEPTION", "SENTINEL_TRACE",
                         "SENTINEL_STDOUT", "SENTINEL_STDERR", "SENTINEL_DIFF",
                         "SENTINEL_NESTED"):
            self.assertNotIn(sentinel, raw)
        records = self.read_records()
        first = records[0]
        self.assertEqual(first["args_hash"], "a" * 64)
        self.assertEqual(first["target_summary"], "apply_patch 2 files")
        self.assertEqual(first["tool"], "apply_patch")
        self.assertNotIn("arguments", first)
        self.assertNotIn("old_text", first)
        self.assertEqual(records[1]["duration_ms"], 12)
        self.assertIsInstance(records[1]["duration_ms"], int)
        self.assertTrue(verify_chain(records).valid)


class TailVerification(AuditTestCase):
    def test_writer_refuses_after_file_deleted_or_tail_tampered(self):
        writer = AuditWriter(self.path, session_id="sess-1")
        writer.append({"event": "run_started", "step": 0, "run_id": 1})
        self.path.unlink()
        with self.assertRaises(AuditError):
            writer.append({"event": "step_started", "step": 1, "run_id": 1})

        path2 = self.tmp / "audit" / "sess-2.jsonl"
        writer2 = AuditWriter(path2, session_id="sess-2")
        writer2.append({"event": "run_started", "step": 0, "run_id": 1})
        lines = path2.read_text(encoding="utf-8").splitlines()
        record = json.loads(lines[0])
        record["event"] = "tampered"
        path2.write_text(canonical_json(record) + "\n", encoding="utf-8")
        with self.assertRaises(AuditError):
            writer2.append({"event": "step_started", "step": 1, "run_id": 1})


if __name__ == "__main__":
    unittest.main()
