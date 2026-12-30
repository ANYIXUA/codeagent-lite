# Spec · CLI 封装：可安装、可分发、可跨目录调用（CodeAgent Lite v0.1）

基线：cli-01-r6

r6 保留 AC-01 至 AC-11。P-01 同步项目说明、README 与许可证声明。P-03、AC-06 明确标准文件名、元数据核验和原子替换后的日志处理。四组目标环境可用手工记录或 CI 矩阵验收。下文历史来源和初始仓库状态按当时记录保留。

r5 修订内容（2026-12-30，实现完成后的同步，不改变 AC-01 至 AC-11 的判据）：P-03 和 AC-06 写明正式 Wheel 的写入规则，即首次通过时生成，重复通过时原子覆盖同名文件，失败或阻塞时保留原件；P-06 补入 `docs/architecture.md` 和 `integration/test_install_cli.py` 两项实现阶段新增的同步对象，docs/plan.md 一行改为列出本目录四份文档。r5 之后四份文档再次同版，AC 编号、TEST 编号和 T 编号不变。

状态：无未决事项。构建后端、入口整理深度、命令名与版本、并入主规格的方式已由用户确认；CI 显式执行安装验收、Wheel 产物目录在仓库内并由 .gitignore 排除、本 spec 文件留在当前目录，也由用户确认，见“待确认与建议”。原始请求见下方来源表。首次实施前的仓库基线：分支 master，尚无提交，全部文件未跟踪。r4 阶段只修改本文件，不创建 pyproject.toml，不修改代码、测试和既有文档，也不运行测试、构建或安装。

r4 修订内容（依据用户第四条消息）：AC-05 改为增量模块检查并精确匹配项目包根名；AC-02 明确两个入口各自的工作目录和解释器；AC-05 的元数据检查按对象拆分为默认测试和独立安装验收；AC-08 补充管道输入下处理器未被调用的观测，新增 AC-10、AC-11；纠正对 AGENTS.md 规则 9、10 的两处引用；P-06 同步范围按本轮决策更新。

## 原文与适用契约

