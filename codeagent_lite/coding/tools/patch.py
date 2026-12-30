"""002 `apply_patch` 处理器：虚拟副本全量校验后逐文件原子替换。

为什么先全量校验再写入：一批 `edits` 是一个语义整体；如果边校验边写，
后面某项冲突时前面文件已经被改动，模型和用户无法从失败观察判断残留状态，
还会破坏“任一项失败零写入”的验收条件。因此先在内存虚拟副本上按数组顺序
应用全部编辑，确认全部通过后才进入写入阶段。

为什么按数组顺序在虚拟副本上应用：后一项编辑必须看到前一项的结果（例如
先更新 A→B 再把 B→C，或先 create 再 update 同一文件）；如果每项都读取磁盘
原始内容，后一项会看不到前一项的修改而误报冲突。

为什么逐文件原子替换：每个文件先在同目录写临时文件、flush/fsync 后
`os.replace` 覆盖目标，避免进程中断留下半截文件；每个文件独立替换，中途
失败不回滚也不重试——写操作结果不确定时自动重试可能重复应用，自动回滚
可能与并发修改冲突；观察提示模型用只读 `git_diff` 核对部分生效情况。

为什么 `danger-full-access` 仍不能写工作区外：该档位只解除读与命令的路径
边界，写操作始终限定在当前 Git 工作区内，否则一次补丁就能改写仓库外的
任意文件，破坏“工作区修改只经 apply_patch 发生”的可审计边界；敏感文件和
`.git` 在所有档位都拒绝。

为什么只支持 update/create：删除、重命名、改权限会让副作用难以在观察与
回执中精确表达，也超出结构化文本补丁的最小范围；二进制补丁无法用
`old_text/new_text` 文本语义安全表达。这些意图统一按 `invalid_patch` /
`binary_file` 拒绝，不静默忽略。
"""

import hashlib
import os
import subprocess
import tempfile

from .. import workspace
from ..workspace import WorkspaceError
from .common import envelope_error, envelope_ok

MAX_EDITS = 100
MAX_TEXT_BYTES = 256 * 1024
BINARY_SNIFF_BYTES = 8192


def _valid_path_text(value):
    if not isinstance(value, str) or not value:
        return False
    try:
        if len(value.encode("utf-8")) > 4096:
            return False
    except UnicodeEncodeError:
        return False
    return True


def _check_arguments(arguments):
    """处理器内的防御性 Schema 复核；网关闭已先校验，这里防止绕过入口。"""
    if not isinstance(arguments, dict) or set(arguments) != {"edits"}:
        return "invalid_arguments"
    edits = arguments["edits"]
    if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_EDITS:
        return "invalid_arguments"
    total = 0
    for item in edits:
        if not isinstance(item, dict):
            return "invalid_arguments"
        keys = set(item)
        if keys == {"path", "old_text", "new_text"}:
            if not _valid_path_text(item["path"]):
                return "invalid_arguments"
            if not isinstance(item["old_text"], str) or not item["old_text"]:
                return "invalid_arguments"
            if not isinstance(item["new_text"], str):
                return "invalid_arguments"
            try:
                total += len(item["old_text"].encode("utf-8"))
                total += len(item["new_text"].encode("utf-8"))
            except UnicodeEncodeError:
                return "invalid_arguments"
        elif keys == {"path", "create_text"}:
            if not _valid_path_text(item["path"]):
                return "invalid_arguments"
            if not isinstance(item["create_text"], str):
                return "invalid_arguments"
            try:
                total += len(item["create_text"].encode("utf-8"))
            except UnicodeEncodeError:
                return "invalid_arguments"
        else:
            return "invalid_arguments"
    if total > MAX_TEXT_BYTES:
        return "invalid_arguments"
    return None


