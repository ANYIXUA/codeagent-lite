# Plan · CLI 封装：可安装、可分发、可跨目录调用（CodeAgent Lite v0.1）

基线：cli-01-r6

以同目录 spec.md 为要求依据，四份文档记录同一版本。本目录的 P、T、TEST、MAN 编号只在本目录内有效，与 `docs/plan.md`、`docs/tasks.md`、`docs/tests.md` 中的同号编号无关；AC 编号一律指本目录 spec.md 的 AC-01 至 AC-11。P-01 至 P-06 沿用 spec.md“设计方案”各节的编号和含义。

本文件记录设计。首次实施前的仓库状态保留作对照。每次验收须单独记录实际版本、命令和结果。

## 影响面和方案

### 首次实施前的入口、调用链与测试（r4）

- 进程入口只有一个：`codeagent_lite/__main__.py` 末尾的 `__main__` 守卫（第 100 至 102 行）。它对 `sys.stdout`、`sys.stderr` 调用 `reconfigure(encoding="utf-8", newline="\n")`，再以 `sys.argv[1:]`、标准流和 `sys.stdin.isatty()` 调用 `run()`。模块中没有 `main()`。
- 调用链：守卫 → `run()` → `parser().parse_args()` → 组装 `SimulatedModel` 或 `LiveModel`、`OfflineSearch` 或 `Bocha`、`ToolPolicyGateway(definitions(Memory(...), search))`、`Confirm`、`AgentRuntime` → `display()` 打印账本视图并返回退出码。
- 处理器边界：`Memory.mark` 只经 `ToolPolicyGateway._execute` 调用，进入处理器前先写 `executing` 事件（`gateway.py` 第 104 行）。这是 AC-08 的观测点。
- 现有默认测试 `tests/test_cli.py`：`Commands.test_demo_and_pipe`（子进程 demo 两次逐字节比较、管道 `yes` 下 review 返回 3）、`test_options_and_bad_config`（选项集合与 `--yes` 等被拒）、`test_confirmation_and_recheck`（计数包装 `Memory.mark`，非交互传入 `yes` 时调用 0 次）、`Offline.test_clean_import_and_demo`（审计钩子下运行 demo，仓库快照前后一致）、`test_documented_commands`（README 两份与 `ci.yml` 须逐行包含 `python -B -S -m codeagent_lite demo` 和默认测试命令）。
- 仓库事实：没有 `pyproject.toml`、`.gitignore`；分支 master 尚无提交，全部文件未跟踪；`.github/workflows/ci.yml` 只有一个 `verify` Job，使用固定版本的动作和 2×2 矩阵（windows-latest、ubuntu-latest × 3.11、3.12）；`integration/` 下只有 `live_model.py`、`live_bocha.py`。

### 不变接口（实现不得改动）

| 对象 | 现状 |
|---|---|
| `run(argv, stdin, stdout, stderr, interactive) → int` | 唯一装配函数，签名、行为不变 |
| `parser()` 的选项集合 | `--model`、`--model-timeout`、`--search`、`--search-limit`、`--search-timeout`，`add_help=False`，`allow_abbrev=False` |
| 退出码表、`display()` 输出格式、`Confirm.ask` 的判定 | 不变 |
| `contracts`、`context`、`gateway`、`ledger`、`providers`、`runtime`、`tools`、`demo`、`__init__.py` | 不修改 |
| README 两份与 `ci.yml` 中的 DEMO、SUITE 两行 | 逐字保留，否则现有 `test_documented_commands` 失败 |
| `tests/test_cli.py` 中已有用例的断言和预期 | 不修改，只允许新增用例 |

### 方案表

