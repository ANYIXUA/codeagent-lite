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
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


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
