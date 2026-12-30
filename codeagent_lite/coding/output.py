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
    # `exec --json` 必须让机器调用方看到本次绑定的仓库根：`repo_root` 与
    # 会话头字段同名，`root` 与模型上下文中的根字段同名，两者都取
    # `git rev-parse --show-toplevel` 的自然结果，避免调用方猜测字段名。
    root = getattr(result, "root", "") or ""
    return {
        "version": VERSION,
        "session_id": result.session_id,
        "repo_root": root,
        "root": root,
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


def render_human(result):
    lines = []
    if result.full_auto:
        # `--full-auto` 必须显著标记，避免用户误以为写文件/执行命令仍需逐次确认。
        lines.append("full_auto=true")
    if result.final_message:
        lines.append(result.final_message)
    files = result.diff.get("session", {}).get("files", [])
    baseline = result.diff.get("baseline", {}).get("status", [])
    if not files and not baseline:
        lines.append("diff: none")
    else:
        # 两段 diff 的完整渲染在 S3 接入；这里只给出稳定占位。
        lines.append("diff: present")
    if result.status != "completed":
        lines.append(f"{result.status} {result.reason}")
    return "\n".join(lines) + "\n"


def exit_code(result):
    return result.exit_code
