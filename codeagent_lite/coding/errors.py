"""002 稳定错误码与安全错误类型。

只暴露稳定码，不携带异常原文，避免错误信息把内部细节或敏感内容泄漏到输出。
"""

INVALID_USAGE = "invalid_usage"
INVALID_OPTION = "invalid_option"
INVALID_OPTION_VALUE = "invalid_option_value"
TASK_REQUIRED = "task_required"
TTY_REQUIRED = "tty_required"
NOT_GIT_REPO = "not_git_repo"
INVALID_CONFIG = "invalid_config"


class UsageError(Exception):
    """命令行参数非法（退出码 4）。

    只保留稳定码；调用方不得把原始参数值拼进错误输出。
    """

    def __init__(self, code=INVALID_USAGE):
        super().__init__(code)
        self.code = code
