"""002 `git_diff` 只读工具：固定 git 参数、敏感段省略、二进制摘要与 32 KiB 上限。

为什么固定 git 参数禁用外部 diff、textconv 与分页器：仓库的 `.git/config` 与
`.gitattributes` 可以配置外部 diff 驱动或 textconv 命令，一旦触发就会执行仓库
指定的外部程序，并可能把敏感文件内容经自定义过滤器输出。这里固定传
`--no-pager`、`--no-ext-diff`、`--no-textconv`、`--no-color`，并在子进程环境里
覆盖分页器、移除 `GIT_EXTERNAL_DIFF`，不经过 Shell，保证只运行 git 内置只读
逻辑。

为什么敏感文件段整段省略并计数：`git diff` 的输出会直接进入模型上下文；敏感
文件（`.env`、私钥、`.ssh/` 等）的正文不能以 diff 形式泄露，因此按文件段解析，
路径（新旧两侧）命中敏感规则或段为符号链接（120000 模式）时整段丢弃并计入
`omitted_sensitive`，绝不输出其正文或链接目标。

为什么二进制只出摘要：二进制正文不是可读文本，输出既无意义又可能包含不可解码
字节；对未跟踪二进制文件生成固定摘要行，对已跟踪二进制保留 git 自身的
`Binary files ... differ` 摘要，不输出正文，保证观察为合法 UTF-8。

为什么 `git_diff` 不修改索引和工作区：它只调用 `git diff`、`git rev-parse`、
`git ls-files --others` 等只读命令，未跟踪文件由本模块直接读取工作区文件生成
内容 diff；不执行 `git add`/`git reset`，也不写工作区文件。
"""

import hashlib
import json
import os
import subprocess

from . import workspace
from .workspace import WorkspaceError
from .tools.common import (
    OBSERVATION_LIMIT,
    byte_size,
    envelope_error,
    envelope_ok,
)

GIT_TIMEOUT = 10
DIFF_LIMIT = 32 * 1024
FINAL_DIFF_LIMIT = 256 * 1024
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
OVERLAY_NOTE = "叠加在基线改动上"


class DiffCaptureError(Exception):
    """内部基线/最终 diff 捕获失败：只携带稳定码，不含 git 输出或异常原文。"""

    def __init__(self, code="diff_unavailable"):
        super().__init__(code)
        self.code = code


def _canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def run_git(root, args, timeout=GIT_TIMEOUT):
    """唯一的 git 子进程入口：固定只读参数、不经 Shell、超时可控。

    测试通过替换本函数注入 git 不可用/超时；生产不提供跳过这些检查的开关。
    """
    env = os.environ.copy()
    env["GIT_PAGER"] = "cat"
    env["PAGER"] = "cat"
    env.pop("GIT_EXTERNAL_DIFF", None)
    return subprocess.run(
        ["git", "--no-pager", "-c", "core.quotepath=false", *args],
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        check=False,
        env=env,
    )


def _call(root, args):
    try:
        proc = run_git(root, args)
    except FileNotFoundError:
        return None, "git_unavailable"
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError:
        return None, "git_unavailable"
    return proc, None


def _check_repo(root):
    proc, error = _call(root, ["rev-parse", "--git-dir"])
    if error:
        return error
    if proc.returncode != 0:
        return "not_a_repo"
    return None


def _has_head(root):
    proc, error = _call(root, ["rev-parse", "--verify", "HEAD"])
    if error:
        return False, error
    return proc.returncode == 0, None


