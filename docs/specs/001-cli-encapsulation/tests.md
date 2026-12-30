# Tests · CLI 封装：可安装、可分发、可跨目录调用（CodeAgent Lite v0.1）

基线：cli-01-r6

本文件定义测试设计，初始状态均为**未执行**。AC 编号指同目录 spec.md。实现者按实际仓库编写测试代码，回传的运行结果单独记录，不改写本文件来迁就现状。

## 必验测试设计

下表先说明每项用什么错误实现来检验断言。标记“默认测试”的项写入 `tests/test_cli.py`，随默认命令运行；标记“安装验收”的项由 `integration/install_cli.py` 执行；标记“人工”的项按步骤核对。

| 验证 ID | 验收 ID | 输入、前提与触发步骤 | 预期和禁止行为 | 独立观测方法 | 应能抓住的错误 |
|---|---|---|---|---|---|
| TEST-01 | AC-01 | 安装验收。前置：运行脚本的解释器中 pip 不低于 22.3，否则脚本输出 `BLOCKED pip>=22.3 required`，本项记为阻塞。虚拟环境以 `--without-pip` 创建，site-packages 中没有 `*.dist-info`。以 `pip install --no-index --no-deps` 安装 Wheel。工作目录为仓库之外的空目录 `outside/`，运行 `<venv>/Scripts/codeagent-lite.exe`（Windows）或 `<venv>/bin/codeagent-lite`（Linux）加参数 `demo`，stdin 为空管道 | 退出码 0。stdout 含 `completed`、`turns=2 executions=1`、`includes_three=false`。stderr 为空。出现 `BLOCKED` 时不创建临时资源，也不改用自带 pip 的虚拟环境 | 子进程的 `returncode`、`stdout`、`stderr` 原始字节。环境已清除 `PYTHONPATH`、`PYTHONHOME`、`CODEAGENT_LITE_*` | Wheel 未生成或安装失败；入口未写入虚拟环境；入口指向 `run` 导致启动时 TypeError；安装过程偷偷联网解析依赖；pip 过旧时静默改用含 pip 的虚拟环境 |
| TEST-02 | AC-02 | 安装验收。两个入口各运行三例，共六次。源码入口：工作目录为仓库根目录，命令 `[sys.executable, "-B", "-S", "-m", "codeagent_lite", ...]`。安装入口：工作目录为 `outside/`，命令为虚拟环境中 CLI 的绝对路径。两例的环境变量都清除 `PYTHONPATH`、`PYTHONHOME`。**a**：参数 `demo`，stdin 空。**b**：参数 `review`，stdin 为管道 `yes\n`。**c**：参数 `demo --yes`，stdin 空 | 每一例中两种入口的 `(returncode, stdout, stderr)` 三元组完全相同。a：退出码 0，stdout 含 `completed verified`，stderr 为 `b""`。b：退出码 3，stdout 含 `confirmation_unavailable`，不含 `includes_three`，stderr 为 `b""`；stdout 中匹配 `^\d+ turn=\d+ call=\d+ mark_reviewed \S+ executing ` 的行数为 0。c：退出码 1，stdout 为 `b""`，stderr 去掉首尾空白后为 `failed invalid_config` | 逐例保存两种入口的三元组并比较；用上述正则统计 `executing` 行。b 例的 stdin 是管道，`isatty()` 为假 | `main()` 漏掉 stderr 的重新配置（c 例在 Windows 上出现 `\r\n`）；控制台入口绕过 `main()` 另写一套逻辑；非交互管道读到 `yes` 仍执行标记（b 例退出码变为 0） |
| TEST-03 | AC-03 | 默认测试加一条验收命令。在含新增文件的项目根目录，断网、无密钥。先运行两次 `python -B -S -m codeagent_lite demo`，再运行下文“建议命令”中的审计包装，它先拦截 `socket.*` 连接类事件并记录全部 `subprocess.Popen` 的参数，然后执行默认测试命令，最后比较仓库文件清单 | 两次 demo 的 stdout 逐字节相同，退出码 0，stderr 为 `b""`。包装器退出码 0。输出 `AUDIT sockets=0 ... forbidden=0 residue=0`。发现数大于零，无失败、错误或跳过 | 审计钩子对连接类事件直接抛 `PermissionError`，使责任用例报错；`subprocess.Popen` 的参数中出现 `pip`、`setup.py`、`build`、`install` 任一子串即计入 forbidden；包装器运行前后的仓库文件清单之差计入 residue | 新增用例里调用 pip 或构建；新增用例联网；测试在仓库中留下 `build/`、`*.egg-info`、`__pycache__`；两次输出不一致 |
| TEST-04 | AC-04 | 安装验收。工作目录为 `outside/`。用虚拟环境解释器执行 `-I -c "import codeagent_lite; print(codeagent_lite.__file__)"`。在 TEST-01 的命令前后分别列出 `outside/` 的全部条目 | 模块路径经 `resolve()` 后位于虚拟环境目录内，不在仓库根目录内。两次清单相同 | `Path.resolve()` 后比较路径前缀；`sorted(p.name for p in outside.iterdir())` | 安装后仍从当前目录或仓库导入源码；运行命令在当前目录写入文件 |
| TEST-05 | AC-05 | 默认测试 `test_pyproject_declaration`。用 `tomllib.load` 以二进制读取根目录 `pyproject.toml` | 先断言文件存在。`project.dependencies` 为 `[]` 或不存在。`project.requires-python == ">=3.11"`。`project.scripts == {"codeagent-lite": "codeagent_lite.__main__:main"}`。`tool.setuptools.packages == ["codeagent_lite"]` | 直接读取解析后的字典，不经过 setuptools | `dependencies` 非空；`requires-python` 写成 `>=3.13` 或缺失；入口名或目标写错；`packages` 写成 `find:` 或包含 `tests` |
| TEST-06 | AC-06 | 安装验收。用 `zipfile.ZipFile` 读取 Wheel 的 `namelist()` 和 `*.dist-info/METADATA`；核对下方文件名与随包文档判据，记录 L0、L1；读取 `.gitignore`；检查临时根；比较 `dist/` 在运行前后的文件清单与 SHA-256 | 只存在 `codeagent_lite/*.py` 和 `codeagent_lite-0.1.0.dist-info/*` 两类条目，没有 `tests/`、`integration/`、`docs/`。METADATA 的 `Name` 按 PEP 503 规范化后为 `codeagent-lite`，`Version` 为 `0.1.0`；不含 `Requires-Dist` 和 `Requires-External`。L1 与 L0 完全一致。临时根不存在。`.gitignore` 中存在去掉注释和空白后等于 `dist/` 或 `dist` 的行。首次通过时生成标准文件名的 Wheel，重复通过时原子覆盖同名文件。失败或阻塞时保留原文件，原先不存在则不生成 | Wheel 作为 zip 直接列出条目；METADATA 按行读取；清单范围与 plan.md 第 1 步相同。按下方各项判据独立核对产物路径与内容 | 启用自动发现把 `tests` 打进包；Wheel 声明依赖；在仓库原地构建留下 `build/` 或 `*.egg-info`；脚本异常退出后临时目录残留；漏写 `.gitignore`；重复运行追加构建标签、仍指向旧内容或在清理失败时写入正式文件 |
| TEST-07 | AC-07 | 默认测试 `test_main_matches_run`。**a**：以 `TextIOWrapper(BytesIO(), encoding="ascii")` 作为 stdout 和 stderr，以同样的包装承载 `yes\n` 作为 stdin，`sys.argv = ["codeagent-lite", "review"]`，调用 `main()`。**b**：同上，`sys.argv = ["codeagent-lite", "demo", "--yes"]`。**c**：`inspect.signature(run)` 的参数名列表。**d**：子进程 `-c` 脚本把 stdout、stderr 换成 `StringIO`，设置含非法选项的 `sys.argv`，导入 `codeagent_lite.__main__`，最后打印两个缓冲区的 `repr` 和哨兵。**e**：同 a，参数改为 `demo` | a：`main()` 返回 int 类型的 3；stdout 含 `confirmation_unavailable`；两个流的 `encoding` 均为 `"utf-8"`；字节中没有 `b"\r"`。a、b、e 三例中 `main()` 的返回码、stdout 字节、stderr 字节，与把相同输入直接传给 `run()` 并写入 `TextIOWrapper(BytesIO(), encoding="utf-8", newline="\n")` 的结果逐一相同。b：返回 1，stdout 为空，stderr 为 `failed invalid_config\n`。c：`["argv", "stdin", "stdout", "stderr", "interactive"]`。d：退出码 0，输出 `'' ''` 和哨兵。e：返回 0，stdout 包含 `completed verified`，stderr 为空 | 读取字节前先对流调用 `flush()`，再取 `buffer.getvalue()`。`run()` 的调用使用独立的流对象，不复用 `main()` 的流 | `main()` 返回 None 或在内部调用 `sys.exit`；`main()` 不重新配置编码；`run()` 的签名被改动；导入模块时触发参数解析或输出 |
| TEST-08 | AC-08 | 默认测试 `test_piped_yes_never_executes_mark`。`patch.object(cli, "Memory", return_value=memory)`，其中 `memory.mark = Mock(wraps=memory.mark)`。`sys.argv = ["codeagent-lite", "review"]`，stdin 为含 `yes\n` 的内存流，`isatty()` 为假，调用 `main()`。另读取 `cli.parser()._option_string_actions` 的键集合 | 返回 3。stdout 含 `confirmation_unavailable`，不含 `includes_three`。`memory.mark.call_count == 0`。stdout 中匹配 `^\d+ turn=\d+ call=\d+ mark_reviewed \S+ executing ` 的行数为 0。选项集合恰为 `--model`、`--model-timeout`、`--search`、`--search-limit`、`--search-timeout` | 计数包装包住的是真实处理器，统计真实调用次数；`executing` 行数来自 `display()` 的真实输出 | 新增 `--yes` 或 `--approve` 之类选项；确认组件在非交互状态下仍接受 `yes`；先执行标记再返回 blocked |
| MAN-01 | AC-09 | 人工。逐项核对 spec.md P-06 列出的十六个文件（r4 为十四个，r5 补入 `docs/architecture.md` 和 `integration/test_install_cli.py`）和 plan.md“契约同步要点” | AGENTS.md 规则 3、10、16 与安装验收的实际边界一致；`docs/plan.md`、AGENTS.md 中不再出现“不添加……安装步骤”“无需安装本包”“打包发布不进入 v0.1 依赖图”；`docs/plan.md` 的发布清单逐一列出本目录四份文档；`docs/architecture.md` 接口表有 `main() → int` 一行，`run(...)` 一行仍称唯一装配函数；README 两份保留 DEMO、SUITE 两行，安装小节写明前提；`ci.yml` 的安装 Job 只执行 `integration/install_cli.py`，不引用 `live_model.py`、`live_bocha.py`；`docs/release-checklist.md` 含安装包内容和四组安装记录的核对项 | 对每个文件记录“已核对”及核对位置；用文本搜索证明三句旧表述零命中 | 只改 README 不改规则；`architecture.md` 仍只列 `run()`；发布清单用目录通配；CI 安装 Job 顺带执行真实模型测试；文档仍称安装不受支持 |
| TEST-10 | AC-10 | 安装验收。虚拟环境解释器以 `-I -c` 在 `outside/` 运行脚本：先 `import runpy`，记录 `S0 = set(sys.modules)`；设置 `sys.argv = ["codeagent-lite", "demo"]`；`runpy.run_module("codeagent_lite", run_name="__main__")` 并捕获 `SystemExit`；记录 `S1`；取 `S1 - S0` 的顶层名集合 | 顶层名集合中每个名称都在 `sys.stdlib_module_names` 中，或恰好等于 `codeagent_lite`。脚本把顶层名集合和不合格项写到 stdout 末尾的 `MODULE_CHECK` 行，由安装脚本解析 | 顶层名取 `name.partition(".")[0]`，用相等比较，不用前缀匹配。`-I` 保证当前目录不进入 `sys.path` | 运行时导入第三方包；安装了带依赖的 Wheel；检查误用 `startswith("codeagent_lite")` 放过 `codeagent_lite_extra` |
| TEST-11 | AC-11 | 安装验收。在 Windows + CPython 3.11、Windows + CPython 3.12、Linux + CPython 3.11、Linux + CPython 3.12 四组干净环境中，各自运行 `python integration/install_cli.py` | 四组各自输出 `PASS AC-01`、`PASS AC-02`、`PASS AC-04`、`PASS AC-06`、`PASS AC-10` 和 `RESULT PASS`，退出码 0。脚本首行记录平台和解释器版本。某一组输出 `BLOCKED` 时，该组记为阻塞而不是通过 | CI `install` Job 的矩阵日志，或四组手工运行记录。任何一组没有记录即记为未验证 | 只在一组环境验证就报告完成；脚本在某一组因路径或换行差异失败；把 `BLOCKED` 的环境计为通过 |

