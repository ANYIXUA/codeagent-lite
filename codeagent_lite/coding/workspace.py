"""002 Git 仓库根定位。

仓库根以 `git rev-parse --show-toplevel` 的自然结果为准：嵌套仓库、submodule、
worktree 的布局由 git 自己判定，程序不做改写或特殊处理，避免和 git 语义分叉。
"""

from dataclasses import dataclass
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
