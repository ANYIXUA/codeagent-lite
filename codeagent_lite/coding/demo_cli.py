"""001 `demo` 子命令隔离适配。

`demo` 必须保留 001 的正常输出和退出码（golden 冻结），因此这里只做前置参数校验
与分发：合法路径原样交给 001 的 `run/display/Confirm`，非法参数在进入旧 `run`
之前返回 4，避免旧 `run` 把参数错误当成配置错误返回 1。本模块不导入 002 运行时
或第三方库，保证 demo 不要求 Git 仓库、不读模型密钥、不创建会话、不联网。
"""

import math

_DEMO_HELP = """usage: codeagent demo [demo|review] [options]

Options:
  -h, --help             show this help and exit
  --model live           use the live model (default: offline mock)
  --model-timeout SEC    positive timeout in seconds (default 120)
  --search bocha         enable the Bocha search entry
  --search-limit N       positive per-run search limit
  --search-timeout SEC   positive timeout in seconds (default 10)
"""

_DEMO_VALUE_OPTIONS = {
    "--model", "--model-timeout", "--search", "--search-limit", "--search-timeout",
}


class _DemoError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _positive_float(raw):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise _DemoError("invalid_option_value") from None
    if not math.isfinite(value) or value <= 0:
        raise _DemoError("invalid_option_value")
    return value


def _positive_int(raw):
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise _DemoError("invalid_option_value") from None
    if value < 1:
        raise _DemoError("invalid_option_value")
    return value


def _parse(argv):
    tokens = list(argv)
    values = {}
    positionals = []
    sub_index = None
    literal = False
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if literal:
            if sub_index is None:
                sub_index = i
            positionals.append(token)
            i += 1
            continue
        if token == "--":
            literal = True
            i += 1
            continue
        if token in ("-h", "--help"):
            return "help", None
        if token.startswith("--"):
            name, eq, value = token.partition("=")
            if name not in _DEMO_VALUE_OPTIONS:
                raise _DemoError("invalid_option")
            if eq:
                val = value
            else:
                if i + 1 >= len(tokens):
                    raise _DemoError("invalid_option_value")
                val = tokens[i + 1]
                i += 1
            values[name] = val
            i += 1
            continue
        if token.startswith("-") and token != "-":
            raise _DemoError("invalid_option")
        if sub_index is None:
            sub_index = i
        positionals.append(token)
        i += 1

    # 第一个位置参数必须是 `demo` 子命令；其后可选 demo/review 任务，默认 demo。
    if not positionals or positionals[0] != "demo":
        raise _DemoError("invalid_usage")
    rest = positionals[1:]
    if len(rest) > 1 or (rest and rest[0] not in ("demo", "review")):
        raise _DemoError("invalid_usage")

    if "--model" in values and values["--model"] != "live":
        raise _DemoError("invalid_option_value")
    search = values.get("--search", "")
    if search and search != "bocha":
        raise _DemoError("invalid_option_value")
    _positive_float(values.get("--model-timeout", "120"))
    _positive_float(values.get("--search-timeout", "10"))
    if "--search-limit" in values:
        _positive_int(values["--search-limit"])

    # 去掉 `demo` 子命令词后，剩余 argv 与 001 旧命令行完全一致；未给任务时补默认 demo。
    legacy_argv = tokens[:sub_index] + tokens[sub_index + 1:]
    if not rest:
        legacy_argv.append("demo")
    return "run", legacy_argv


def run_demo(argv, stdin, stdout, stderr, isatty):
    """校验 demo 参数并分发到 001 实现；非法参数返回 4，帮助返回 0。"""
    try:
        kind, payload = _parse(argv)
    except _DemoError as exc:
        print(f"usage {exc.code}", file=stderr)
        return 4
    if kind == "help":
        print(_DEMO_HELP, file=stdout, end="")
        return 0

    # 函数内导入 001 入口，避免模块导入期形成循环，也保证 demo 分支不加载 002 运行时。
    from .. import __main__ as legacy
    return legacy.run(payload, stdin, stdout, stderr, isatty)