### 对 TEST-03 审计包装的说明

包装器是一条 `python -B -S -` 命令，脚本从标准输入读入，见下文。它的边界如下，实现者回传时须如实说明：

- 钩子装在运行测试套件的进程上。`test_demo_and_pipe`、`test_subprocess_failures` 启动的子进程不在钩子范围内；这些子进程运行的是同一份 CLI 代码，其中 demo 路径另由现有 `test_clean_import_and_demo` 在钩子下独立验证。
- 连接类事件包括 `socket.getaddrinfo`、`socket.gethostbyname`、`socket.connect` 和 `urllib.Request`。钩子对它们抛出异常，使责任用例直接报错。
- 文件清单比较排除根目录下的 `.git`、`.workbuddy-ai`、`.claude`、`.openidea`，这些目录由工具维护，与构建残留无关。

### 对 TEST-07 子例 d 的说明

哨兵用于区分“导入后正常继续”和“导入时调用了 `sys.exit(0)`”。后者退出码也是 0，但没有哨兵输出，因此能被识别。

## 条件性验证与能力边界

- 未决事项：无。spec.md 没有待确认项，本文件没有条件性验证。OPT-01 至 OPT-04 不进入本次验证。
- 已知追溯缺口：四文档检查脚本对 spec.md 报出七项来源未被需求分支引用的提示（SRC-02、03、04、08、11、12、13），已人工复核，不阻塞实现，详见 plan.md“已知追溯缺口”。
- CPython 3.13 的安装结果只计入非目标版本自测。本机使用 TEST-11 指定的平台和 CPython 版本，在干净环境中实际运行 `integration/install_cli.py`，可作为对应组的手工验收记录。
- 构建 Wheel 可联网获取 setuptools、使用本地构建包，或在预装构建工具后使用 `--no-build-isolation`。离线环境具备构建条件时按实测结果判定。因缺少构建条件无法执行时，受影响的组记为阻塞。
- AC-11 接受 CI `install` 矩阵日志或四组目标环境的手工验收记录。四组均满足 TEST-11 即判为通过，无需提交或推送。托管 CI 的运行状态单独记录，未运行时标注“未运行”。
- TEST-10 检查的是导入边界。第三方代码若被复制进 `codeagent_lite/` 包内部，顶层名仍是 `codeagent_lite`，TEST-10 发现不了。这一类情况只能由 TEST-06 的包内容核对和人工代码审阅（MAN-01 之外的常规审阅）发现。
- TEST-03 的“已有用例的断言和预期未被修改”不能由测试自身证明。首次实施前仓库尚无提交，实现者须在开工前记录现有文件的摘要，交回时证明 `test_context.py`、`test_gateway.py`、`test_ledger.py`、`test_providers.py`、`test_runtime.py` 的摘要未变，并列出 `test_cli.py` 中新增用例的名称。
- MAN-01 是人工检查，没有自动化证据。

