"""002 只读工具处理器：`list_files` 与 `read_file`。

为什么跳过敏感文件、`.git` 且不跟随符号链接：只读工具的输出会直接进入模型
上下文；敏感文件（`.env`、私钥、`.ssh` 等）与 `.git` 内部对象不应暴露给模型，
而符号链接（以及 Windows 目录联接）可能指向仓库外或敏感文件，跟随它等于绕过
路径校验。因此列目录只把链接标为 `symlink` 且不递归，读文件则在网关预检与
处理器内两次做真实路径校验。

为什么在处理器内也再截断到含信封 32 KiB：工具层观察最终会进入上下文与审计；
即使网关层还有统一的 32 KiB 截断/摘要出口，处理器自己先按内容字节与行数
截断（先到为准）并标记 `truncated`，可以避免把超大文件整段读进内存或输出。

为什么保留原始换行风格：`read_file` 返回的是仓库文件的真实文本片段，模型
可能据此生成补丁；把 CRLF 归一成 LF 会让模型看到的内容与磁盘不一致，导致
`old_text` 匹配失败或写入混合换行。因此按字节解码后直接按行保留 `\\r\\n`/`\\n`。
"""

import os

from .. import workspace
from ..workspace import WorkspaceError
from .common import envelope_error, envelope_ok, fit_observation

MAX_READ_BYTES = 32 * 1024
MAX_READ_LINES = 1000
MAX_FILE_BYTES = 1024 * 1024
BINARY_SNIFF_BYTES = 8192


def _validate(raw, root, sandbox):
    try:
        return workspace.validate_path(raw, root, sandbox), None
    except WorkspaceError as exc:
        return None, exc.code


def _is_link(entry):
    """识别符号链接与 Windows 目录联接（junction），都不跟随。"""
    try:
        if entry.is_symlink():
            return True
    except OSError:
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            return bool(isjunction(entry.path))
        except OSError:
            return True
    return False


def _collect(abs_dir, rel_dir, remaining_depth, entries):
    """按确定顺序收集目录条目；隐藏文件包含，敏感与 `.git` 跳过。"""
    try:
        with os.scandir(abs_dir) as iterator:
            items = sorted(iterator, key=lambda item: item.name)
    except OSError:
        return
    for entry in items:
        name = entry.name
        rel = name if rel_dir in ("", ".") else f"{rel_dir}/{name}"
        if name.casefold() == ".git" or workspace.is_sensitive(rel):
            continue
        if _is_link(entry):
            # 链接只作为 symlink 条目出现，不递归、不读取目标。
            entries.append({"path": rel, "type": "symlink"})
            continue
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            is_dir = False
        if is_dir:
            entries.append({"path": rel + "/", "type": "dir"})
            if remaining_depth > 1:
                _collect(entry.path, rel, remaining_depth - 1, entries)
        else:
            entries.append({"path": rel, "type": "file"})


def _truncate_bytes(text, limit):
    """按 UTF-8 字节上限截断字符串，不拆多字节字符。"""
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text
    return data[:limit].decode("utf-8", errors="ignore")


def _list_files_handler(root, sandbox):
    def handler(arguments):
        raw = arguments.get("path", ".")
        depth = arguments.get("depth", 1)
        limit = arguments.get("limit", 200)
        validated, code = _validate(raw, root, sandbox)
        if code:
            return envelope_error(code)
        abs_path = validated.abs_path
        if not os.path.exists(abs_path):
            return envelope_error("path_not_found")
        if not os.path.isdir(abs_path):
            return envelope_error("not_a_directory")
        entries = []
        _collect(abs_path, validated.rel_path, depth, entries)
        entries.sort(key=lambda item: item["path"])
        truncated = False
        if len(entries) > limit:
            entries = entries[:limit]
            truncated = True
        return fit_observation(envelope_ok({
            "entries": entries,
            "truncated": truncated,
        }))
    return handler


def _read_file_handler(root, sandbox):
    def handler(arguments):
        raw = arguments.get("path")
        validated, code = _validate(raw, root, sandbox)
        if code:
            return envelope_error(code)
        abs_path = validated.abs_path
        if not os.path.exists(abs_path):
            return envelope_error("file_not_found")
        if not os.path.isfile(abs_path):
            return envelope_error("not_a_file")
        try:
            size = os.path.getsize(abs_path)
        except OSError:
            return envelope_error("file_not_found")
        has_range = "start_line" in arguments or "end_line" in arguments
        # 大于 1 MiB 的文件默认拒绝，但允许显式指定小范围读取。
        if size > MAX_FILE_BYTES and not has_range:
            return envelope_error("file_too_large")
        try:
            with open(abs_path, "rb") as handle:
                head = handle.read(BINARY_SNIFF_BYTES)
                if workspace.is_binary(head):
                    return envelope_error("binary_file")
                payload = head + handle.read()
        except OSError:
            return envelope_error("tool_error")
        # 前 8192 字节判定为文本后，后续字节按 UTF-8 解码（非法字节替换，避免崩溃）。
        text = payload.decode("utf-8", errors="replace")
        lines = text.splitlines(keepends=True)
        total_lines = len(lines)
        if total_lines == 0:
            if has_range:
                return envelope_error("invalid_range")
            return fit_observation(envelope_ok({
                "path": validated.rel_path,
                "start_line": 1,
                "end_line": 0,
                "total_lines": 0,
                "content": "",
                "truncated": False,
            }))
        if has_range:
            start = arguments.get("start_line", 1)
            end = arguments.get("end_line", total_lines)
            if start < 1 or start > total_lines or end > total_lines or end < start:
                return envelope_error("invalid_range")
            content = "".join(lines[start - 1:end])
            truncated = False
            end_line = end
        else:
            start = 1
            selected = []
            used = 0
            truncated = False
            for line in lines:
                if len(selected) >= MAX_READ_LINES:
                    truncated = True
                    break
                encoded_len = len(line.encode("utf-8"))
                if used + encoded_len > MAX_READ_BYTES:
                    if not selected:
                        selected.append(_truncate_bytes(line, MAX_READ_BYTES))
                    truncated = True
                    break
                selected.append(line)
                used += encoded_len
            content = "".join(selected)
            end_line = start + len(selected) - 1 if selected else 0
        return fit_observation(envelope_ok({
            "path": validated.rel_path,
            "start_line": start,
            "end_line": end_line,
            "total_lines": total_lines,
            "content": content,
            "truncated": truncated,
        }))
    return handler


def build_read_handlers(root, sandbox):
    """构造只读文件工具处理器表；处理器引用只交给注册表/网关。"""
    root = os.fspath(root)
    return {
        "list_files": _list_files_handler(root, sandbox),
        "read_file": _read_file_handler(root, sandbox),
    }
