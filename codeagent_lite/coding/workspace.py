"""002 Git 仓库根定位与路径/敏感文件/二进制校验。

仓库根以 `git rev-parse --show-toplevel` 的自然结果为准：嵌套仓库、submodule、
worktree 的布局由 git 自己判定，程序不做改写或特殊处理，避免和 git 语义分叉。

路径与敏感文件校验集中在 workspace 单点完成，原因有三：
1. 跨平台差异（Windows 盘符/UNC/8.3 短名/大小写不敏感，POSIX 大小写敏感与
   符号链接）如果分散到各工具，必然出现某条路径漏检；统一先用词法规则拒绝
   危险形式，再用 os.path.realpath 解析真实路径做根包含判定。
2. 符号链接（以及 Windows 目录联接）可以指向仓库外或敏感文件；只比较字符串
   前缀会被绕过，所以根内判定必须基于真实路径，并且词法路径与真实路径都要做
   敏感检查。
3. 敏感文件规则在所有沙箱档位（包括 danger-full-access）都生效：危险档只解除
   读/命令的根路径边界，不解除敏感文件拒绝；匹配大小写不敏感避免跨平台绕过，
   仅 .env.example / .env.sample 放行。

注意：这些是策略边界，不是操作系统级沙箱；程序仍以用户权限运行，不限制
进程、网络或系统调用。
"""

from dataclasses import dataclass
import os
import re
import subprocess


class WorkspaceError(Exception):
    """仓库/路径前置条件不满足（稳定码，不含异常原文）。"""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class RepoRoot:
    path: str

    @classmethod
    def discover(cls, cwd=None):
        """返回 cwd 所在 Git 工作区的根；不在工作区或 git 不可用时报 not_git_repo。

        使用固定只读命令、不经 Shell、不写仓库；失败一律映射为稳定码
        `not_git_repo`，不把 git 的错误输出或异常原文带进结果。
        """
        try:
            proc = subprocess.run(
                ["git", "rev-parse", "--show-toplevel"],
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                raise WorkspaceError("not_git_repo")
            root = proc.stdout.decode("utf-8").rstrip("\r\n")
        except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
            raise WorkspaceError("not_git_repo") from None
        if not root:
            raise WorkspaceError("not_git_repo")
        return cls(root)


@dataclass(frozen=True)
class ValidatedPath:
    abs_path: str
    rel_path: str


_DRIVE_RE = re.compile(r"^[A-Za-z]:")

_SENSITIVE_DIRS = (".ssh", ".aws", ".gnupg")
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".kdbx")
_ENV_EXCEPTIONS = (".env.example", ".env.sample")


def _is_within(path, root):
    normalized_path = os.path.normcase(os.path.normpath(path))
    normalized_root = os.path.normcase(os.path.normpath(root))
    if normalized_path == normalized_root:
        return True
    return normalized_path.startswith(normalized_root + os.sep)


def _real_for_path(candidate):
    """解析真实路径；不存在的目标解析最近存在父目录后再拼接剩余段。

    这样 create_text 这类尚不存在的目标也能发现“父目录是指向仓库外的符号链接”
    的逃逸，而不是因为文件不存在就放行。
    """
    if os.path.lexists(candidate):
        return os.path.realpath(candidate)
    current = os.path.abspath(candidate)
    tail = []
    while not os.path.lexists(current):
        parent, name = os.path.split(current)
        if parent == current:
            break
        tail.append(name)
        current = parent
    base = os.path.realpath(current)
    for part in reversed(tail):
        base = os.path.join(base, part)
    return os.path.normpath(base)


def is_sensitive(path):
    """敏感文件判定：大小写不敏感；.env.example/.env.sample 放行。"""
    if not isinstance(path, str) or not path:
        return False
    text = path.replace("\\", "/")
    segments = [seg for seg in text.split("/") if seg not in ("", ".")]
    if not segments:
        return False
    for segment in segments:
        low = segment.casefold()
        if low == ".git" or low in _SENSITIVE_DIRS:
            return True
    base = segments[-1].casefold()
    if base in _ENV_EXCEPTIONS:
        return False
    if base == ".env" or base.startswith(".env."):
        return True
    if any(base.endswith(suffix) for suffix in _SENSITIVE_SUFFIXES):
        return True
    if base.startswith("id_rsa") or base.startswith("id_ed25519"):
        return True
    return False