### 建议命令

工作目录均为项目根目录。前两条可在断网、无密钥环境运行。

```text
python -B -S -m codeagent_lite demo
python -B -S -m unittest discover -s tests -p "test_*.py" -v
```

TEST-03 的审计包装（bash，Windows 用 Git Bash）：

```text
python -B -S - <<'EOF'
import sys, unittest
from pathlib import Path
blocked, spawned = [], []
def hook(event, args):
    if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.connect", "urllib.Request"):
        blocked.append(event)
        raise PermissionError(event)
    if event == "subprocess.Popen":
        value = args[1]
        spawned.append(value if isinstance(value, str) else " ".join(map(str, value)))
sys.addaudithook(hook)
def listing():
    skip = {".git", ".workbuddy-ai", ".claude", ".openidea"}
    return {str(p) for p in Path(".").rglob("*") if p.is_file() and p.parts[0] not in skip}
before = listing()
code = 0
try:
    unittest.main(module=None, argv=["unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"])
except SystemExit as exit:
    code = exit.code or 0
forbidden = [a for a in spawned if any(w in a for w in ("pip", "setup.py", "build", "install"))]
residue = listing() - before
print("AUDIT sockets=%d popen=%d forbidden=%d residue=%d" % (len(blocked), len(spawned), len(forbidden), len(residue)))
sys.exit(1 if blocked or forbidden or residue else code)
EOF
```

