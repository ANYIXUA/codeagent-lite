# Tasks · CLI 封装：可安装、可分发、可跨目录调用（CodeAgent Lite v0.1）

基线：cli-01-r6

## 给接手实现者

请先独立核对用户原文（见同目录 spec.md 的来源表）、同目录四份文件、仓库规则（AGENTS.md）、当前分支与已有差异，并记录设计缺口。仅在用户授权的范围内实现。不得为了通过测试而降低 tests.md 的判据、删减用例或把待确认项当成需求。设计冲突只暂停受影响的任务，继续无争议的部分。

本目录的 T 编号只在本目录内有效，与 `docs/tasks.md` 的 T-01 至 T-11 无关。AC 编号指本目录 spec.md。

执行约束：

1. 原始需求是 spec.md 的 SRC-01、SRC-16、SRC-17。需求基线 cli-01-r6。待决事项：无。
2. 首次实施前仓库没有提交，T-00 用逐文件摘要建立基线。后续修复须另记起点提交、工作区差异和最终摘要，保留历史证据。未经用户明确要求，不提交、不推送、不打标签、不创建远端。
3. 只修改本仓库内的文件。唯一的例外是 `integration/install_cli.py` 在系统临时目录中创建并清理临时资源；该例外须在 T-00a 写入 AGENTS.md 规则 16，早于任何构建。
4. 不修改 `run()` 的签名和行为，不修改 Agent 核心模块，不新增命令、选项或环境变量，不拆分 `cli.py`。
5. 人工确认不可绕过。不得为安装入口或测试添加任何跳过、预置或自动确认的手段。
6. 默认测试不构建、不安装、不联网。`integration/install_cli.py` 独立于默认测试，默认测试命令不得发现它。
7. README 两份与 `.github/workflows/ci.yml` 中 DEMO、SUITE 两行须逐字保留。
8. 按 tests.md 先写独立测试，确认失败是因为目标行为缺失，再做最小实现。导入失败、环境异常、空跑都不算红灯。已有行为若基线即通过，保留通过证据，不人为制造红灯。
9. 按 T-00、T-00a、T-01 至 T-08 的依赖顺序逐组执行。T-00a 把 AGENTS.md 规则 3、10、16 同步到位后再开始实现；T-07 再统一核对其余文档。每组完成后运行默认测试命令，记录用例名和结果。

## TDD 工作项

