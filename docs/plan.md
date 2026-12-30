# CodeAgent Lite v0.1 项目计划

基线：lite-0.1-r5

**已建立独立仓库并实现核心流程和可选适配器。** 安装验收和版本发布分别记录。设计决策的编号见[规格](spec.md#需求基线)。

## 独立目录迁移方案

以下步骤仅说明首次建库方案，无需在已有仓库中重复执行。

目标是在原仓库之外建立一份独立的干净历史，公开内容不含原仓库的路径、分支、提交和内部链接。

1. 批准本方案，同时确认内部材料和本机配置不发布。
2. 在与原仓库同级的目录下新建空目录 `codeagent-lite/`。
3. 只按初始迁移白名单复制文件，白名单见下文：`docs/` 下的六份公开文档，以及根目录的 AGENTS.md 和 CLAUDE.md。
4. 排除内部材料与个人配置。
5. 在新目录内执行 `git init` 建立独立历史。不复制原仓库的 Git 元数据，不设置远端，不推送。
6. 核对两项结果：新目录的 `git rev-parse --show-toplevel` 指向新目录自身，`git remote -v` 输出为空。
7. 原目录保持原样，不删除也不移动。是否忽略或清理由维护者另行决定。

### 初始迁移白名单与最终发布文件清单

两份清单的用途不同。初始迁移白名单只用于第 3 步的首次复制。最终发布文件清单是发布候选允许包含的全部文件，由[发布检查表](release-checklist.md)在发布前逐项核对。

| 清单 | 包含的文件 | 用途 |
| --- | --- | --- |
| 初始迁移白名单 | `docs/` 下的 spec.md、plan.md、tasks.md、tests.md、architecture.md、release-checklist.md；根目录的 AGENTS.md、CLAUDE.md | 建立独立仓库时的首次复制 |
| 最终发布文件清单 | 初始迁移白名单中的全部文件，以及实现后加入的 `codeagent_lite/`、`tests/`、`integration/live_model.py`、`integration/live_bocha.py`、`integration/install_cli.py`、`integration/test_install_cli.py`、`pyproject.toml`、`.gitignore`、`docs/specs/001-cli-encapsulation/spec.md`、`docs/specs/001-cli-encapsulation/plan.md`、`docs/specs/001-cli-encapsulation/tests.md`、`docs/specs/001-cli-encapsulation/tasks.md`、`README.md`、`README.zh-CN.md`、`LICENSE`、`.github/workflows/ci.yml` | 发布前核对候选提交的完整文件树 |

两份清单都排除内部材料、本机配置和 `dist/`。001 的四份设计文档随源码管理，公开前逐份审查。Wheel 只含 `codeagent_lite/` 的 Python 文件和发行元数据。构建白名单包括打包声明、项目 Python 文件、`README.md` 和 `LICENSE`。README 正文写入 METADATA，许可证文件随发行元数据分发。

## 计划目录

下列为计划公开的目录结构。仓库已包含 `LICENSE`，发布前仍须核对权属。

```text
codeagent-lite/
├── docs/
│   ├── spec.md
│   ├── architecture.md
│   ├── plan.md
│   ├── tasks.md
│   ├── tests.md
│   ├── release-checklist.md
│   └── specs/001-cli-encapsulation/
│       ├── spec.md
│       ├── plan.md
│       ├── tests.md
│       └── tasks.md
├── codeagent_lite/
│   ├── __init__.py
│   ├── __main__.py
│   ├── contracts.py
│   ├── context.py
│   ├── runtime.py
│   ├── gateway.py
│   ├── ledger.py
│   ├── providers.py
│   ├── tools.py
│   └── demo.py
├── tests/
│   ├── test_context.py
│   ├── test_gateway.py
│   ├── test_ledger.py
│   ├── test_runtime.py
│   ├── test_providers.py
│   └── test_cli.py
├── integration/
│   ├── live_model.py
│   ├── live_bocha.py
│   ├── install_cli.py
│   └── test_install_cli.py
├── pyproject.toml
├── .gitignore
├── AGENTS.md
├── CLAUDE.md
├── README.md
├── README.zh-CN.md
├── LICENSE
└── .github/workflows/ci.yml
```

## 方案清单

每个方案对应[规格](spec.md#需求分支)中的需求分支。

| 方案 | 关联分支 | 实现思路及实际位置 |
| --- | --- | --- |
| P-01 | REQ-01, REQ-06 | `runtime` 驱动同步循环，`demo` 提供模拟模型和独立的结论核验。见架构文档的“运行状态与退出码” |
| P-02 | REQ-02, REQ-03 | `context` 按字节预算重建投影。见架构文档的“投影算法与执行权限” |
| P-03 | REQ-04, REQ-05 | `gateway` 统一授权，`tools` 提供内存处理器，确认组件由入口注入。见架构文档的“网关和确认状态流” |
| P-04 | REQ-07 | `ledger` 只追加事件，并提供字段受限的安全视图 |
| P-05 | REQ-10, REQ-11 | `providers` 提供真实模型和博查的适配器，搜索只经网关执行。见架构文档的“可选外部接入” |
| P-06 | REQ-08 | `__main__` 负责装配、输出和退出码。测试、README 和 CI 按任务清单的 T-10 执行 |
| P-07 | REQ-09 | 按本文的迁移方案建立独立仓库，按发布检查表发布 |
| P-08 | REQ-12 | `pyproject.toml` 声明包和命令，`__main__.main()` 调用 `run()`。构建与独立验收见 [001 方案](specs/001-cli-encapsulation/plan.md) |

## 模块与依赖方向

| 模块 | 职责与依赖限制 |
| --- | --- |
| `contracts` | 只依赖标准库。定义不可变任务、约束、决策、观察、确认、结果与必要端口。无环境读取和导入副作用 |
| `context`、`ledger` | 分别依赖 contracts，互不依赖。前者只产生视图，后者只维护调用事件和受限转换 |
| `providers` | 依赖 contracts 与标准库，提供真实 ModelProvider、离线及博查 SearchProvider。由入口注入配置，搜索仅经网关执行 |
| `tools` | 依赖 contracts。提供冻结的工具定义、无副作用的校验与内存处理器。每次组装创建新虚拟状态 |
| `gateway` | 依赖 contracts、ledger，接收注入的工具定义。控制策略、未决请求与执行。处理器引用只交给网关 |
| `runtime` | 依赖 contracts 和 context，经端口访问模型、网关、确认和结论核验。禁止直接导入工具实现或读取终端 |
| `demo` | 依赖 contracts。提供虚构任务、受限的模拟决策逻辑和独立核验函数。模型仅接收投影，预期值由核验函数持有 |
| `__main__` | 唯一装配入口。选择任务，创建并注入组件，负责终端确认、安全输出及退出码。装配函数接收输入输出流和终端状态，以便在进程内测试。包初始化保持无副作用 |

目标解释器为 CPython 3.11 和 3.12（设计决策 D-03），目标平台为 Windows、Linux，测试使用 `unittest`。从项目根目录可直接运行源码与默认测试，只需标准库。也可通过 pip 安装后跨目录运行。setuptools 仅用于构建 Wheel。CI 先运行离线演示和默认测试，再由独立任务验证安装。两项可选联网测试、版本发布和多平台同步不在 CI 中执行。

## 实施顺序

1. 审核本规格、来源边界、离线技术选择与退出语义。
2. 获批后按[任务清单](tasks.md)建立契约，用例按[测试设计](tests.md)先写失败断言，再分别实现投影与网关，接着接通循环、虚构模型和 CLI。先证实拒绝路径，再开放内存标记。T-09 后完成 T-09a、T-09b 的离线验收，再进入 T-10。
3. 按 [001 任务](specs/001-cli-encapsulation/tasks.md) 完成 CLI 封装和四组独立安装验收。
4. 在无父项目依赖的新环境核验 README 与测试，准备公开候选版本。根据[发布清单](release-checklist.md)单独确定是否授权发布。