安装验收（可使用本地构建包或联网获取 setuptools，临时资源用完即清理）：

```text
python integration/install_cli.py
python integration/install_cli.py --no-build-isolation
```

第二条只在当前解释器已安装 setuptools 68 及以上版本（低于 70.1 还需 wheel） 时可用。任选一种方式执行安装验收。AC-06 还须按下方 TEST-06 判据核对首次生成、重复覆盖和失败保护。

### TEST-06 的 Wheel 写入判据

目标文件为 `dist/codeagent_lite-0.1.0-py3-none-any.whl`。在独立副本中执行验收，每轮开始前和脚本退出后分别记录 `dist/` 的文件名及 SHA-256。其他文件保持不变，验收结束后不应留下暂存文件。

- 构建后、写入前均须核对完整文件名。使用带构建编号的 Wheel 做反向对照，验收应失败，不能追加标签、改名发布或覆盖原件。
- 临时源码仅含 `pyproject.toml`、`README.md`、`LICENSE` 和 `codeagent_lite/*.py`。METADATA 的非空正文应与 README.md 一致，统一 CRLF/LF 并忽略末尾换行。唯一的 License 字段与 LICENSE 比较时折叠空白。许可证文件位于发行元数据目录下的 `licenses/LICENSE` 或 `LICENSE`，只能有一份，逐字节相同。正文、字段及文件分别用缺失或内容不符的样本验证。

