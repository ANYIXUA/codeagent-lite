"""002 模型提供者。

当前切片只提供离线 `MockModel`：它不读取环境变量、不联网、不启动子进程，
让默认测试和 `exec --model mock` 无需任何密钥即可运行。
"""

DEFAULT_FINAL_MESSAGE = "mock final reply"


class MockModel:
    def __init__(self, reply=DEFAULT_FINAL_MESSAGE):
        self.reply = reply

    def decide(self, task):
        return self.reply