def atomic_replace(abs_path, data, *, create=False):
    """同目录临时文件写完整内容后原子替换目标。

    新建文件在替换前再确认目标仍不存在，避免覆盖并发出现的目标；任何
    失败都清理临时文件后向上抛出，由处理器映射为稳定错误码。
    """
    directory = os.path.dirname(abs_path) or "."
    fd, temp_path = tempfile.mkstemp(prefix=".codeagent-tmp-", dir=directory)
    try:
        try:
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            if fd != -1:
                try:
                    os.close(fd)
                except OSError:
                    pass
        if create and os.path.lexists(abs_path):
            raise FileExistsError(abs_path)
        os.replace(temp_path, abs_path)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                os.remove(temp_path)
            except OSError:
                pass


def _encode_text(text):
    try:
        return text.encode("utf-8"), None
    except UnicodeEncodeError:
        return None, "invalid_arguments"


def _apply_patch_handler(root, sandbox):
    root = os.fspath(root)

    def handler(arguments):
        code = _check_arguments(arguments)
        if code is not None:
            return envelope_error(code)
        edits = arguments["edits"]

        virtual = {}    # rel -> 当前虚拟内容 bytes
        actions = {}    # rel -> 首次动作 update/create
        order = []      # 首次出现顺序
        resolved = {}   # rel -> ValidatedPath

        for item in edits:
            try:
                validated = workspace.validate_path(
                    item["path"], root, sandbox, must_be_in_workspace=True)
            except WorkspaceError as exc:
                return envelope_error(exc.code)
            rel = validated.rel_path
            abs_path = validated.abs_path
            if rel in ("", "."):
                return envelope_error("invalid_patch")

            if "create_text" in item:
                # create 要求原始工作区与虚拟副本都不存在。
                if rel in virtual or os.path.lexists(abs_path):
                    return envelope_error("patch_conflict")
                parent = os.path.dirname(abs_path)
                if not os.path.isdir(parent):
                    return envelope_error("invalid_patch")
                data, err = _encode_text(item["create_text"])
                if err:
                    return envelope_error(err)
                if b"\x00" in data:
                    return envelope_error("binary_file")
                virtual[rel] = data
                if rel not in actions:
                    actions[rel] = "create"
                    order.append(rel)
                    resolved[rel] = validated
                continue

            if rel in virtual:
                data = virtual[rel]
            else:
                if not os.path.lexists(abs_path):
                    return envelope_error("patch_conflict")
                if not os.path.isfile(abs_path):
                    return envelope_error("invalid_patch")
                try:
                    with open(abs_path, "rb") as handle:
                        data = handle.read()
                except OSError:
                    return envelope_error("invalid_patch")
                if workspace.is_binary(data[:BINARY_SNIFF_BYTES]):
                    return envelope_error("binary_file")
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                return envelope_error("binary_file")
            old_text = item["old_text"]
            if text.count(old_text) != 1:
                return envelope_error("patch_conflict")
            new_text = text.replace(old_text, item["new_text"], 1)
            final, err = _encode_text(new_text)
            if err:
                return envelope_error(err)
            if b"\x00" in final:
                return envelope_error("binary_file")
            virtual[rel] = final
            if rel not in actions:
                actions[rel] = "update"
                order.append(rel)
                resolved[rel] = validated

        # 全量校验通过：按文件首次出现顺序逐个原子替换。
        for rel in order:
            action = actions[rel]
            validated = resolved[rel]
            try:
                atomic_replace(validated.abs_path, virtual[rel],
                               create=(action == "create"))
            except (TimeoutError, subprocess.TimeoutExpired):
                return envelope_error("timeout", {"hint": "git_diff"})
            except FileExistsError:
                return envelope_error("patch_conflict")
            except OSError:
                return envelope_error("patch_write_failed", {"hint": "git_diff"})

        files_changed = [
            {"path": rel, "action": actions[rel]} for rel in order
        ]
        file_hashes = {
            rel: hashlib.sha256(virtual[rel]).hexdigest() for rel in order
        }
        return envelope_ok({
            "files_changed": files_changed,
            "edits_applied": len(edits),
            "file_hashes": file_hashes,
        })

    return handler


def build_apply_patch_handler(root, sandbox):
    """构造 apply_patch 处理器；处理器引用只交给注册表/网关。"""
    return _apply_patch_handler(root, sandbox)