| 来源 | 原文或准确摘录 | 类型与出处 |
|---|---|---|
| SRC-01 | 将 CodeAgent Lite 封装为可安装、可分发、可跨目录调用的轻量级 Python CLI，保留原有源码运行方式及 Agent 核心行为，保持零第三方运行时依赖。 | 用户原文，本会话第二条消息。本次要求的唯一新需求 |
| SRC-02 | 先不要动代码，把CLI封装的具体设计方案和验收标准写成一份spec，发给我看看 | 用户原文，本会话第一条消息。本轮未被撤销，仍然只交付 spec |
| SRC-03 | 不添加第三方依赖、SDK 或安装步骤。 | 项目契约，AGENTS.md 工作规则 3。与 SRC-01 冲突，见下一节 |
| SRC-04 | 从项目根目录直接运行，无需安装本包、下载测试框架或访问父目录。两项可选联网测试、打包发布和多平台自动同步均不进入 v0.1 依赖图。 | 项目契约，docs/plan.md“模块与依赖方向”。与 SRC-01 冲突，见下一节 |
| SRC-05 | 目标解释器为 CPython 3.11 和 3.12，目标平台为 Windows、Linux，测试使用 unittest。 | 已确认设计决策 D-03，docs/spec.md |
| SRC-06 | 在干净、无密钥、断网的目标环境，照中英文 README 分别运行默认演示和全部默认测试。测试发现数大于零且无失败、错误或跳过。两次默认演示的标准输出逐字节相同、退出码为 0，不写工作区、不启动子进程、不尝试联网 | docs/spec.md AC-08。源码运行方式必须继续满足它 |
| SRC-07 | 人工确认不可绕过。不得添加命令行选项、环境变量、配置项或测试后门来跳过、预置或自动确认。 | AGENTS.md 工作规则 6 |
| SRC-08 | 两次默认演示的标准输出须逐字节相同。标准输出、标准错误、日志和账本视图不得包含密钥、请求或响应正文、原始参数、确认输入或异常原文。 | AGENTS.md 工作规则 15、14 |
| SRC-09 | 命令行接口仅限下表。其中没有跳过、预置或自动确认的选项，也没有用于此目的的环境变量。 | docs/architecture.md“命令行与装配”，含退出码表 |
| SRC-10 | `__main__.run(argv, stdin, stdout, stderr, interactive) → int` 唯一装配函数。生产入口用标准流和 stdin.isatty() 的结果调用它。 | docs/architecture.md 接口表 |
| SRC-11 | 可选的真实模型和博查集成测试放在 integration/ 目录。默认测试和 CI 不得发现或运行它们。 | AGENTS.md 工作规则 10。默认测试的断网与无密钥要求见规则 13 |
| SRC-12 | 未经用户明确要求，不提交、不推送、不打标签、不创建远端、不发布版本。 | AGENTS.md 工作规则 18 |
| SRC-13 | 许可未定时禁止发布。核实第三方材料、CI 动作与依赖清单。若有自制包，逐一比较其校验值。 | docs/release-checklist.md |
| SRC-14 | 文档中的“设计决策”可以调整，但要同步修改相关文档。“用户需求”未经用户确认不得变更。 | AGENTS.md 开头。本次变更由 SRC-01 确认 |
| SRC-15 | 只修改本仓库内的文件。不修改本仓库之外的任何文件。 | AGENTS.md 工作规则 16。与临时构建目录和临时虚拟环境冲突，见下一节 |
| SRC-16 | 推荐直接确定使用 setuptools。允许第三方构建工具。保持零第三方运行时依赖。显式指定打包范围，禁止自动发现其他顶层包。不拆分 cli.py，不重构 run()，不修改 Agent 内核。独立安装验收。独立于默认离线测试执行，作为 CLI 封装完成的必要验收条件。默认开发测试可以不执行安装，但功能交付之前必须实际验证安装成功。R3 只记录需要同步的内容，暂不修改这些文件。 | 用户原文摘录，本会话第三条消息。确认了设计并界定了 r3 的范围 |
| SRC-17 | AC-05 必须改成增量检查：导入应用之前记录模块集合 S0，运行 demo，记录模块集合 S1，新增模块 = S1 - S0，检查新增模块的来源；项目包根名精确匹配 `codeagent_lite`。AC-02 规定两个入口各自的工作目录和程序，并清除 PYTHONPATH、PYTHONHOME。AC-05 的检查对象拆分为 pyproject.toml 声明、实际 Wheel 的 METADATA、安装后运行时新增模块，分别归入默认测试和独立安装验收。AC-08 补充管道 yes 时 mark_reviewed 的 executing 事件数为 0、进程内确认真实标记处理器调用次数为 0、安装后的管道测试归入独立安装验收；补 AC-11 列出四组跨平台安装验收条件。默认测试不构建、不安装、不联网；安装验收允许启动构建和安装所需的子进程；真实模型及博查集成测试继续排除在默认测试和 CI 之外；CI 可以显式执行安装验收脚本。P-06 同步范围按所列十四个文件更新。 | 用户原文摘录与准确转述，本会话第四条消息。属于对 SRC-01 验收方式的细化，确认了 A-02、A-06，并界定了 r4 的范围 |

## 与既有契约的冲突

SRC-01 是用户明确提出的新需求，下表的既有表述与它或与本次确定的设计不一致。实现前必须同步修改或按所列方式处理，否则 AC-09 不通过。本 spec 只记录冲突，不修改这些文件。