| 方案 | 关联分支 | 实现思路及实际位置 | 接口、数据、兼容性与风险 |
|---|---|---|---|
| P-01 | REQ-05, REQ-06 | 新增根目录 `pyproject.toml`，内容按 spec.md P-01 的示意；新增根目录 `.gitignore`，排除 `dist/`、`build/`、`*.egg-info/` | 只在构建时使用 setuptools；`dependencies = []`；`packages = ["codeagent_lite"]` 为显式列表，不写 `packages = find:`。`[project.scripts]` 指向 `codeagent_lite.__main__:main`，因此依赖 P-02 |
| P-02 | REQ-02, REQ-07, REQ-08 | 修改 `codeagent_lite/__main__.py`：把守卫内两步提取为 `main() → int`，守卫改为 `sys.exit(main())` | `main()` 无参数，从 `sys.argv`、`sys.stdout`、`sys.stderr`、`sys.stdin` 取值，与现有守卫完全相同。`run()` 不动。模块被当作普通模块导入时仍不产生输出、不调用 `sys.exit` |
| P-03 | REQ-01, REQ-04, REQ-06, REQ-10 | 新增 `integration/install_cli.py`：前置检查 → 白名单复制 → 构建 Wheel → 校验包内容 → 无 pip 的虚拟环境 → 离线安装 → 验收 → 清理并核对仓库 → 最后写入 `dist/` | 只用标准库；子进程只有 pip、venv 和被测 CLI；构建和安装使用系统临时目录，`finally` 中清理。仓库核对通过后，在 `dist/` 内暂存 Wheel，首次生成，重复通过后原子覆盖同名文件，失败时保留原件 |
| P-04 | REQ-03, REQ-05, REQ-07, REQ-08 | 修改 `tests/test_cli.py`：新增三个离线用例，分别核对 pyproject 声明、`main()` 与 `run()` 等价、非交互管道下标记从不执行 | 不构建、不安装、不联网；进程内用 `TextIOWrapper(BytesIO())` 替换标准流 |
| P-05 | REQ-01, REQ-02, REQ-04, REQ-06, REQ-10, REQ-11 | 修改 `.github/workflows/ci.yml`：新增 `install` Job，矩阵与 `verify` 相同，只执行 `python integration/install_cli.py` | 复用 `verify` 已固定的两个动作版本，不新增动作；不执行 `live_model.py`、`live_bocha.py`；权限仍为 `contents: read` |
| P-06 | REQ-09 | 按 spec.md P-06 的十六个文件同步契约文本（r4 为十四个，r5 补入 `docs/architecture.md` 和 `integration/test_install_cli.py`）。具体措辞见下文“契约同步要点” | 人工检查 MAN-01。只改文档与规则文字，不改行为。AGENTS.md 规则 3、10、16 须在首个实现任务之前同步，见“依赖顺序” |

### P-02 细节：`main()` 的形状

```text
def main() → int:
    对 sys.stdout、sys.stderr 调用 reconfigure(encoding="utf-8", newline="\n")
    返回 run(sys.argv[1:], sys.stdin, sys.stdout, sys.stderr, sys.stdin.isatty())

if __name__ == "__main__":
    sys.exit(main())
```

- 入口脚本由 pip 生成，调用 `codeagent_lite.__main__:main`，此时模块以普通模块身份导入，守卫不触发。
- `python -m codeagent_lite` 走守卫，两条路径执行同一函数。AC-02 用第三例（stderr 非空）比较两种入口的 stderr 字节，可以抓住只重新配置 stdout、漏掉 stderr 的实现。
- `main()` 不负责 flush，与现状一致：退出时由解释器刷新。进程内测试在读取字节前自行 flush。

### P-03 细节：`integration/install_cli.py` 的流程

仓库根目录取 `Path(__file__).resolve().parents[1]`，不依赖当前工作目录，便于在临时副本上做反向对照。

