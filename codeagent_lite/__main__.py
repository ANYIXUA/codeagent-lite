import argparse
import os
import sys

from .contracts import Limits, Reply
from .demo import EXPECTED, SNIPPET, SimulatedModel, sample, verifier
from .gateway import ToolPolicyGateway
from .providers import LiveModel, check_timeout, Bocha, OfflineSearch
from .runtime import AgentRuntime
from .tools import Memory, definitions


class Confirm:
    def __init__(self, stdin, stdout, interactive):
        self.stdin = stdin
        self.stdout = stdout
        self.interactive = interactive

    def ask(self, pending):
        if not self.interactive:
            return Reply(pending, "confirmation_unavailable")
        print(f"mark_reviewed {pending.call.args['path']} (this run's memory only). "
              "Approve? Type yes:", file=self.stdout, flush=True)
        try:
            line = self.stdin.readline()
        except (OSError, EOFError, KeyboardInterrupt, ValueError):
            line = ""
        if not line:
            return Reply(pending, "confirmation_unavailable")
        if line in ("yes", "yes\n", "yes\r\n"):
            return Reply(pending, "approved")
        return Reply(pending, "confirmation_declined")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid_config")


def parser():
    p = Parser(add_help=False, allow_abbrev=False)
    p.add_argument("task", choices=["demo", "review"])
    p.add_argument("--model", choices=["live"])
    p.add_argument("--model-timeout", type=float, default=120)
    p.add_argument("--search", choices=["bocha"])
    p.add_argument("--search-limit", type=int)
    p.add_argument("--search-timeout", type=float, default=10)
    return p


def display(result, out):
    for e in result.events:
        billing = f" {e.source} charge={e.charge} used={e.used}/{e.limit}" if e.source else ""
        print(f"{e.seq} turn={e.turn} call={e.call_id} {e.tool} {e.decision} "
              f"{e.stage} executed={str(e.executed).lower()} {e.code}{billing}", file=out)
    count = sum(e.stage == "executing" for e in result.events)
    print(f"{result.status} {result.reason} turns={result.turns} executions={count}", file=out)
    if result.status == "completed":
        print(f"includes_three={str(result.conclusion).lower()}", file=out)
    return {"completed": 0, "stopped": 2, "blocked": 3, "failed": 1}[result.status]


def live_model(timeout=120):
    return LiveModel(os.getenv("CODEAGENT_LITE_MODEL_NAME", ""),
                     os.getenv("CODEAGENT_LITE_MODEL_BASE_URL", ""),
                     os.getenv("CODEAGENT_LITE_MODEL_API_KEY", ""), timeout)


def bocha(limit, timeout=10):
    return Bocha(os.getenv("CODEAGENT_LITE_BOCHA_API_KEY", ""), limit, timeout)


def run(argv, stdin, stdout, stderr, interactive):
    try:
        args = parser().parse_args(argv)
        if args.model:
            model = live_model(args.model_timeout)
        else:
            check_timeout(args.model_timeout)
            model = SimulatedModel()
        if args.search:
            search = bocha(args.search_limit, args.search_timeout)
        else:
            check_timeout(args.search_timeout)
            if args.search_limit is not None and args.search_limit < 1:
                raise ValueError("invalid_config")
            search = OfflineSearch()
        task = sample(args.task == "review")
        limits = Limits()
        gateway = ToolPolicyGateway(task, limits, definitions(Memory(SNIPPET), search))
    except ValueError:
        print("failed invalid_config", file=stderr)
        return 1

    confirm = Confirm(stdin, stdout, interactive)
    runtime = AgentRuntime(model, gateway, confirm, verifier(EXPECTED))
    return display(runtime.run(task, limits), stdout)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")
    # 在函数体内导入 coding.cli：避免导入 __main__ 时就加载 coding 包（保持 demo
    # 路径不加载 002 运行时与第三方库），也避免 coding.demo_cli 反向引用本模块时
    # 在模块导入期形成循环。
    from .coding.cli import main_entry
    return main_entry(sys.argv[1:], sys.stdin, sys.stdout, sys.stderr, sys.stdin.isatty())


if __name__ == "__main__":
    sys.exit(main())