def is_binary(sample):
    """前 8192 字节含 NUL 或 UTF-8 解码失败即视为二进制。"""
    if not isinstance(sample, (bytes, bytearray)):
        return False
    head = bytes(sample[:8192])
    if b"\x00" in head:
        return True
    try:
        head.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def validate_path(raw, root, sandbox, *, must_be_in_workspace=False):
    """校验并解析路径，返回真实绝对路径与相对路径（POSIX 分隔符）。

    规则：拒绝 NUL/空串/控制字符；拒绝盘符、UNC、设备路径、ADS 冒号与 `..`
    段；受限档位（read-only/workspace-write）拒绝绝对路径并限制在仓库根内；
    danger-full-access 只解除根路径边界；must_be_in_workspace=True（apply_patch）
    在所有档位都限制在仓库根内；敏感文件在所有档位拒绝。
    """
    if not isinstance(raw, str):
        raise WorkspaceError("invalid_arguments")
    if "\x00" in raw or not raw.strip():
        raise WorkspaceError("invalid_arguments")
    try:
        if len(raw.encode("utf-8")) > 4096:
            raise WorkspaceError("invalid_arguments")
    except UnicodeEncodeError:
        raise WorkspaceError("invalid_arguments") from None
    if any(ord(ch) < 32 for ch in raw):
        raise WorkspaceError("invalid_arguments")

    # 跨平台词法拒绝：设备路径在任何档位都拒绝；盘符相对路径拒绝；
    # 绝对盘符路径与 UNC 只在 danger-full-access 且非 apply_patch 时允许。
    if raw.startswith("\\\\?\\") or raw.startswith("\\\\.\\") \
            or raw.startswith("//?/") or raw.startswith("//./"):
        raise WorkspaceError("out_of_scope")
    danger = sandbox == "danger-full-access"
    if _DRIVE_RE.match(raw):
        if len(raw) < 3 or raw[2] not in ("\\", "/"):
            raise WorkspaceError("out_of_scope")
        if not danger or must_be_in_workspace:
            raise WorkspaceError("out_of_scope")
        if ":" in raw[2:]:
            raise WorkspaceError("out_of_scope")
        real = _real_for_path(raw)
        if is_sensitive(raw) or is_sensitive(real):
            raise WorkspaceError("sensitive_file_denied")
        return ValidatedPath(abs_path=real, rel_path=real)
    if ":" in raw:
        raise WorkspaceError("out_of_scope")
    if raw.startswith("\\\\") or raw.startswith("//"):
        if not danger or must_be_in_workspace:
            raise WorkspaceError("out_of_scope")
        real = _real_for_path(raw)
        if is_sensitive(raw) or is_sensitive(real):
            raise WorkspaceError("sensitive_file_denied")
        return ValidatedPath(abs_path=real, rel_path=real)

    posix = raw.replace("\\", "/")
    is_absolute = posix.startswith("/")
    if is_absolute:
        if not danger or must_be_in_workspace:
            raise WorkspaceError("out_of_scope")
        real = _real_for_path(raw)
        if is_sensitive(raw) or is_sensitive(real):
            raise WorkspaceError("sensitive_file_denied")
        return ValidatedPath(abs_path=real, rel_path=real)

    segments = [seg for seg in posix.split("/") if seg not in ("", ".")]
    if any(seg == ".." for seg in segments):
        raise WorkspaceError("out_of_scope")
    lexical_rel = "/".join(segments)
    if is_sensitive(lexical_rel):
        raise WorkspaceError("sensitive_file_denied")

    root_real = os.path.realpath(root)
    candidate = os.path.join(root_real, *segments) if segments else root_real
    real = _real_for_path(candidate)
    inside = _is_within(real, root_real)
    if (not inside) and ((not danger) or must_be_in_workspace):
        raise WorkspaceError("out_of_scope")
    if is_sensitive(real):
        raise WorkspaceError("sensitive_file_denied")
    if inside:
        rel = os.path.relpath(real, root_real).replace("\\", "/")
        if rel == ".":
            rel = "."
    else:
        rel = real.replace("\\", "/")
    return ValidatedPath(abs_path=real, rel_path=rel)
