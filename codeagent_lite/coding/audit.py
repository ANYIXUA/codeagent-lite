"""002 独立审计日志：规范化序列化、哈希链、append-only 写入与链校验。

为什么独立文件：审计与会话 JSONL 职责不同——会话文件保存模型可见的历史与
代码/diff，而审计文件只保存安全事件，供篡改检测与证据核对；两者分开后，
即使会话内容变化也不会破坏审计链，且审计可以独立校验与只读查询。

为什么用哈希链 + 规范化序列化：本地文件可被本机用户改写或删除，普通日志无法
发现中间行被替换；把每条记录的 prev_hash 与按固定规则（键排序、无多余空白、
UTF-8、ensure_ascii=False）序列化的正文一起哈希，任何改动都会让后续链断裂，
并能定位首个断裂的 seq。规范化规则必须固定，否则跨进程/跨平台重算不一致。

为什么只写安全字段：审计用于事后核对，不需要也不应该保存原始参数、文件正文、
确认输入、密钥或异常原文；写入器按禁止键名递归剔除这些字段，避免调用方失误
把敏感内容落盘。这里不宣称能防本机管理员篡改。

为什么追加前做尾校验并 fail-closed：审计文件在会话中途被删除或改写时，如果
静默重建/继续追加，就失去了“先记录后执行”的保证；因此写入器每次追加前检查
文件存在与尾部哈希/长度，不一致即抛 AuditError，由网关把写操作/命令拒绝为
audit_unavailable，只读工具继续但警告。
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

GENESIS_PREV_HASH = "0" * 64

# 这些键名一律禁止进入审计记录：原始参数、文件正文、确认输入、密钥与异常原文。
_FORBIDDEN_KEYS = frozenset({
    "arguments", "raw_arguments", "raw_args", "args", "argv", "command", "cmd",
    "old_text", "new_text", "create_text", "content", "file_content", "body",
    "stdout", "stderr", "output", "diff", "text",
    "api_key", "apikey", "key", "token", "secret", "password", "credential",
    "confirmation", "confirmation_input", "input", "raw_input", "raw_confirmation",
    "exception", "exception_text", "traceback", "error_text",
    "prompt", "response", "request", "raw_prompt", "raw_response",
})

_CONTROL_KEYS = frozenset({
    "seq", "ts", "session_id", "run_id", "step", "dispatch_id", "event",
    "prev_hash", "event_hash",
})


class AuditError(Exception):
    """审计不可用/损坏的稳定错误（不携带异常原文）。"""

    def __init__(self, code="audit_unavailable"):
        super().__init__(code)
        self.code = code


def canonical_json(value):
    """规范化 JSON：对象键排序、数组保序、无多余空白、UTF-8、不转义非 ASCII。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_hex(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _sanitize(value):
    """递归剔除禁止键名；只保留可安全序列化的值。"""
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if str(key).lower() in _FORBIDDEN_KEYS:
                continue
            cleaned[key] = _sanitize(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    return value


@dataclass(frozen=True)
class VerifyResult:
    valid: bool
    broken_seq: object = None
    events_checked: int = 0


def verify_chain(records):
    """只读校验哈希链；返回首个断裂 seq，不修复文件。"""
    prev = GENESIS_PREV_HASH
    checked = 0
    for expected_seq, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            return VerifyResult(False, expected_seq, checked)
        seq = record.get("seq")
        if seq != expected_seq:
            return VerifyResult(False, seq if isinstance(seq, int) else expected_seq,
                                checked)
        if record.get("prev_hash") != prev:
            return VerifyResult(False, seq, checked)
        body = {k: v for k, v in record.items()
                if k not in ("prev_hash", "event_hash")}
        try:
            expected_hash = sha256_hex(prev + canonical_json(body))
        except (TypeError, ValueError):
            return VerifyResult(False, seq, checked)
        if record.get("event_hash") != expected_hash:
            return VerifyResult(False, seq, checked)
        prev = record["event_hash"]
        checked += 1
    return VerifyResult(True, None, checked)


def read_records(path):
    """读取审计文件全部记录；非 JSON 行按 audit_corrupt 处理，不修复。"""
    records = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        raise AuditError("audit_unavailable") from None
    except UnicodeDecodeError:
        raise AuditError("audit_corrupt") from None
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            raise AuditError("audit_corrupt") from None
        if not isinstance(record, dict):
            raise AuditError("audit_corrupt")
        records.append(record)
    return records


class AuditWriter:
    """唯一写审计文件的组件：会话开始建文件，每次追加前校验尾部状态。"""

    def __init__(self, path, session_id, run_id=1):
        self.path = Path(path)
        self.session_id = session_id
        self.run_id = run_id
        self._seq = 0
        self._last_hash = GENESIS_PREV_HASH
        self._size = 0
        parent = self.path.parent
        try:
            parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(parent, 0o700)
            except OSError:
                pass
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_APPEND
            fd = os.open(str(self.path), flags, 0o600)
            os.close(fd)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        except OSError:
            raise AuditError() from None

    def _check_tail(self):
        """确认文件仍存在且尾部与上次写入一致；不一致视为审计降级。"""
        try:
            stat = os.stat(self.path)
        except OSError:
            raise AuditError() from None
        if stat.st_size != self._size:
            raise AuditError()
        if self._seq == 0:
            if stat.st_size != 0:
                raise AuditError()
            return
        try:
            text = self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            raise AuditError() from None
        lines = [line for line in text.splitlines() if line.strip()]
        if not lines:
            raise AuditError()
        try:
            last = json.loads(lines[-1])
        except ValueError:
            raise AuditError() from None
        if (not isinstance(last, dict) or last.get("seq") != self._seq
                or last.get("event_hash") != self._last_hash):
            raise AuditError()

    def append(self, event):
        if not isinstance(event, dict):
            raise AuditError()
        name = event.get("event")
        if not isinstance(name, str) or not name:
            raise AuditError()
        self._check_tail()
        record = {
            "seq": self._seq + 1,
            "ts": _utc_now(),
            "session_id": self.session_id,
            "run_id": event.get("run_id", self.run_id),
            "step": event.get("step", 0),
            "event": name,
        }
        if event.get("dispatch_id") is not None:
            record["dispatch_id"] = event["dispatch_id"]
        for key, value in event.items():
            if key in _CONTROL_KEYS:
                continue
            if str(key).lower() in _FORBIDDEN_KEYS:
                continue
            record[key] = _sanitize(value)
        body = dict(record)
        try:
            canonical_body = canonical_json(body)
        except (TypeError, ValueError):
            raise AuditError() from None
        prev = self._last_hash
        event_hash = sha256_hex(prev + canonical_body)
        record["prev_hash"] = prev
        record["event_hash"] = event_hash
        self._persist([record])
        return record

    def _persist(self, records):
        # 首次命令前一次性刷入已形成的链，保留原始时间、顺序和哈希。
        data = "".join(canonical_json(row) + "\n" for row in records).encode("utf-8")
        try:
            with open(self.path, "ab") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError:
            raise AuditError() from None
        self._seq = records[-1]["seq"]
        self._last_hash = records[-1]["event_hash"]
        self._size += len(data)


class MemoryAudit:
    """内存审计端口，与 AuditWriter 保持相同的 append(event) 接口。"""

    def __init__(self, session_id, run_id=1):
        self.session_id = session_id
        self.run_id = run_id
        self.records = []
        self._seq = 0
        self._last_hash = GENESIS_PREV_HASH

    def append(self, event):
        if not isinstance(event, dict):
            raise AuditError()
        name = event.get("event")
        if not isinstance(name, str) or not name:
            raise AuditError()
        record = {
            "seq": self._seq + 1,
            "ts": _utc_now(),
            "session_id": self.session_id,
            "run_id": event.get("run_id", self.run_id),
            "step": event.get("step", 0),
            "event": name,
        }
        if event.get("dispatch_id") is not None:
            record["dispatch_id"] = event["dispatch_id"]
        for key, value in event.items():
            if key in _CONTROL_KEYS:
                continue
            if str(key).lower() in _FORBIDDEN_KEYS:
                continue
            record[key] = _sanitize(value)
        body = dict(record)
        prev = self._last_hash
        event_hash = sha256_hex(prev + canonical_json(body))
        record["prev_hash"] = prev
        record["event_hash"] = event_hash
        self._seq += 1
        self._last_hash = event_hash
        self.records.append(record)
        return record


class CommandAudit:
    """没有会话文件时仍须保证命令执行意图先落盘，不能只靠内存回执。"""

    def __init__(self, session_id):
        self._port = MemoryAudit(session_id)
        self._failed = False

    def append(self, event):
        if self._failed:
            raise AuditError()
        # 延续无命令任务和审批不可用时不创建会话目录的行为。白名单/沙箱
        # 拒绝也要留痕；获准命令在预算和 tool_executing 之前切换为磁盘审计。
        command = event.get("tool") == "run_command"
        denied = event.get("stage") == "permission" and event.get("result") == "deny"
        try:
            if (isinstance(self._port, MemoryAudit) and command
                    and (denied or event.get("stage") == "execute")):
                sid = self._port.session_id
                path = Path.home() / ".codeagent-lite" / "audit" / (sid + ".jsonl")
                writer = AuditWriter(path, sid)
                if self._port.records:
                    writer._persist(self._port.records)
                self._port = writer
            return self._port.append(event)
        except (AuditError, OSError, RuntimeError):
            # 失败后不能重建或退回内存，否则后续命令可能越过审计降级。
            self._failed = True
            raise AuditError() from None
