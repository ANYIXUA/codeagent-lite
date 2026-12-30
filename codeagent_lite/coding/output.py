"""002 输出层：`exec --json` 单对象输出与人读输出。

`--json` 的 stdout 必须是恰好一个 UTF-8 JSON 对象加单个换行：机器调用方按整段
stdout 解析，混入日志、ANSI 或进度会直接破坏解析；账本视图只保留安全字段，
避免原始参数、文件正文、确认输入或异常原文进入输出。
"""

import json

VERSION = 1
SAFE_LEDGER_FIELDS = (
    "seq", "turn", "dispatch_id", "tool", "decision", "stage",
    "code", "executed", "charge", "used", "limit",
)


def _safe_ledger(events):
    # 只按白名单拷贝安全字段：即使调用方传入含原始参数/密钥的事件，
    # 也不会出现在 JSON 或人读输出中。
    return [{key: event[key] for key in SAFE_LEDGER_FIELDS if key in event}
            for event in events]


def json_object(result):
    # `exec --json` 顶层只暴露 `repo_root`（与会话头字段同名），不再重复输出
    # `root`；模型上下文里的 `root` 与此处输出无关。
    root = getattr(result, "root", "") or ""
    return {
        "version": VERSION,
        "session_id": result.session_id,
        "repo_root": root,
        "status": result.status,
        "reason": result.reason,
        "exit_code": result.exit_code,
        "full_auto": bool(result.full_auto),
        "final_message": result.final_message,
        "diff": result.diff,
        "ledger": _safe_ledger(result.ledger),
        "warnings": list(getattr(result, "warnings", ()) or ()),
        "verifier": getattr(result, "verifier", None),
    }


def render_json(result):
    # 只输出一个 JSON 对象加单个换行，不附加时间、日志或 ANSI。
    return json.dumps(json_object(result), ensure_ascii=False) + "\n"


# 缺失证据稳定码到人读说明的固定映射；说明文字只描述缺少什么证据，不使用
# 表示成功的字样，避免被误读为任务已完成或目标已达成。
_MISSING_EVIDENCE_TEXT = {
    "missing_test_pass": "最后一次成功补丁之后没有找到通过的测试类命令记录。",
    "last_test_failed": "最后一次测试类命令未正常通过（退出码非零或超时）。",
    "diff_not_captured": "最终 diff 未能成功捕获，无法核对本次改动。",
}


def _render_session_diff(session, lines):
    lines.append("== 本次会话改动 ==")
    files = session.get("files") or []
    if not files:
        lines.append("(无)")
    for entry in files:
        if not isinstance(entry, dict):
            continue
        path = entry.get("path", "")
        kind = entry.get("kind", "")
        note = entry.get("note") or ""
        header = f"- {kind} {path}" if kind else f"- {path}"
        if entry.get("binary"):
            header += " [binary]"
        if note:
            header += f" ({note})"
        lines.append(header)
        diff_text = entry.get("diff")
        if isinstance(diff_text, str) and diff_text:
            lines.extend(diff_text.rstrip("\n").splitlines())
    if session.get("truncated"):
        lines.append("session diff truncated: true")
    omitted = int(session.get("omitted_sensitive") or 0)
    if omitted:
        lines.append(f"omitted_sensitive: {omitted}")


def _render_baseline_diff(baseline, lines):
    lines.append("== 会话开始前已存在的改动 ==")
    statuses = baseline.get("status") or []
    if not statuses:
        lines.append("(无)")
    for entry in statuses:
        if not isinstance(entry, dict):
            continue
        path = entry.get("path", "")
        status = entry.get("status", "")
        line = f"- {status} {path}"
        if entry.get("binary"):
            line += " [binary]"
        lines.append(line)
    summary = baseline.get("summary")
    if isinstance(summary, dict):
        lines.append(
            "baseline summary: files_changed={} added={} removed={} "
            "truncated={} omitted_sensitive={} digest={}".format(
                summary.get("files_changed", 0),
                summary.get("added", 0),
                summary.get("removed", 0),
                bool(summary.get("truncated")),
                summary.get("omitted_sensitive", 0),
                summary.get("digest", ""),
            ))
    if baseline.get("truncated"):
        lines.append("baseline truncated: true")


def _render_verifier(verifier, lines):
    if not isinstance(verifier, dict):
        return
    result = verifier.get("result", "no_claim")
    lines.append(f"verifier: {result}")
    missing = verifier.get("missing_evidence") or []
    if missing:
        lines.append("missing_evidence: " + ", ".join(
            str(code) for code in missing))
        for code in missing:
            explanation = _MISSING_EVIDENCE_TEXT.get(
                code, "缺少必要的验证证据。")
            lines.append(f"- {code}: {explanation}")


def render_human(result):
    lines = []
    if result.full_auto:
        # `--full-auto` 必须显著标记，避免用户误以为写文件/执行命令仍需逐次确认；
        # 该标记只来自本次运行结果，不是可继承的持久设置。
        lines.append("full_auto=true")
    if result.final_message:
        lines.append(result.final_message)
    diff = result.diff if isinstance(result.diff, dict) else {}
    session = diff.get("session") if isinstance(diff.get("session"), dict) else {}
    baseline = diff.get("baseline") if isinstance(diff.get("baseline"), dict) else {}
    _render_session_diff(session, lines)
    _render_baseline_diff(baseline, lines)
    _render_verifier(getattr(result, "verifier", None), lines)
    if result.status != "completed":
        lines.append(f"{result.status} {result.reason}")
    return "\n".join(lines) + "\n"


def exit_code(result):
    return result.exit_code