0. 前置检查。用 `importlib.metadata.version` 读取运行脚本的解释器中 pip 的版本，低于 22.3 时输出 `BLOCKED pip>=22.3 required` 并以非零退出，不创建任何临时资源。使用 `--no-build-isolation` 时，还要求该解释器已安装 setuptools 68 或以上版本；setuptools 低于 70.1 时还要求已安装 `wheel`，否则同样输出 `BLOCKED`。环境不满足时明确报告，**不自动降级为自带 pip 的虚拟环境**，以免改变 AC-01 的判据。
1. 记录平台、`sys.version`、解释器路径，以及原仓库文件清单 L0。L0 包含根目录的全部文件，以及 `codeagent_lite/`、`tests/`、`integration/`、`docs/`、`.github/` 下的全部文件。只记录相对路径和摘要，不输出内容。`dist/` 不计入 L0、L1，单独记录其文件清单。
2. 用 `tempfile.mkdtemp(prefix="codeagent-lite-install-")` 建立临时根，下设 `src/`、`out/`、`venv/`、`outside/`。
3. 白名单复制 `pyproject.toml`、`README.md`、`LICENSE` 和 `codeagent_lite/*.py` 到 `src/`。保留文件字节，排除缓存。
4. 构建：`[sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-input", "--disable-pip-version-check", "-w", out, src]`。默认使用构建隔离，可联网获取 setuptools 或指定本地构建包。提供唯一可选参数 `--no-build-isolation`，要求当前解释器已安装 setuptools（建议 70.1 以上，自带 `bdist_wheel`）。
5. 构建目录中只允许一个 Wheel。打开前严格核对完整文件名，拒绝构建标签及其他平台名。按 TEST-06 校验包结构、依赖、README 正文、License 字段和许可证文件，再创建验收环境。
6. 创建虚拟环境：`[sys.executable, "-m", "venv", "--without-pip", venv]`。随后确认其 site-packages 中没有任何 `*.dist-info`，以此落实“不含第三方包”。
7. 安装：`[sys.executable, "-m", "pip", "--python", <venv 解释器>, "install", "--no-index", "--no-deps", <Wheel>]`。pip 来自运行脚本的解释器，不进入虚拟环境。
8. 验收 AC-01、AC-02、AC-04、AC-10，步骤见 tests.md。启动被测命令时统一清除环境变量 `PYTHONPATH`、`PYTHONHOME` 和全部 `CODEAGENT_LITE_*`。
9. 验收全部通过后，把已校验的 Wheel 读入内存暂存，不在此时写入仓库。
10. `finally` 中删除临时根，核对它已不存在；再次记录原仓库文件清单 L1，与 L0 比较。
11. 第 10 步通过且 `dist/` 清单未变后，再次检查文件名并预先计算 SHA-256。在 `dist/` 内暂存 Wheel，读回核对字节和目录清单。用 `os.replace` 将暂存文件写入 `dist/codeagent_lite-0.1.0-py3-none-any.whl`。首次生成该文件，重复验收通过后原子覆盖同名文件，不追加构建标签。`os.replace` 成功即完成写入。失败或阻塞时保留原文件，原先不存在则不生成。若暂存文件清理失败，同时报告原始错误与清理错误。
12. 每项检查输出一行 `PASS <AC 编号> <名称>` 或 `FAIL <AC 编号> <名称>: <原因>`；环境不满足输出 `BLOCKED <原因>`。最后一行 `RESULT PASS`、`RESULT FAIL` 或 `RESULT BLOCKED`。退出码 0 仅表示全部通过。pip 的输出不回显；失败时只输出脱敏后的末尾若干行，URL 中的用户名和口令须被掩盖。 写入完成后输出文件名、SHA-256 和最终状态。若写成功日志时标准输出失效，尝试写到标准错误，避免解释器退出时再次刷新损坏的系统流。两路都失效时不能保证日志送达，仍保持成功退出码。日志缺失的运行按证据要求另行复核。

### P-04 细节：新增的默认用例

| 用例名（加在 `tests/test_cli.py`） | 对应 | 观测点 |
|---|---|---|
| `test_pyproject_declaration` | AC-05 | `tomllib` 读取根目录 `pyproject.toml` 的四个声明 |
| `test_main_matches_run` | AC-07 | 用 `patch.object` 替换 `sys.argv`、`sys.stdin`、`sys.stdout`、`sys.stderr`，分别调用 `main()` 和 `run()`，比较返回值与两路字节 |
| `test_piped_yes_never_executes_mark` | AC-08 | 选项集合；`Mock(wraps=Memory.mark)` 的调用次数；输出中 `mark_reviewed` 的 `executing` 行数 |

`main()` 的标准流用 `TextIOWrapper(BytesIO(), encoding="ascii")` 构造，返回后断言 `encoding == "utf-8"`，这样即使输出全是 ASCII 也能证明重新配置发生过。

### 契约同步要点（P-06 的具体措辞，供实现者采用）

