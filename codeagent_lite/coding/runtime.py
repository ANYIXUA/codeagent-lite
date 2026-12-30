"""002 最小运行时骨架。

S1 只实现 mock 单轮最终答复；工具调用循环、网关、账本、会话与 diff 捕获在后续切片接入。
"""

from dataclasses import dataclass
import secrets
import time


@dataclass(frozen=True)
class TaskResult:
    status: str
    reason: str
    exit_code: int
    final_message: str
    full_auto: bool
    session_id: str
    diff: dict
    ledger: list


def empty_diff():
    """空的最终 diff 结构：本次会话改动与会话开始前基线两段均为空。"""
    return {
        "session": {
            "files": [],
            "truncated": False,
            "omitted_sensitive": 0,
        },
        "baseline": {
            "status": [],
            "summary": {
                "files_changed": 0,
                "added": 0,
                "removed": 0,
                "truncated": False,
                "omitted_sensitive": 0,
            },
            "diff": "",
            "truncated": False,
        },
        "truncated": False,
    }


def new_session_id():
    """时间前缀 + 随机安全串，保证安全字符集且不含路径分隔符或 `..`。"""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return stamp + "-" + secrets.token_hex(4)


def failed_result(reason, full_auto):
    return TaskResult(
        status="failed",
        reason=reason,
        exit_code=1,
        final_message="",
        full_auto=bool(full_auto),
        session_id=new_session_id(),
        diff=empty_diff(),
        ledger=[],
    )


def run_exec(model, task, root, sandbox, full_auto):
    """执行单轮 mock 任务。

    这里 `completed` 只表示模型给出了最终答复、且必要的 diff 已捕获（本切片为空 diff），
    不代表测试通过或任务目标已达成；异常只映射到稳定码，不把异常原文带进结果。
    """
    session_id = new_session_id()
    try:
        message = model.decide(task)
    except Exception:
        return failed_result("internal_error", full_auto)
    if not isinstance(message, str) or not message.strip():
        return TaskResult(
            status="failed",
            reason="invalid_decision",
            exit_code=1,
            final_message="",
            full_auto=bool(full_auto),
            session_id=session_id,
            diff=empty_diff(),
            ledger=[],
        )
    return TaskResult(
        status="completed",
        reason="completed",
        exit_code=0,
        final_message=message,
        full_auto=bool(full_auto),
        session_id=session_id,
        diff=empty_diff(),
        ledger=[],
    )