| 既有表述 | 冲突点 | 解决方式 |
|---|---|---|
| AGENTS.md 规则 3“不添加第三方依赖、SDK 或安装步骤” | 安装成为受支持的使用方式，构建时使用 setuptools | 把“安装步骤”从禁止项中移出，写明允许第三方构建工具，继续禁止第三方运行时依赖 |
| AGENTS.md 规则 16“不修改本仓库之外的任何文件” | 安装验收要在仓库之外使用临时构建目录和临时虚拟环境 | 只由安装验收脚本在系统临时目录中创建这些资源，用完即清理，不触碰其他位置。规则 16 增加这一项例外。正式 Wheel 产物目录在仓库内，由新增的 .gitignore 排除，见 A-02 |
| plan.md“无需安装本包”“打包发布不进入 v0.1 依赖图”，计划目录与最终发布文件清单中没有 pyproject.toml | 打包文件需要进入仓库和发布清单 | 更新这两句话，把 pyproject.toml 加入计划目录和最终发布文件清单 |
| AGENTS.md 规则 9 已允许“测试为验证命令行而启动的子进程”；规则 10 要求真实模型和博查集成测试不进入默认测试和 CI，但没有限制 `integration/` 只能放这两个文件 | 安装验收脚本放在 `integration/`，需要启动构建和安装所需的子进程，这与现有规则不冲突；需要写明的只是边界 | 规则 10 补充四条边界：默认测试不构建、不安装、不联网；安装验收允许启动构建和安装所需的子进程；真实模型及博查集成测试继续排除在默认测试和 CI 之外；CI 可以显式执行安装验收脚本 `integration/install_cli.py` |
| AC-08 和 AGENTS.md 规则 13：默认测试断网、无密钥 | 构建需要联网获取 setuptools，安装验收需要 pip 和虚拟环境 | 默认测试只做离线检查，不构建、不安装、不联网。构建与安装验收独立执行，交付前必须有实际运行记录，未运行时记为未验证。CI 通过单独的 Job 显式执行安装验收脚本，见 A-06 |
| release-checklist.md“无需安装依赖、下载模型或启动服务” | 该句描述的是源码运行方式，仍然成立 | README 增加安装说明后，源码运行仍为断网主路径，安装小节注明需要 pip，并且首次构建需要联网或预装 setuptools |

## 现状、目标与非目标

**首次实施前核实的现状（r4）**

- CLI 全部位于 `codeagent_lite/__main__.py`。进程入口写在文件末尾的 `__main__` 守卫中：设置标准输出的 UTF-8 与换行，再以 `sys.stdin.isatty()` 调用 `run()`。模块中没有可被外部调用的 `main()` 函数。
- 当前只能从项目根目录以 `python -B -S -m codeagent_lite` 运行。仓库中没有 pyproject.toml、setup.py 或任何打包文件，也没有 .gitignore。
- 本机解释器为 CPython 3.13.14，不是目标版本。本机有 pip 26.1.2，没有 setuptools、wheel 和 build。
- **未核实**：没有尝试构建或安装；没有在 CPython 3.11、3.12 上验证任何打包行为；没有运行测试。

**目标**

1. 提供标准的包元数据和命令入口，安装后在任意目录都能以命令方式运行。
2. 能从源码构建出可分发的安装包。
3. 源码运行方式、命令行接口、退出码、输出和确认行为保持不变。
4. 运行时只依赖标准库。

**非目标**

- 不改 Agent 核心行为：运行时、网关、账本、构建器、适配器、`run()` 的签名、选项集合、退出码表和输出格式都不变。
- 不拆分 `cli.py`，不重构 `run()`。
- 不新增命令、选项或环境变量，包括 `--help`，见 OPT-01。
- 不提交、不打标签、不创建远端、不上传到任何托管平台。
- 不引入第三方运行时依赖，不随包分发 `tests/`、`integration/`、`docs/`。
- 不要求构建和安装过程在断网环境下可用。

## 设计方案

以下是实现 SRC-01 的设计，依据 SRC-16 确定。

### P-01 打包方案

**使用 setuptools 构建。** 根目录 `pyproject.toml` 声明如下。

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "codeagent-lite"
version = "0.1.0"
description = "A standard-library-only, verifiable agent loop demo with an installable CLI"
readme = "README.md"
license = {file = "LICENSE"}
requires-python = ">=3.11"
dependencies = []

[project.scripts]
codeagent-lite = "codeagent_lite.__main__:main"

[tool.setuptools]
packages = ["codeagent_lite"]
include-package-data = false
```

三条原则：

1. **允许第三方构建工具。** setuptools 只在构建时使用，不进入运行时依赖。
2. **保持零第三方运行时依赖。** `dependencies` 为空，安装包元数据中没有任何依赖声明。
3. **显式指定打包范围，禁止自动发现其他顶层包。** `packages` 只列出 `codeagent_lite`，`tests/`、`integration/`、`docs/` 等目录不进入安装包。

### P-02 进程入口（不变）

只提取 `main()`，让两种入口复用同一套逻辑。

```text
python -m codeagent_lite ──┐
                           ├── main() ── run() ── Agent Runtime