| 文件 | 同步内容 |
|---|---|
| AGENTS.md 规则 3 | 改为：不添加第三方运行时依赖或 SDK；允许在构建时使用第三方构建工具（当前为 setuptools）；安装与构建步骤只由 `integration/install_cli.py` 和 README 的安装小节描述 |
| AGENTS.md 规则 10 | 追加四条边界：默认测试不构建、不安装、不联网；安装验收脚本允许启动构建和安装所需的子进程，独立于默认测试执行；真实模型及博查集成测试继续排除在默认测试和 CI 之外；CI 可以通过单独的 Job 显式执行安装验收脚本 |
| AGENTS.md 规则 16 | 追加例外：安装验收脚本在系统临时目录中创建临时构建目录和临时虚拟环境，用完即清理 |
| docs/spec.md | 新增“可安装、可分发、可跨目录调用”的需求分支和验收条件，新增一条设计决策说明 setuptools 只用于构建，引用本目录 spec.md；编号在实现时确定，基线同步升级 |
| docs/plan.md | 更新“无需安装本包”“打包发布不进入 v0.1 依赖图”两句；计划目录和最终发布文件清单加入 `pyproject.toml`、`.gitignore`、`integration/install_cli.py`、`.github/workflows/ci.yml`，并逐一列出本目录的 `spec.md`、`plan.md`、`tests.md`、`tasks.md` 四个文件，不写目录通配，避免以后新增的临时文件自动进入发布范围 |
| docs/architecture.md（补充项） | 在“接口与数据所有权”表中 `run(...)` 一行之前增加一行：`main() → int`，两种启动方式共用的进程入口，配置标准流，取得命令行参数和终端状态，调用 `run()` 并返回退出码。`run(...)` 一行保持“唯一装配函数”的表述不变 |
| docs/tasks.md、docs/tests.md | 各增加本需求的任务和测试设计，引用本目录 |
| docs/release-checklist.md | 文件清单的描述改为包含本目录文档；增加“安装包内容核对”和“安装验收四组记录”两个核对项 |
| README.md、README.zh-CN.md | 在源码运行方式之后增加安装小节：前提是 pip，构建需要联网获取 setuptools 或预先安装；命令 `python -m pip install .`；安装后在任意目录运行 `codeagent-lite demo`。DEMO、SUITE 两行原样保留 |

三种清单的边界：

| 清单 | 是否包含本目录四份文档 |
|---|---|
| Git 版本管理 | 包含 |
| 公开仓库最终发布文件清单 | 包含，公开前完成内容审查 |
| Wheel 安装包 | 不包含，与 `tests/`、`integration/` 一样被 `packages` 排除在外 |

以后其他功能的规格沿用这种组织方式：放在 `docs/specs/<编号-主题>/`，逐一列入发布清单，不进入 Wheel。

### 依赖顺序与取舍

依赖顺序：P-06 中的 AGENTS.md 规则 3、10、16 → P-01 → P-02 → P-04 → P-03 → P-05，P-06 的其余文档最后收口。规则同步排在最前，因为规则 3“不添加……安装步骤”在新增 `pyproject.toml` 时就已不成立，规则 16 的临时目录例外在构建前必须生效。P-01 的入口引用 `main`，所以 P-02 必须先于任何构建。

| 决策点 | 候选 | 选择与代价 | 重新考虑的条件 |
|---|---|---|---|
| 虚拟环境如何做到“不含第三方包” | 甲：`python -m venv`，自带 pip；乙：`--without-pip`，用外部 pip 的 `--python` 安装 | 选乙。虚拟环境中没有任何发行包，与 spec 原文一致。代价是外部 pip 须为 22.3 以上（pip 的 `--python` 选项自该版本起支持）；目标环境的 ensurepip 和 CI 均满足 | 外部 pip 低于 22.3 时脚本输出 `BLOCKED`，不降级为方案甲，因为那会改变 AC-01“不含第三方包”的前提 |
| 构建位置 | 甲：直接在仓库构建；乙：白名单复制到临时目录 | 选乙。仓库不产生 `build/`、`*.egg-info`，AC-06 的清单比较才有意义 | 无 |
| setuptools 版本来源 | 甲：构建隔离，联网下载；乙：`--no-build-isolation`，预先安装 | 默认甲，乙作为可选参数。两者都在 spec.md P-03 的允许范围内 | 无 |
| CI 安装 Job 是否等待 `verify` | 甲：并行；乙：`needs: verify` | 选乙，默认测试失败时不浪费联网构建 | 无 |

以上都属于可调整的实现手段。不可自行更改的行为契约是 spec.md 的 AC-01 至 AC-11 和“不变接口”表。