def _split_sections(text):
    sections = []
    current = []
    for line in text.splitlines(keepends=True):
        if line.startswith("diff --git ") and current:
            sections.append("".join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        sections.append("".join(current))
    return sections


def _section_paths(section):
    lines = section.splitlines()
    header = lines[0] if lines else ""
    if not header.startswith("diff --git "):
        return "", ""
    rest = header[len("diff --git "):]
    if " b/" in rest:
        old, new = rest.split(" b/", 1)
        if old.startswith("a/"):
            old = old[2:]
        return old, new
    return rest, rest


def _section_is_symlink(section):
    for line in section.splitlines():
        if " 120000" in line:
            return True
    return False


def _matches_filter(rel, filter_rel):
    if filter_rel in ("", "."):
        return True
    return rel == filter_rel or rel.startswith(filter_rel + "/")


def _is_link_path(abs_path):
    if os.path.islink(abs_path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            return bool(isjunction(abs_path))
        except OSError:
            return True
    return False


def _untracked_section(root, rel):
    """为未跟踪文件生成内容 diff 或二进制摘要；符号链接返回 None（省略）。"""
    abs_path = os.path.join(root, *rel.split("/"))
    if _is_link_path(abs_path):
        return None
    try:
        with open(abs_path, "rb") as handle:
            head = handle.read(8192)
            payload = head + handle.read()
    except OSError:
        return None
    if workspace.is_binary(head):
        return (f"diff --git a/{rel} b/{rel}\n"
                "new file mode 100644\n"
                f"Binary files /dev/null and b/{rel} differ\n")
    content = payload.decode("utf-8", errors="replace")
    header = [f"diff --git a/{rel} b/{rel}", "new file mode 100644"]
    if not content:
        return "\n".join(header) + "\n"
    lines = content.splitlines()
    body = ["--- /dev/null", f"+++ b/{rel}"]
    if content.endswith("\n"):
        body.append(f"@@ -0,0 +1,{len(lines)} @@")
        body.extend("+" + line for line in lines)
        return "\n".join(header + body) + "\n"
    body.append(f"@@ -0,0 +1,{len(lines)} @@")
    body.extend("+" + line for line in lines[:-1])
    body.append("+" + lines[-1])
    body.append("\\ No newline at end of file")
    return "\n".join(header + body) + "\n"


def _fit_diff(data):
    """把观察（含信封）压到 32 KiB 以内：只裁剪 diff 字符串，保留计数与文件清单。"""
    observation = envelope_ok(data)
    if byte_size(observation) <= OBSERVATION_LIMIT:
        return observation
    data["truncated"] = True
    diff_text = data["diff"]
    lo, hi = 0, len(diff_text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        data["diff"] = diff_text[:mid]
        if byte_size(envelope_ok(data)) <= OBSERVATION_LIMIT:
            lo = mid
        else:
            hi = mid - 1
    data["diff"] = diff_text[:lo]
    return envelope_ok(data)


def _git_diff_handler(root, sandbox, timeout=GIT_TIMEOUT):
    def handler(arguments):
        raw_path = arguments.get("path")
        if raw_path is None:
            filter_rel = "."
        else:
            try:
                validated = workspace.validate_path(raw_path, root, sandbox)
            except WorkspaceError as exc:
                return envelope_error(exc.code)
            filter_rel = validated.rel_path
        staged = bool(arguments.get("staged", False))

        error = _check_repo(root)
        if error:
            return envelope_error(error)
        has_head, error = _has_head(root)
        if error:
            return envelope_error(error)

        args = ["diff", "--no-color", "--no-ext-diff", "--no-textconv"]
        if staged:
            args.append("--cached")
        args.append("HEAD" if has_head else EMPTY_TREE)
        if filter_rel not in ("", "."):
            args.extend(["--", filter_rel])
        proc, error = _call(root, args)
        if error:
            return envelope_error(error)
        if proc.returncode != 0:
            return envelope_error("git_unavailable")
        text = proc.stdout.decode("utf-8", errors="replace")

        included = []
        files_changed = set()
        omitted_sensitive = 0
        for section in _split_sections(text):
            old, new = _section_paths(section)
            if (workspace.is_sensitive(old) or workspace.is_sensitive(new)
                    or _section_is_symlink(section)):
                omitted_sensitive += 1
                continue
            included.append(section)
            if new:
                files_changed.add(new)

        if not staged:
            proc, error = _call(root, ["ls-files", "--others",
                                       "--exclude-standard", "-z"])
            if error:
                return envelope_error(error)
            if proc.returncode != 0:
                return envelope_error("git_unavailable")
            raw_list = proc.stdout.decode("utf-8", errors="replace")
            for rel in sorted(part for part in raw_list.split("\x00") if part):
                if not _matches_filter(rel, filter_rel):
                    continue
                if workspace.is_sensitive(rel):
                    omitted_sensitive += 1
                    continue
                section = _untracked_section(root, rel)
                if section is None:
                    # 符号链接等不跟随目标：省略并计入敏感省略数，不泄漏目标。
                    omitted_sensitive += 1
                    continue
                included.append(section)
                files_changed.add(rel)

        diff_text = "".join(included)
        truncated = False
        encoded = diff_text.encode("utf-8")
        if len(encoded) > DIFF_LIMIT:
            diff_text = encoded[:DIFF_LIMIT].decode("utf-8", errors="ignore")
            truncated = True
        data = {
            "diff": diff_text,
            "truncated": truncated,
            "omitted_sensitive": omitted_sensitive,
            "files_changed": sorted(files_changed),
        }
        return _fit_diff(data)
    return handler


def build_git_diff_handler(root, sandbox, timeout=GIT_TIMEOUT):
    """构造 `git_diff` 处理器；处理器引用只交给注册表/网关。"""
    return _git_diff_handler(os.fspath(root), sandbox, timeout=timeout)


# --- 基线与最终 diff 捕获 -------------------------------------------------
#
# 为什么基线只存状态清单、摘要与按文件内容哈希，不存完整基线 diff 全文：
# 会话开始时工作区可能已经有大量未提交改动（含无关文件正文）；把完整 diff
# 存进会话头或 JSON 输出既会膨胀会话/输出，又可能把基线里的敏感上下文再次
# 扩散。归属只需要知道“基线有哪些改动路径、每个安全文件当时的内容哈希”。
# 任务结束时用当前内容哈希与基线哈希比较：基线已有且会话继续改的文件才能
# 准确标注为“叠加在基线改动上”，未被继续改动的基线脏文件只留在基线摘要，
# 不会被静默算成本次会话改动。
#
# 为什么敏感文件既不进清单也不进哈希：基线清单与哈希会进入会话头、输出和
# JSON；若把 .env/私钥等路径或内容哈希写进去，仍会泄漏“敏感文件被改过”以及
# 可离线比对的指纹。因此敏感文件（以及符号链接，避免泄漏目标路径）在采集
# 阶段就被整段丢弃，只保留省略计数。
#
# 为什么基线摘要还要 digest：完整基线 diff 不落盘后，摘要用稳定哈希标识
# 基线状态；同一工作区重复采集得到相同 digest，便于事后核对展示的是同一
# 基线，而不需要保存或输出 diff 正文。


_STATUS_NAMES = {
    "A": "added",
    "M": "modified",
    "D": "deleted",
    "T": "modified",
    "U": "modified",
}


def _base_ref(root):
    has_head, error = _has_head(root)
    if error:
        raise DiffCaptureError(error)
    return "HEAD" if has_head else EMPTY_TREE


def _name_statuses(root, base):
    proc, error = _call(root, [
        "diff", "--no-color", "--no-ext-diff", "--no-textconv",
        "--name-status", "-z", "--no-renames", base,
    ])
    if error:
        raise DiffCaptureError(error)
    if proc.returncode != 0:
        raise DiffCaptureError("diff_unavailable")
    raw = proc.stdout.decode("utf-8", errors="replace")
    tokens = [part for part in raw.split("\x00") if part != ""]
    statuses = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if "\t" in token:
            code, path = token.split("\t", 1)
        elif index < len(tokens):
            code, path = token, tokens[index]
            index += 1
        else:
            break
        name = _STATUS_NAMES.get(code[:1], "modified")
        statuses.append((path, name))
    return statuses


def _count_diff_lines(sections):
    added = 0
    removed = 0
    for section in sections:
        in_hunk = False
        for line in section.splitlines():
            if line.startswith("@@"):
                in_hunk = True
                continue
            if not in_hunk:
                continue
            if line.startswith("+"):
                added += 1
            elif line.startswith("-"):
                removed += 1
    return added, removed


def _read_file_state(abs_path):
    """读取安全文件状态：存在返回 (bytes, sha256, binary)，否则 None。"""
    if not os.path.isfile(abs_path) or _is_link_path(abs_path):
        return None
    try:
        with open(abs_path, "rb") as handle:
            payload = handle.read()
    except OSError:
        return None
    return payload, _sha256_bytes(payload), workspace.is_binary(payload[:8192])


def _binary_file_hash(abs_path):
    """只为基线二进制摘要读取内容哈希；先用首 8 KiB 判定，避免读大文本文件。"""
    if not os.path.isfile(abs_path) or _is_link_path(abs_path):
        return None
    try:
        with open(abs_path, "rb") as handle:
            head = handle.read(8192)
            if not workspace.is_binary(head):
                return None
            payload = head + handle.read()
    except OSError:
        return None
    return _sha256_bytes(payload)


def _collect_current(root, mode="workspace-write"):
    """只读采集当前工作区状态、内容 diff 段与内容哈希（内部不直接输出）。"""
    root = os.fspath(root)
    error = _check_repo(root)
    if error:
        raise DiffCaptureError(error)
    base = _base_ref(root)
    tracked_statuses = _name_statuses(root, base)

    proc, error = _call(root, [
        "diff", "--no-color", "--no-ext-diff", "--no-textconv", base,
    ])
    if error:
        raise DiffCaptureError(error)
    if proc.returncode != 0:
        raise DiffCaptureError("diff_unavailable")
    diff_text = proc.stdout.decode("utf-8", errors="replace")

    sections = {}
    ordered_sections = []
    omitted_sensitive = 0
    for section in _split_sections(diff_text):
        old, new = _section_paths(section)
        if (workspace.is_sensitive(old) or workspace.is_sensitive(new)
                or _section_is_symlink(section)):
            omitted_sensitive += 1
            continue
        rel = new or old
        if not rel:
            continue
        sections[rel] = section
        ordered_sections.append(section)

    proc, error = _call(root, ["ls-files", "--others",
                               "--exclude-standard", "-z"])
    if error:
        raise DiffCaptureError(error)
    if proc.returncode != 0:
        raise DiffCaptureError("diff_unavailable")
    raw_list = proc.stdout.decode("utf-8", errors="replace")
    untracked = sorted(part for part in raw_list.split("\x00") if part)

    statuses = []
    hashes = {}
    binary_flags = {}
    for path, status in tracked_statuses:
        if workspace.is_sensitive(path) or _is_link_path(
                os.path.join(root, *path.split("/"))):
            # 敏感/符号链接已由 diff 段统一计数，不进清单/哈希。
            continue
        state = _read_file_state(os.path.join(root, *path.split("/")))
        binary = bool(state[2]) if state else "Binary files" in sections.get(path, "")
        if state is not None:
            hashes[path] = state[1]
        binary_flags[path] = binary
        statuses.append({"path": path, "status": status, "binary": binary})

    for rel in untracked:
        abs_path = os.path.join(root, *rel.split("/"))
        if workspace.is_sensitive(rel) or _is_link_path(abs_path):
            omitted_sensitive += 1
            continue
        state = _read_file_state(abs_path)
        if state is None:
            continue
        section = _untracked_section(root, rel)
        if section is None:
            omitted_sensitive += 1
            continue
        sections[rel] = section
        ordered_sections.append(section)
        hashes[rel] = state[1]
        binary_flags[rel] = bool(state[2])
        statuses.append({"path": rel, "status": "untracked",
                         "binary": bool(state[2])})

    # 基线清单里保留已跟踪的安全二进制文件（即使相对 HEAD 未改动），并记录其
    # 内容哈希：二进制在展示中只能以摘要表示，基线段需要它才能在会话中二进制被
    # 改写时判断“原本是干净文件被改”还是“叠加在基线改动上”；未改动的文本
    # 文件仍不进入基线状态清单，避免把整库文件都算作基线改动。
    proc, error = _call(root, ["ls-files", "-z"])
    if error:
        raise DiffCaptureError(error)
    if proc.returncode != 0:
        raise DiffCaptureError("diff_unavailable")
    tracked_names = sorted(
        part for part in
        proc.stdout.decode("utf-8", errors="replace").split("\x00") if part)
    seen_paths = {entry["path"] for entry in statuses}
    for rel in tracked_names:
        if rel in seen_paths:
            continue
        abs_path = os.path.join(root, *rel.split("/"))
        if workspace.is_sensitive(rel) or _is_link_path(abs_path):
            continue
        digest = _binary_file_hash(abs_path)
        if digest is None:
            continue
        hashes[rel] = digest
        binary_flags[rel] = True
        statuses.append({"path": rel, "status": "unchanged", "binary": True})

    statuses.sort(key=lambda item: item["path"])
    full_diff = "".join(ordered_sections)
    added, removed = _count_diff_lines(ordered_sections)
    return {
        "status": statuses,
        "hashes": hashes,
        "sections": sections,
        "diff": full_diff,
        "added": added,
        "removed": removed,
        "omitted_sensitive": omitted_sensitive,
        "binary": binary_flags,
    }


def capture_baseline(root, mode="workspace-write"):
    """采集会话开始时的基线状态清单、摘要与按文件内容哈希。"""
    current = _collect_current(root, mode)
    diff_bytes = current["diff"].encode("utf-8")
    truncated = len(diff_bytes) > DIFF_LIMIT
    changed_count = sum(
        1 for entry in current["status"]
        if entry.get("status") != "unchanged")
    summary = {
        "files_changed": changed_count,
        "added": int(current["added"]),
        "removed": int(current["removed"]),
        "truncated": bool(truncated),
        "omitted_sensitive": int(current["omitted_sensitive"]),
        "digest": _sha256_bytes(diff_bytes),
    }
    return {
        "status": [dict(entry) for entry in current["status"]],
        "summary": summary,
        "hashes": dict(current["hashes"]),
        "truncated": bool(truncated),
    }


def capture_current(root, mode="workspace-write"):
    """采集当前工作区状态；供改动归属计算与最终 diff 捕获使用。"""
    return _collect_current(root, mode)


def attribute_session_changes(baseline, current):
    """按基线清单/哈希把当前改动归属到本次会话，不把基线脏改动算作本次改动。"""
    baseline_statuses = {
        entry.get("path"): entry.get("status")
        for entry in (baseline.get("status") or [])
        if isinstance(entry, dict) and entry.get("path")
    }
    baseline_hashes = baseline.get("hashes") or {}
    current_sections = current.get("sections") or {}
    current_hashes = current.get("hashes") or {}

    created = []
    modified = []
    modified_on_baseline = []
    files = []
    baseline_only = []
    for raw_entry in sorted(current.get("status") or [],
                            key=lambda item: item.get("path", "")):
        path = raw_entry.get("path")
        if not path:
            continue
        status = raw_entry.get("status", "modified")
        if status == "unchanged":
            continue
        current_hash = current_hashes.get(path)
        if path in baseline_statuses:
            baseline_hash = baseline_hashes.get(path)
            base_status = baseline_statuses.get(path)
            if base_status in ("unchanged", "clean"):
                # 基线时干净的文件被会话修改：属于“本次会话改动”，不标注
                # “叠加在基线改动上”。
                if baseline_hash is not None and current_hash == baseline_hash:
                    baseline_only.append(path)
                    continue
                kind = "modified"
            else:
                if baseline_hash is not None and current_hash is not None \
                        and current_hash == baseline_hash:
                    baseline_only.append(path)
                    continue
                if baseline_hash is None and current_hash is None \
                        and status == base_status:
                    baseline_only.append(path)
                    continue
                kind = "modified_on_baseline"
        elif status in ("untracked", "added"):
            kind = "created"
        else:
            kind = "modified"
        entry = {
            "path": path,
            "kind": kind,
            "status": status,
            "binary": bool(raw_entry.get("binary")),
            "note": OVERLAY_NOTE if kind == "modified_on_baseline" else "",
            "hash": current_hash or "",
            "diff": current_sections.get(path, ""),
        }
        files.append(entry)
        if kind == "created":
            created.append(entry)
        elif kind == "modified":
            modified.append(entry)
        else:
            modified_on_baseline.append(entry)

    baseline_only.sort()
    session_omitted = max(
        0,
        int(current.get("omitted_sensitive", 0))
        - int((baseline.get("summary") or {}).get("omitted_sensitive", 0)),
    )
    return {
        "files": files,
        "created": created,
        "modified": modified,
        "modified_on_baseline": modified_on_baseline,
        "baseline_only": baseline_only,
        "omitted_sensitive": session_omitted,
    }


# 为什么最终捕获仍走内部只读路径而不经网关/审批：任务结束时的最终 diff 是
# 运行时必须完成的取证动作，不是模型发起的工具调用；经审批或扣预算会让模型
# 用“拒绝审批/耗尽预算”阻止用户看到真实改动，也违反 REQ-15/AC-04。它只读
# 采集、只记内部账本事件与审计事件，不产生副作用。
#
# 为什么最终展示只保留两段且基线不含完整 diff 全文：基线可能包含大量无关
# 未提交改动与敏感上下文，输出层只需要状态清单、摘要与按文件哈希来区分
# “本次会话改动”和“会话开始前已存在的改动”；完整基线 diff 既不进入 JSON，
# 也不进入会话头，避免二次扩散与输出膨胀。
#
# 为什么最终展示 diff 超过 256 KiB 直接截断并标记：人读/JSON 输出必须有确定
# 上界，避免超大 diff 拖垮终端或调用方；截断按 UTF-8 字节边界进行，避免拆坏
# 多字节字符。敏感文件已在采集阶段整段省略并计数，两段都不会输出其路径或正文。
def capture_final(root, baseline, mode="workspace-write"):
    """采集最终 diff，按基线与内容哈希归属本次会话改动并限制 256 KiB。"""
    current = _collect_current(root, mode)
    attributed = attribute_session_changes(baseline or {}, current)
    remaining = FINAL_DIFF_LIMIT
    session_truncated = False
    files = []
    for entry in attributed["files"]:
        text = entry.get("diff", "")
        if not isinstance(text, str):
            text = ""
        encoded = text.encode("utf-8")
        entry_truncated = False
        if len(encoded) > remaining:
            text = encoded[:max(0, remaining)].decode("utf-8", errors="ignore")
            entry_truncated = True
            session_truncated = True
        used = len(text.encode("utf-8"))
        remaining = max(0, remaining - used)
        item = dict(entry)
        item["diff"] = text
        item["truncated"] = entry_truncated
        files.append(item)

    session_diff = "".join(entry["diff"] for entry in files)
    baseline_status = [
        dict(entry) for entry in (baseline or {}).get("status") or []
        if isinstance(entry, dict)
    ]
    baseline_summary = dict((baseline or {}).get("summary") or {})
    baseline_out = {
        "status": baseline_status,
        "summary": baseline_summary,
        "hashes": dict((baseline or {}).get("hashes") or {}),
        "truncated": bool((baseline or {}).get("truncated")),
    }
    return {
        "session": {
            "files": files,
            "diff": session_diff,
            "truncated": bool(session_truncated),
            "omitted_sensitive": int(attributed.get("omitted_sensitive", 0)),
        },
        "baseline": baseline_out,
        "truncated": bool(session_truncated or baseline_out["truncated"]),
    }