codeagent-lite ────────────┘
```

`main() → int` 的内容与现有守卫内的代码相同：设置标准输出与标准错误的编码和换行，再以标准流和 `stdin.isatty()` 调用 `run()`。守卫改为 `sys.exit(main())`。`run()` 不变，Agent 内核不变。

### P-03 构建流程

```text
原始仓库（保持干净）
│
└── 白名单复制
▼
临时构建目录
├── 构建 Wheel
├── 校验包内容
├── 创建临时虚拟环境
├── 离线安装与验收
└── 清理临时资源
```

- 仅复制 `pyproject.toml`、`README.md`、`LICENSE` 和 `codeagent_lite/*.py` 到临时构建目录。原仓库不产生 `build/`、`*.egg-info` 等构建残留。
- **构建 Wheel**：在临时构建目录中执行构建。构建时需要联网下载 setuptools，或者预先安装 setuptools。
- 构建结果必须只有 `codeagent_lite-0.1.0-py3-none-any.whl`，错名在打开归档前拒绝。包内仅允许项目 Python 文件和发行元数据。核对 METADATA 的包名、版本、依赖、README 正文、License 字段及随包许可证，详见 TEST-06。
- **创建临时虚拟环境、离线安装与验收**：执行 AC-01、AC-02、AC-04、AC-06、AC-10。
- **清理临时资源**：验收结束后删除临时构建目录和临时虚拟环境。
- **构建产物**：验收、临时资源清理和仓库核对全部通过后，再次核对文件名。首次通过时生成 `dist/codeagent_lite-0.1.0-py3-none-any.whl`，重复验收通过后原子覆盖同名文件，不追加构建标签。失败或阻塞时保留原文件，原先不存在则不生成。`os.replace` 成功即完成写入。此后成功日志输出故障不改变验收结果，标准输出不可写时尝试标准错误。`dist/` 由 `.gitignore` 排除，见 A-02。

### P-04 默认测试

在 `tests/test_cli.py` 中增加离线用例。

- 使用 `tomllib` 校验 pyproject.toml 声明的内容：入口名、空的依赖列表、`requires-python`、打包范围。默认测试不构建 Wheel，因此不检查实际安装包的 METADATA，那部分归独立安装验收。
- 使用 `TextIOWrapper(BytesIO())` 构造标准输出和标准错误，调用 `main()`，验证它能正常重新配置编码。
- 分别独立捕获标准输出和标准错误，不合并检查。
- 显式替换 `sys.argv`，不依赖测试进程的实际参数。
- 读取解析器的全部选项名，与架构文档接口表比对。
- 以非交互的内存流作为标准输入运行 `review`：进程内确认 `mark_reviewed` 的真实处理器调用次数为 0，`executing` 事件数为 0。
- 默认测试不执行构建、安装和任何联网操作。

### P-05 独立安装验收

安装验收是**独立安装验收**：它独立于默认离线测试执行，是 CLI 封装完成的必要验收条件。默认开发测试可以不执行安装，但功能交付之前必须实际验证安装成功。

- 脚本为 `integration/install_cli.py`，默认测试不发现它。
- 脚本按 P-03 的流程执行构建、校验、安装和验收，结束后清理临时资源。脚本允许启动构建和安装所需的子进程。
- CI 通过单独的 Job 显式执行该脚本，见 A-06。真实模型和博查集成测试仍不进入默认测试和 CI。
- 未运行时，相关验收条件记为未验证，CLI 封装不得报告完成。

### P-06 契约同步范围

实现阶段需要同步以下文件。r4 只记录，暂不修改。Agent 核心模块继续保持不变。

| 文件 | 操作 | 需要同步的内容 |
|---|---|---|
| `pyproject.toml` | 新增 | P-01 的包元数据和入口 |
| `.gitignore` | 新增 | 排除 `dist/` 和构建残留 |
| `integration/install_cli.py` | 新增 | P-03、P-05 的安装验收脚本 |
| `codeagent_lite/__main__.py` | 修改 | 提取 `main()`，守卫改为 `sys.exit(main())`，见 P-02 |
| `tests/test_cli.py` | 修改 | 增加 P-04 的离线用例 |
| `.github/workflows/ci.yml` | 修改 | 增加安装验证 Job，显式执行 `integration/install_cli.py` |
| AGENTS.md | 修改 | 规则 3：允许第三方构建工具和安装步骤，继续禁止第三方运行时依赖。规则 10：补充四条边界。规则 16：增加安装验收脚本对系统临时目录的例外 |
| docs/spec.md | 修改 | 新增本需求的来源和验收条件，基线编号在实现时确定 |
| docs/plan.md | 修改 | 更新“无需安装本包”“打包发布不进入 v0.1 依赖图”，把 pyproject.toml、.gitignore、integration/install_cli.py、.github/workflows/ci.yml 和本目录的 spec.md、plan.md、tests.md、tasks.md 四份文档逐一加入计划目录和最终发布文件清单 |
| docs/architecture.md | 修改（r5 补入） | 接口表在 `run(...)` 一行之前增加 `main() → int` 一行，`run(...)` 仍称唯一装配函数 |
| integration/test_install_cli.py | 新增（r5 补入） | Wheel 写入判据的独立回归用例，不在默认测试发现范围内，运行方式见 tests.md |
| docs/tasks.md | 修改 | 增加本需求的开发任务 |
| docs/tests.md | 修改 | 增加本需求的测试设计 |
| docs/release-checklist.md | 修改 | 更新文件清单的描述，增加安装包内容和安装验收的核对项 |
| README.md | 修改 | 增加安装小节，源码运行方式排在前面，注明安装和构建的前提 |
| README.zh-CN.md | 修改 | 与 README.md 保持一致 |

## 必验分支和可观察条件

验收对象是按上述方案实现后的仓库。除特别注明外，命令输出的比较都以标准输出的字节为准。

| 需求分支 | 来源 | 验收条件 ID | 前提和动作 | 可观察结果、不变行为与副作用 | 推导依据 |
|---|---|---|---|---|---|
| REQ-01 | SRC-01 | AC-01 | 按 P-03 构建 Wheel。在系统临时目录新建不含第三方包的虚拟环境，用 `pip install --no-index` 离线安装。在项目根目录之外的一个空目录中运行 `codeagent-lite demo` | 退出码 0。stdout 含 `completed`、`turns=2 executions=1`、`includes_three=false`。stderr 为空 | SRC-01 可安装、可跨目录调用 |
| REQ-02 | SRC-01, SRC-17 | AC-02 | 两个入口分别运行，环境变量中都清除 `PYTHONPATH` 和 `PYTHONHOME`。**源码入口**：工作目录为项目根目录，用指定的 Python 解释器运行 `python -B -S -m codeagent_lite`。**安装入口**：工作目录为仓库之外的一个空目录，用临时虚拟环境中 CLI 的绝对路径运行。两个入口各运行三例：`demo`；以管道向 `review` 传入 `yes`；`demo --yes` | 每一例的两种入口 stdout 逐字节相同，stderr 和退出码也相同，退出码依次为 0、3、1。第二例输出含 `confirmation_unavailable`，stdout 中 tool 为 `mark_reviewed` 且 stage 为 `executing` 的行数为 0。第三例 stderr 为 `failed invalid_config`，stdout 为空 | SRC-01 保留源码运行方式及核心行为；SRC-09；SRC-17 两个工作目录 |
| REQ-03 | SRC-01, SRC-06 | AC-03 | 在包含新增打包文件的项目根目录，断网、无密钥，运行 `python -B -S -m codeagent_lite demo` 和默认测试命令 | 演示退出码 0，stderr 为空，两次运行 stdout 相同。测试发现数大于零，无失败、错误或跳过。已有用例的断言和预期未被修改。默认测试过程中没有构建、安装或联网 | SRC-01 保留源码运行方式；SRC-06；SRC-16 |
| REQ-04 | SRC-01 | AC-04 | 在 AC-02 的仓外空目录中，用该虚拟环境的解释器打印 `codeagent_lite.__file__`。运行命令前后分别列出该目录的文件清单 | 模块路径位于虚拟环境的 site-packages 内，不在项目目录内。运行前后该目录的文件清单相同 | SRC-01 可跨目录调用，即不依赖当前目录中的源码 |
| REQ-05 | SRC-01, SRC-16, SRC-17 | AC-05 | 用 `tomllib` 读取仓库中的 pyproject.toml，检查 `[project]` 的 `dependencies`、`requires-python`、`[project.scripts]` 和 `[tool.setuptools]` 的 `packages` | `dependencies` 为空或未声明。`requires-python` 为 `>=3.11`。入口为 `codeagent-lite = "codeagent_lite.__main__:main"`。`packages` 恰为 `["codeagent_lite"]`，没有启用自动发现。此项只检查声明，不构建 Wheel | SRC-01 零第三方运行时依赖；SRC-16；SRC-17 拆分检查对象 |
| REQ-06 | SRC-01, SRC-15, SRC-16 | AC-06 | 记录原仓库的文件清单。按 P-03 执行完整流程，列出安装包内的文件名，读取实际 Wheel 的 METADATA。比较运行前后的仓库清单，另核对 `dist/` 的文件名和 SHA-256，并检查临时目录 | 验收通过的 Wheel 内只有 `codeagent_lite/` 下的 `.py` 文件和元数据目录，没有 `tests/`、`integration/`、`docs/`。包名和版本与 P-01 一致。METADATA 中没有 `Requires-Dist`，也没有 `Requires-External`。产物文件名必须与 P-03 完全一致。README 正文、License 字段和许可证文件必须与仓库一致，按 TEST-06 核对。首次通过时生成 Wheel，重复通过时原子覆盖同名文件，SHA-256 与本轮输出一致。失败或阻塞时不生成新 Wheel，已有文件内容不变。原子替换成功后，日志故障不得把成功改报为失败。其他仓库文件保持不变，不产生构建残留。临时构建目录和临时虚拟环境已被删除。`dist/` 在 .gitignore 中 | SRC-01 可分发；SRC-15；SRC-16 显式指定打包范围；SRC-17 实际 METADATA 归安装验收 |
| REQ-07 | SRC-10, SRC-01 | AC-07 | 以 `TextIOWrapper(BytesIO())` 作为标准输出和标准错误，显式替换 `sys.argv` 和 `sys.stdin`，在进程内调用 `main()`，分别制造成功和配置失败。另读取 `run` 的签名 | `main()` 返回与 `run()` 相同的退出码，标准输出与标准错误各自的内容与直接调用 `run()` 时相同。`run` 的参数名与顺序仍为 `argv, stdin, stdout, stderr, interactive`。`codeagent_lite.__main__` 仍可作为模块导入，导入时无输出、无 `sys.exit` | SRC-10 `run()` 为唯一装配函数且签名不变；入口脚本需要一个返回整数的可调用对象，是 SRC-01 的必要推论 |
| REQ-08 | SRC-07, SRC-09, SRC-17 | AC-08 | 进程内读取解析器的全部选项名。另以计数包装替换 `mark_reviewed` 的真实处理器 `Memory.mark`，用非终端的内存流作为标准输入运行 `review` 并提供 `yes` | 选项集合与架构文档接口表完全一致，没有新增任何选项。返回退出码 3，输出含 `confirmation_unavailable`，不含 `includes_three`。真实处理器的调用次数为 0。结果事件中 tool 为 `mark_reviewed` 且 stage 为 `executing` 的事件数为 0 | SRC-07；SRC-09；SRC-17 管道输入下处理器不得被调用 |
| REQ-09 | SRC-14, SRC-16 | AC-09 | 实现完成后逐项核对 P-06 列出的全部文件 | 各文件与实际行为一致，不再出现“不添加安装步骤”“无需安装本包”这类与实现矛盾的表述。README 中源码运行方式仍可照做并在断网环境通过，安装小节写明前提。CI 中的安装验证 Job 只执行安装验收脚本，不执行真实模型和博查集成测试。这是人工检查 | SRC-14；SRC-16；SRC-17 |
| REQ-10 | SRC-01, SRC-05, SRC-17 | AC-10 | 在临时虚拟环境中，以仓库之外的目录为工作目录，以进程内方式运行：导入 `codeagent_lite` 之前记录 `sys.modules` 的键集合 S0；运行一次 `demo`；记录集合 S1；取新增模块 = S1 − S0；对每个新增模块取顶层包名 | 新增模块的顶层名都属于 `sys.stdlib_module_names`，或**恰好等于** `codeagent_lite`。仅以 `codeagent_lite` 为前缀的其他名称不算通过。检查结束后删除 S0、S1 | SRC-01 零第三方运行时依赖；SRC-05；SRC-17 全量检查会把 `__main__` 误判，必须用增量 |
| REQ-11 | SRC-01, SRC-05, SRC-17 | AC-11 | 四组环境各自在干净环境中执行安装验收：Windows + CPython 3.11、Windows + CPython 3.12、Linux + CPython 3.11、Linux + CPython 3.12。每组记录平台和解释器版本，并运行 AC-01、AC-02、AC-04、AC-06、AC-10 | 四组中每一组的全部验收条件都通过。任何一组未运行时，该组记为未验证，CLI 封装不得报告完成。接受四组目标环境的手工验收记录或 CI 安装矩阵日志，逐组按 TEST-11 判定 | SRC-05 目标平台和解释器；SRC-01；SRC-17 跨平台验收 |

验收途径分三类：

| 检查对象 | 验收途径 | 说明 |
|---|---|---|
| pyproject.toml 声明的依赖和打包范围 | 默认测试（AC-05） | 断网、无密钥环境运行，不构建、不安装、不联网 |
| 实际 Wheel 的 METADATA | 独立安装验收（AC-06） | 默认测试不构建 Wheel，无法证明最终安装包的元数据 |
| 安装后运行时新增模块 | 独立安装验收（AC-10） | 增量检查，见 AC-10 |

- **默认测试**：AC-03、AC-05、AC-07、AC-08。它们在断网、无密钥环境下运行，不构建、不安装、不联网。
- **独立安装验收**：AC-01、AC-02、AC-04、AC-06、AC-10、AC-11。它们只在交付前实际执行，未运行即记为未验证。安装后的管道测试归入此类，由 AC-02 承担。
- **人工检查**：AC-09。

## 待确认与建议

### 已确认的事项

以下事项已由用户在本会话第三条、第四条消息中确认，不计入待决：

- A-01 构建后端：使用 setuptools，允许第三方构建工具，保持零第三方运行时依赖，显式指定打包范围。见 P-01。
- A-03 命令名、包名和版本：`codeagent-lite`、`codeagent-lite`、`0.1.0`。见 P-01。
- A-04 并入主规格：实现时同步 docs/spec.md。见 P-06。
- A-05 入口模块的整理深度：只提取 `main()`，不拆分 `cli.py`，不重构 `run()`。见 P-02。
- 安装验收的地位：独立于默认测试执行，是 CLI 封装完成的必要验收条件。见 P-05。
- A-02 正式 Wheel 的产物目录：在仓库内。依据是用户第四条消息的同步范围把 `.gitignore` 列为新增文件。产物目录为 `dist/`，由 .gitignore 排除。临时构建目录和临时虚拟环境仍放在系统临时目录并在验收后清理。来源：SRC-17；目录名由用户第六条消息确定。
- A-06 CI 验证安装：CI 通过单独的 Job 显式执行安装验收脚本，可以承担 AC-11 的平台与版本矩阵。真实模型和博查集成测试仍不进入默认测试和 CI。来源：SRC-17。
- A-07 本 spec 文件的归属：留在当前目录 `docs/specs/001-cli-encapsulation/`，不移出仓库。实现阶段同步 docs/plan.md 时，按仓库现有文件把它列入文件清单。来源：用户第五条消息。

### 未决事项

当前没有未决事项。确认后如有新增，在此记录来源，并更新本文件的基线。

### 可选建议

以下建议保留，暂不进入开发范围。

| ID | 建议 | 收益与代价 | 关联条款 |
|---|---|---|---|
| OPT-01 | 提供 `--help` | 安装后的命令没有帮助信息，`-h` 和 `--help` 都返回 `invalid_config`。提供帮助提高可用性，但需要修改 D-04 和接口表 | SRC-09 |
| OPT-02 | 同时构建源码包 | 便于审阅，但源码包会包含 `tests/` 和 `docs/`，需要另行核对清单 | SRC-13 |
| OPT-03 | README 提及 pipx | 可以把命令与系统环境隔离，但 pipx 是第三方工具，只适合作为可选说明 | SRC-03 |
| OPT-04 | 分发渠道 | 本地安装包、GitHub Release 附件或 PyPI。上传到任何平台都需要另行授权，并要求许可证先确定 | SRC-12；SRC-13 |