## 验证与回退

- 独立观测位置：`Memory.mark` 的调用次数（处理器边界）；账本视图中的 `executing` 行（分派边界）；虚拟环境中 `sys.modules` 的增量（导入边界）；Wheel 的文件名列表和 METADATA 文本（分发物）；仓库与仓外目录的文件清单（副作用）；子进程的退出码、stdout、stderr 字节（外部行为）。
- 真实与模拟边界：默认测试全部使用内存流和真实的 `python` 子进程，不触网。安装验收使用真实的 pip、venv 和 Wheel，只有获取 setuptools 需要联网。AC-08 的处理器计数由 `unittest.mock.Mock(wraps=...)` 产生，统计的是对真实处理器的调用次数，不是模拟返回值。
- 可安全运行的本地命令：见 tests.md“建议命令”。默认测试可在断网、无密钥环境运行；`integration/install_cli.py` 可联网获取 setuptools 或使用本地构建工具，并在系统临时目录创建和删除文件。
- 结果核对按 TEST-06 执行。仅当各项验收通过、临时根已删除且 L1 与 L0 一致时才能写入正式 Wheel。成功后独立核对文件名和本轮 SHA-256。`FAIL` 或 `BLOCKED` 时，目标文件的存在状态和原有内容均须保持不变。
- 回退时以本轮变更前的文件为准。仅回退本轮修复时，恢复安装脚本、独立回归套件及配套文档，保留已有项目元数据、许可证和 `dist/`。如需撤回整个 001，还须恢复原入口守卫、`tests/test_cli.py` 的原用例、CI 工作流、规则和文档，逐项核对新增的打包文件和两个安装验收文件。保留后续独立修改及本地忽略规则，不批量删除。
- 依赖未决项的方案：无。spec.md 当前没有未决事项，也没有条件性选择。

## 评审记录

来源：本会话用户第七条消息。基线当时保持 cli-01-r4，spec.md 不改，以下决定记录在本文件。

r6 补入标准文件名两次检查、README 和许可证校验、原子替换后的日志处理。历史决定如下。

r5（2026-12-30）：实现完成后同步本目录四份文档，内容见 spec.md 开头的“r5 修订内容”。P-06 的同步对象由十五个文件增至十六个，新增 `integration/test_install_cli.py`。

| 事项 | 决定 | 落点 |
|---|---|---|
| `docs/architecture.md` 是否同步 | 同步，作为实现阶段的补充文档工作 | P-06、契约同步要点、T-07、MAN-01 |
| 四份设计文档是否进入发布清单 | 全部纳入，逐一列名；排除在 Wheel 之外 | P-06、契约同步要点、MAN-01 |
| 外部 pip 版本不足 | 明确报告环境不满足，不自动降级 | P-03 第 0 步、TEST-01 |
| 正式 Wheel 的写入时机 | 清理临时资源和仓库核对通过后，首次生成，重复通过后同名覆盖，失败或阻塞时保留原件 | P-03 第 9 至 11 步、TEST-06 |
| AGENTS.md 规则调整时机 | 在首个实现任务之前同步规则 3、10、16，T-07 再统一核对全部文档 | 依赖顺序、T-00a、T-07 |

### 已知追溯缺口

Skill 自带的四文档检查脚本对 spec.md 报出七项提示：下列来源没有被任何需求分支引用。用户已人工复核，判定为已知追溯缺口，下次基线升级时修正，不阻塞当前实现，也不为让检查脚本通过而生硬地增加需求分支。

| 来源 | 内容 | 复核结论与后续处理 |
|---|---|---|
| SRC-02 | 本轮只出设计稿 | 设计阶段约束 |
| SRC-03 | 依赖与安装限制 | 实际行为约束，下次关联 REQ-05、REQ-09 |
| SRC-04 | 保留源码运行 | 实际行为约束，下次关联 REQ-03、REQ-09 |
| SRC-08 | 输出稳定与脱敏 | 实际行为约束，下次关联 REQ-02、REQ-03 |
| SRC-11 | 真实集成测试隔离 | 实际行为约束，下次关联 REQ-09 |
| SRC-12 | Git 操作授权 | 交付约束 |
| SRC-13 | 许可证与发布限制 | 发布约束 |