| 情况 | 验收结果 | 文件核对 |
|---|---|---|
| 首次运行，目标文件不存在 | `RESULT PASS`，退出码 0 | 仅生成目标文件，SHA-256 与本轮 `PASS AC-06` 输出一致 |
| 重复运行，目标文件已存在 | `RESULT PASS`，退出码 0 | 原子覆盖同名文件，不追加构建标签，不另存旧副本。文件清单不变，目标文件的 SHA-256 与本轮输出一致 |
| 验收失败或阻塞 | `RESULT FAIL` 或 `RESULT BLOCKED`，退出码非零 | 已有目标文件的路径和 SHA-256 均不变。若原先没有目标文件，运行后仍不存在 |

两次成功构建可能得到相同的摘要。用 `python -B -S -m unittest -v integration.test_install_cli` 在隔离目录中以不同的新旧字节验证覆盖，并模拟替换失败，确认原件完整。这组回归用例不替代真实安装。

成功写入以 `os.replace` 返回为准。分别让 `PASS AC-06` 和 `RESULT PASS` 的标准输出写入失败，检查标准错误上的补发内容、退出码 0 和新文件字节。另用真实子进程在成功输出前关闭管道，确认解释器退出码仍为 0，无回溯或异常原文。两路日志都不可用时须另行取证，不能仅凭退出码补记通过。

## 实现者回传格式

每项报告验证 ID、测试全名或人工步骤、最终版本、环境（平台与解释器版本）、实际命令、预期与实测、状态和可复核的脱敏证据位置。用回复或任务已有报告承载，不用重写设计来匹配现状。状态按下列规则填写：

- 判据被证据否定为失败。外部条件缺失为阻塞。漏项、跳过、空跑、待复核或证据层级不足为未验证。判据与最终证据相符才是通过。
- 同一 AC 的多个必需子例全部通过，该 AC 才算通过。
- 自测结论与独立验收分开写。安装验收在 CPython 3.13 上的通过只写为“非目标版本自测”。