| 任务 | 关联分支 | 操作与具体位置 | 依据及完成条件 | 依赖 |
|---|---|---|---|---|
| T-00 | REQ-03 | 基线核对。记录 `git status --short`、`git log --oneline -5` 的实际输出；对 `codeagent_lite/`、`tests/`、`integration/`、`docs/`、根目录文件逐一计算 SHA-256 并保存到报告中；运行默认测试命令和两次 demo，记录发现数与两次 stdout 是否相同 | 报告中有基线记录。默认测试无失败、错误或跳过。若基线本身不通过，停止并报告，不进入后续任务 | 无 |
| T-00a | REQ-09 | 按 plan.md“契约同步要点”修改 AGENTS.md 规则 3、10、16。规则文本描述的是本次已确认的目标状态，因此先于实现写入 | AGENTS.md 不再禁止安装步骤，写明允许第三方构建工具、继续禁止第三方运行时依赖；规则 10 含四条边界；规则 16 含安装验收脚本对系统临时目录的例外。默认测试命令仍通过 | T-00 |
| T-01 | REQ-05, REQ-06 | 在 `tests/test_cli.py` 新增 `test_pyproject_declaration`（TEST-05）。红灯后新增根目录 `pyproject.toml`，内容按 spec.md P-01；新增根目录 `.gitignore`，至少包含 `dist/`、`build/`、`*.egg-info/` | 红灯原因须是“pyproject.toml 不存在”，由用例中第一个断言给出，不能是 `tomllib.TOMLDecodeError` 之类的异常。绿灯后 `test_pyproject_declaration` 通过。`.gitignore` 的核对在 T-05 中完成 | T-00a |
| T-02 | REQ-07, REQ-02 | 新增 `test_main_matches_run`（TEST-07 的 a 至 e 五个子例）。红灯后修改 `codeagent_lite/__main__.py`：提取 `main() → int`，守卫改为 `sys.exit(main())`，见 plan.md P-02 | 红灯原因须是 `cli` 没有 `main` 属性。绿灯后 `test_main_matches_run` 通过，`test_demo_and_pipe`、`test_subprocess_failures`、`test_clean_import_and_demo` 保持通过。`run()` 的签名与原文相同 | T-01 |
| T-03 | REQ-08 | 新增 `test_piped_yes_never_executes_mark`（TEST-08），核对选项集合、`Memory.mark` 的真实调用次数和 `executing` 行数 | 预期基线即通过，记录为既有行为证据。若失败，说明现有实现存在绕过确认的缺陷，停止并报告，不得修改用例 | T-02 |
| T-04 | REQ-03 | 运行两次 demo 并比较 stdout 字节；运行 tests.md 中的审计包装命令（TEST-03）；核对 T-00 保存的摘要，`test_context.py`、`test_gateway.py`、`test_ledger.py`、`test_providers.py`、`test_runtime.py` 五个文件未变 | 默认测试发现数比 T-00 增加三个，无失败、错误或跳过。包装器输出 `sockets=0 forbidden=0 residue=0`，退出码 0 | T-03 |
| T-05 | REQ-01, REQ-02, REQ-04, REQ-06, REQ-10 | 新增 `integration/install_cli.py`，按 plan.md P-03 的十二步实现，把 Wheel 校验写成可单独调用的纯函数。先做反向对照：用手工构造的 zip 调用该函数，一个含 `tests/test_x.py`，一个 METADATA 含 `Requires-Dist: requests`，两者都须被拒绝。按 TEST-06 补做带标签、随包文档缺失或篡改、替换后日志故障的回归，再在仓库的干净副本中连续运行两次安装脚本（TEST-01、TEST-02、TEST-04、TEST-06、TEST-10），并执行 `integration.test_install_cli` 回归测试 | 反向对照的两例都被拒绝。前置检查：外部 pip 低于 22.3 时输出 `BLOCKED`，不创建临时资源，不降级。正向运行输出全部 `PASS` 行和 `RESULT PASS`，退出码 0；临时根已删除且 L0 与 L1 一致后才写入 `dist/`。首次生成 Wheel，重复通过后同名原子覆盖，不追加构建标签。严格匹配文件名，核对 README、License 字段及 LICENSE 文件，按 TEST-06 核对每轮摘要，失败或阻塞时保留原件，原先不存在则不生成。当前解释器版本写入报告；不是 3.11 或 3.12 时注明“非目标版本自测” | T-04 |
| T-06 | REQ-11 | 修改 `.github/workflows/ci.yml`：新增 `install` Job，`needs: verify`，矩阵与 `verify` 相同，复用 `verify` 已固定的 `actions/checkout` 和 `actions/setup-python` 版本，只运行 `python integration/install_cli.py` | 工作流仍是 `permissions: contents: read`。DEMO、SUITE 两行原样保留，`test_documented_commands` 通过。本地静态核对工作流配置，托管 CI 的运行状态单独记录。AC-11 由 T-08 按 TEST-11 判定，可采用四组目标环境的手工验收记录 | T-05 |
| T-07 | REQ-09 | 按 spec.md P-06 的十六个文件和 plan.md“契约同步要点”，修改 docs/spec.md、docs/plan.md、docs/tasks.md、docs/tests.md、docs/release-checklist.md、README.md、README.zh-CN.md；在 `docs/architecture.md` 接口表中 `run(...)` 一行之前补充 `main() → int` 一行；核对 `integration/test_install_cli.py` 可按 tests.md 单独运行。T-00a 已完成的 AGENTS.md 在此一并复核 | 十六个文件逐一完成 MAN-01。三句旧表述零命中。`docs/plan.md` 的发布清单逐一列出本目录四份文档。默认测试命令仍通过 | T-06 |
| T-08 | REQ-03, REQ-11 | 最终回归：再次运行两次 demo、默认测试命令、审计包装命令和 `integration/install_cli.py`；核对 T-00 的摘要和新增文件清单，按 TEST-06 记录 `dist/` 文件名和 SHA-256，整理交回材料 | 全部命令的实际结果写入报告。AC-01、AC-02、AC-04、AC-06、AC-10 在当前环境有通过记录；AC-11 依据 CI `install` 矩阵日志或四组目标环境的手工验收记录判定。四组均满足 TEST-11 才通过。各组应对应本轮文件，旧提交的 CI 与本轮手工验收分开记录。逐组记录结果，缺少记录的组记为未验证，`BLOCKED` 记为阻塞，`FAIL` 记为失败 | T-07 |

### 任务与验收条件的对应

| 验收条件 | 承担的任务 | 验证 ID | 证据类型 |
|---|---|---|---|
| AC-01 | T-05 | TEST-01 | 安装验收 |
| AC-02 | T-02、T-05 | TEST-02 | 默认测试（源码入口行为）加安装验收（两种入口比较） |
| AC-03 | T-00、T-04、T-08 | TEST-03 | 默认测试加审计包装命令 |
| AC-04 | T-05 | TEST-04 | 安装验收 |
| AC-05 | T-01 | TEST-05 | 默认测试 |
| AC-06 | T-01、T-05 | TEST-06 | 安装验收 |
| AC-07 | T-02 | TEST-07 | 默认测试 |
| AC-08 | T-03 | TEST-08 | 默认测试 |
| AC-09 | T-00a、T-07 | MAN-01 | 人工 |
| AC-10 | T-05 | TEST-10 | 安装验收 |
| AC-11 | T-06、T-08 | TEST-11 | CI `install` 矩阵日志或四组目标环境的手工验收记录 |

### 停止条件

出现下列任一情况时暂停受影响的任务，在报告中说明，不自行扩大范围：

- 默认测试在基线上就不通过，或新增用例的红灯不是因为目标行为缺失。
- 外部 pip 低于 22.3，或使用 `--no-build-isolation` 而构建依赖不全。脚本输出 `BLOCKED`，记为阻塞并报告，不改用自带 pip 的虚拟环境。
- 安装验收在目标解释器上失败，且原因指向 pyproject 声明或 `main()` 之外的设计缺口。
- 需要修改 `run()`、Agent 核心模块、退出码表或输出格式才能通过某项检查。
- 需要提交、推送或联网执行真实模型、博查调用。

## 交回

提供最终版本标识（没有提交时提供 T-00 摘要与交回时摘要的对比）、变更文件、每个任务的红灯原因与修复、具体测试名和执行记录、安装验收的完整 `PASS`、`FAIL` 行、平台与解释器版本、跳过、失败和未验范围、已知风险和 Git 状态。标明哪些证据来自非目标版本或模拟。无需为了交付而擅自提交。请在回复中交回自测证据，保留原始设计供独立验收。
