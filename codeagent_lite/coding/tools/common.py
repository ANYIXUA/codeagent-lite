"""002 工具公共层：统一观察信封、32 KiB 截断与超限摘要/归档入口。

为什么 32 KiB 上限包含信封：进入模型上下文和会话文件的是整个观察 JSON（含
status/code/data 包装）；如果只限制载荷字节，信封本身会把序列化结果顶过上限，
上下文预算与归档阈值就不可预测。因此统一按 `json_bytes(observation)` 判断，
超过时先截断载荷并标记 truncated，保证序列化结果（含信封）不超过 32 KiB。

为什么超 32 KiB 用结构化摘要而非截断原文（REQ-22）：截断原文会丢失错误行与
结尾关键信息；摘要保留 status/code、计数、首尾行与错误行，并把脱敏原文归档
到会话 results 目录，模型可据 dispatch_id 让用户用 audit --result 分页查看，
同时不新增第七个工具。

为什么截断在字符边界进行：Python 字符串按字符切片后经 json.dumps 序列化，
天然不会拆开 UTF-8 多字节字符，避免产生非法 UTF-8 或解码错误。
"""

import copy
import json

OBSERVATION_LIMIT = 32 * 1024


class ToolError(Exception):
    """工具处理器抛出的稳定错误码（不含异常原文）。"""

    def __init__(self, code="tool_error"):
        super().__init__(code)
        self.code = code


def json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def byte_size(obj):
    return len(json_bytes(obj))


def envelope_ok(data=None):
    return {"status": "ok", "code": "ok", "data": data if data is not None else {}}


def envelope_error(code, data=None):
    return {"status": "error", "code": code,
            "data": data if data is not None else {}}


def fit_observation(observation, limit=OBSERVATION_LIMIT):
    """把观察截断到序列化后 ≤ limit 字节（含信封），并标记 truncated=true。"""
    if byte_size(observation) <= limit:
        return observation
    result = copy.deepcopy(observation)
    data = result.get("data")
    if not isinstance(data, dict):
        data = {}
        result["data"] = data
    data["truncated"] = True

    def size():
        return byte_size(result)

    # 先按列表尾部裁剪（条目/匹配/文件列表），再按最大字符串裁剪。
    for key in ("matches", "entries", "files", "files_changed"):
        items = data.get(key)
        if isinstance(items, list) and items and size() > limit:
            lo, hi = 0, len(items)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                data[key] = items[:mid]
                if size() <= limit:
                    lo = mid
                else:
                    hi = mid - 1
            data[key] = items[:lo]

    while size() > limit:
        candidates = [(len(value), key) for key, value in data.items()
                      if isinstance(value, str) and value]
        if not candidates:
            for key in list(data):
                if key in ("truncated", "status", "code", "archive", "marker",
                           "total_bytes", "total_lines"):
                    continue
                del data[key]
                if size() <= limit:
                    break
            if size() > limit:
                result = {
                    "status": result.get("status", "error"),
                    "code": result.get("code", "tool_error"),
                    "data": {"truncated": True},
                }
            break
        candidates.sort(reverse=True)
        _, key = candidates[0]
        text = data[key]
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            data[key] = text[:mid]
            if size() <= limit:
                lo = mid
            else:
                hi = mid - 1
        data[key] = text[:lo]
    return result


def finalize_observation(observation, dispatch_id, session_id):
    """工具观察进入网关/上下文前的统一出口：≤32 KiB 原样返回，超限则摘要+归档。"""
    if byte_size(observation) <= OBSERVATION_LIMIT:
        return observation
    from ..context import summarize_and_archive
    return summarize_and_archive(observation, dispatch_id, session_id)
