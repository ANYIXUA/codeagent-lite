# CodeAgent 002 · 本地编码客户端功能规格

基线：`coding-client-02-r2`（新基线，不是 `lite-0.1-r5` 的小修）

状态：待审核草案（r2）。本轮只交付本文件，不包含 plan、tasks、代码，也不修改任何现有文件。r2 已回填原 A-01 至 A-07、A-09 至 A-13、A-16、A-17；仅 A-08、A-14、A-15、A-18、A-19 延后，其 interim 默认行为已写入正文。

## 1. 背景与定位变更

### 1.1 从 001 到 002

001（`docs/specs/001-cli-encapsulation/spec.md`、`docs/spec.md`、`docs/architecture.md`）是一个可验证的 Agent Loop 演示：默认使用模拟模型，只操作虚拟片段，不读写真实项目文件，不执行代码或 Shell，账本只在内存中；CLI 只有 `demo`、`review` 两条命令，运行时零第三方依赖。其核心机制是 Agent Loop、`ContextBuilder`、`ToolPolicyGateway`、`Tool Ledger` 与人工确认端口。

002 把产品定位改为**本地编码客户端**：在用户选定的 Git 工作区内，把自然语言任务转成受策略约束的工具调用，允许读取真实代码、修改工作区文件、运行白名单命令并展示 diff。所有工具调用仍必须经过网关、审批和账本。

**MVP 一句话**：在任意 Git 仓库里执行 `codeagent "修复失败的测试"`，能读代码、改文件、跑测试、展示 diff，全程有审批和账本。

002 不是托管代理，也不是操作系统级沙箱。它只在用户权限下工作，安全边界是策略边界，不是内核隔离；第 6 节和第 11 节必须与实现、文档和 UI 保持一致。

### 1.2 明确推翻的 001 约束

| 001 约束及出处 | 002 的处理 |
| --- | --- |
| 运行时只依赖标准库、零第三方运行时依赖（001 SRC-01、AC-05、AC-10；`docs/spec.md` D-03） | **推翻**。运行时允许使用 `httpx`、`rich`、`prompt_toolkit`；`requires-python >=3.11` 不变。构建仍可使用 setuptools。 |
| 不读写真实项目文件，不执行代码或 Shell，运行时不启动子进程（`docs/spec.md` 非目标；001 非目标） | **对新命令推翻**。新命令可在选定 Git 工作区内读写文件、执行白名单命令和 `git` 只读 diff；`demo` 子命令仍保持虚拟、只读、不启动子进程。 |
| CLI 接口仅限 `demo`、`review` 与旧选项，不新增命令、选项或环境变量，包括 `--help`（001 非目标、OPT-01；`docs/architecture.md`“命令行与装配”） | **推翻**。新命令面与 `-h/--help` 正式纳入；`demo`/`review` 降为 `codeagent demo` 子命令，其正常输出和退出码表冻结。 |
| 账本只在内存中，进程退出即丢弃，不提供跨进程恢复或持久审计（`docs/spec.md` D-07；`docs/architecture.md`“运行状态与退出码”） | **推翻**。新命令把会话和账本事件追加写入 `~/.codeagent-lite/sessions/*.jsonl`，支持 `resume`；账本安全视图仍不包含原始参数、文件正文或异常原文。 |
| 默认最多 4 轮、4096 字节预算、每次只允许单个动作、结束格式固定为 `includes_three` 布尔结论（`docs/spec.md` D-01、D-02；`codeagent_lite/contracts.py`、`providers.py`） | **仅对 `demo` 子命令保留**。新命令使用编码任务自己的轮次、工具调用和上下文预算，以及流式 tool calling 与自由文本最终答复。 |
| 人工确认必须精确输入 `yes` 才算批准，非交互永不批准（`docs/spec.md` D-04；`docs/architecture.md`“网关和确认状态流”；`codeagent_lite/__main__.py:13-32`） | **对新命令推翻**：审批改为 `y=允许一次`、`a=本会话都允许`、`n/回车=拒绝`，取消 001 的精确 `yes` 要求；`demo review` 继续保留精确 `yes`。 |
| 不得添加跳过、预置或自动确认的选项、环境变量或测试后门（001 SRC-07；`docs/architecture.md`“命令行与装配”） | **部分收紧、部分保留**。`demo`/`review` 仍无任何绕过开关；新命令只允许 `codeagent exec --full-auto` 这一显式、非交互、仅作用于策略允许的写文件和执行命令的预授权，且不改变沙箱档位、不绕过敏感文件拒绝和命令白名单。不得再增加其他自动确认开关。 |

以下 001 机制**保留**：模型只能提出动作、运行时按观察推进；工具只能经 `ToolPolicyGateway` 执行；处理器引用只交给网关；拒绝必须可区分、可记账；输出、日志和账本不得泄漏密钥、请求/响应正文、确认输入或异常原文；`demo` 的两条演示不授权搜索。需要特别说明：现有 `codeagent_lite/gateway.py` 只有权限、参数、范围和审批检查，**没有幂等和工具调用预算扣减**；现有 `codeagent_lite/ledger.py` 只接受 `read_snippet`、`mark_reviewed`、`web_search` 三个工具名和固定代码集合；这些是 002 要扩展的能力，不是既有能力。

## 2. 目标与非目标

### 2.1 目标

1. 提供本地编码客户端的五个入口：交互、一次性、非交互 `exec`、`resume`、兼容 `demo`，并正式支持 `-h/--help`；保留旧入口 `codeagent-lite` 与 `python -m codeagent_lite`，语义与主命令一致。
2. 只提供六个工具：`list_files`、`read_file`、`search_text`、`apply_patch`、`run_command`、`git_diff`；全部经过现有网关边界，并按权限、Schema、幂等、预算预检、审批、执行扣费的顺序判定。
3. 通过 OpenAI 兼容的流式 Chat Completions tool calling 使用真实模型；新命令默认 `live`，`--model mock` 离线；密钥和模型配置只从现有 `CODEAGENT_LITE_MODEL_*` 环境变量读取。
4. 用三档沙箱和显式审批约束读写与命令执行；非终端 `exec` 默认拒绝写文件和执行命令，除非显式 `--full-auto`。
5. 把会话与安全账本事件持久化到 `~/.codeagent-lite/sessions/*.jsonl`，支持 `resume`；自动加载仓库根 `AGENTS.md`。
6. 在任务结束时分开展示“本次会话改动”和“会话开始前已存在的改动”；`exec --json` 提供机器可读结果。
7. 保持 `codeagent demo` 与 `codeagent demo review` 的 001 正常输出和运行时退出码冻结；命令行参数非法按 002 统一规则返回 4。

### 2.2 非目标（出现即算越界）

以下内容在 002 中**不得实现、不得作为隐藏选项、不得通过依赖引入**：

- MCP、子 Agent、多 Agent 编排；
- 联网搜索、网页抓取、博查等搜索工具（**仅约束新命令面**；`demo` 子命令保留 001 的博查入口与旧选项，见 REQ-16）；
- IDE 插件、编辑器扩展、语言服务器集成；
- 云端执行、远程会话、托管沙箱、多租户；
- 多模型路由、供应商自动切换、模型回退；
- 自动 `git commit`、`git push`、创建远端、自动建分支、自动打标签；
- 操作系统级沙箱、容器、虚拟机、权限降级、网络命名空间隔离；
- 数据库、消息队列、分布式调度、缓存、插件系统、通用校验层；
- 长期记忆、跨仓库共享会话、云端同步、遥测上报。

`run_command` 执行测试会运行仓库代码，这是 MVP 的明确能力，不等于实现了安全隔离。

## 3. 用户场景

| 场景 | 用户动作 | 期望可观察行为 |
| --- | --- | --- |
| 修复失败测试 | 在 Git 仓库中执行 `codeagent "修复失败的测试"` | 模型先列目录、读代码、运行允许的测试命令；修改前逐次审批；修改后重新运行测试；结束分开展示本次改动与基线已有改动；账本可核对每次决定。 |
| 只读排查 | `codeagent --sandbox read-only "解释这个模块"` 或交互中切到只读 | 只使用 `list_files`、`read_file`、`search_text`、`git_diff`；写文件和执行命令即使被模型请求也被拒绝，且不询问审批。 |
| 自动化执行 | `codeagent exec --json --full-auto "修复失败的测试"` | 无终端交互；在 `workspace-write` 或 `danger-full-access` 下允许策略内的写文件和命令；输出显著标记 `full_auto=true`；stdout 只输出一个 JSON 对象。 |
| 用户拒绝审批 | 模型请求写文件，用户按 `n` 或回车 | 该调用不执行、不扣预算；拒绝作为观察返回模型，模型可换方案或收尾；交互会话不退出。 |
| 中断后续接 | 上次任务被中断后执行 `codeagent resume <session-id>` | 恢复会话历史、基线和账本；未完成的待审批调用不自动执行；上次的“本会话允许”不恢复；继续交互。 |
| 兼容旧演示 | `codeagent demo`、`codeagent demo review`、`codeagent-lite demo` | 正常输出与 001 逐字节一致，运行时退出码 0/1/2/3 表不变；仍只操作虚拟片段；博查入口保留。 |
| 拒绝危险操作 | 模型请求读 `.env`、写工作区外路径、运行 `curl` 或 `git push` | 网关拒绝并记账，处理器不执行；拒绝作为观察返回模型；若模型在最后一次拒绝/策略拒绝后无成功工具调用就收尾，任务判 `blocked`。 |

## 4. 功能需求

每条 REQ 对应第 10 节唯一 AC。

### REQ-01 命令面与帮助

- 新命令面为：`codeagent`（交互）、`codeagent "<任务>"`（一次性）、`codeagent exec`（非交互，支持 `--json`）、`codeagent resume`、`codeagent demo`、`-h/--help`。
- `-h/--help` 可用于顶层和每个子命令，输出用法后以 0 退出；不得要求 Git 仓库、模型密钥或创建会话。
- 命令行参数非法——未知命令、未知选项、缺值、非法枚举、`--model-timeout` 非正数、`--search-limit` 非正整数、把 `--full-auto` 用于非 `exec`、把 `resume` 与新任务混用等——一律返回 4，不启动模型、不调用工具、不写会话。
- 环境变量或配置缺失/非法返回 1（见 REQ-09）；命令行参数非法与环境变量/配置非法不得混用：前者 4，后者 1。
- 新命令面没有 `--yes`、`--auto-approve` 等绕过审批的选项；唯一例外是 `exec --full-auto`，其边界见 REQ-12。

### REQ-02 Git 仓库边界

- 新命令必须在 Git 工作区内运行，仓库根通过 `git rev-parse --show-toplevel` 的自然结果取得；不在工作区时返回 4 `not_git_repo`，不调用模型和工具。
- 子目录运行一律使用仓库根；嵌套仓库、submodule、worktree 不做特殊处理，按 `git rev-parse --show-toplevel` 的自然结果为准（A-14 interim）。
- 所有相对路径以仓库根为基准；`run_command` 的默认 cwd 为仓库根。`demo` 子命令不要求 Git 仓库。
- 新命令不自动 `git add`、`git commit`、`git push`、创建分支或修改远端；工作区修改只通过 `apply_patch` 发生，`git_diff` 只读。

### REQ-03 六工具、网关管线与幂等

- 新命令的注册表**恰好**包含六个工具：`list_files`、`read_file`、`search_text`、`apply_patch`、`run_command`、`git_diff`。不得注册 `web_search` 或其他工具。
- 模型只能看到工具目录和结构化观察；工具处理器引用只交给网关，运行时和模型不可直接调用。
- 每次工具请求按固定阶段判定：**权限 → Schema → 幂等 → 预算预检 → 审批 → 执行扣费**。权限阶段先做工具级判定；对形态可读的参数同时做路径、敏感文件、命令白名单校验；参数形态不足以做权限校验时，交由 Schema 返回 `invalid_arguments`。任何阶段拒绝都不进入后续阶段、不调用处理器、不扣工具调用预算。
- 幂等键使用运行时生成的 `dispatch_id`：`dispatch_id` 在会话内唯一且单调递增，由网关在收到请求时分配；幂等键为 `(session_id, dispatch_id)`。模型给出的 `call_id` 只作为 `model_call_id` 关联记录，**不作幂等依据**；兼容服务每轮复用 `call_0` 不得被误判为重放。
- 同一 `(session_id, dispatch_id)` 的重复派发返回已记录的终态观察，不再询问审批、不再调用处理器、不重复扣预算；恢复会话时遇到“已记录调用但无终态结果”的记录，只能标记为取消/未知，不得自动重放。
- 一个模型回合允许发出多个工具调用；网关按模型给出的顺序串行处理，每个调用单独分配 `dispatch_id`、单独走完整管线。写文件和执行命令逐个审批；任一调用被拒不影响同轮其他调用的判定；除审批 EOF、`exec` 非终端审批不可用、预算耗尽等终止情形外，全部观察按调用顺序一起返回模型。
- `tool_error` 作为观察返回模型，不自动终止任务；内部未预期异常按 `failed`（退出码 1）处理，`tool_error` 不在此列。写操作（`apply_patch`、`run_command`）超时或执行结果不确定时，不自动重试、不自动回滚、不切回其他工具；返回稳定失败码，交由用户或后续只读工具核对。

### REQ-04 预算与停止

- 默认上限：`max_turns=30`、`max_tool_calls=60`、`max_context_bytes=256 KiB`。002 不提供 CLI 或配置调整入口；测试通过注入小值验证。
- 每次模型调用消耗一回合；等待审批不消耗回合；`executing` 事件消耗一次工具调用预算，即使随后超时或失败；拒绝、取消、审批不可用、幂等重放不消耗工具调用预算。
- 预算预检在审批之前执行：预算不足时直接以 `max_tool_calls` 拒绝，不询问审批、不执行、不扣费。审批通过后执行时才扣费。
- 最后一回合只允许结束，工具目录为空；模型仍请求工具时以 `max_turns` 停止，退出码 2。
- 上下文预算不足时，在调用模型和工具之前停止，退出码 2；任务、沙箱、系统约束不得被截断；最近一次完整工具交互必须放得下；旧交互从旧到新丢弃。
- 运行时内部捕获最终 diff 是只读系统动作，不经审批、不扣工具调用预算，但必须在账本记录事件（见 REQ-15）。

### REQ-05 只读工具契约（`list_files`、`read_file`、`search_text`）

- 三个工具在所有沙箱下均为基础允许（`allow`），但路径、敏感文件和参数校验仍生效。
- 单个工具观察（含信封）序列化后上限 32 KiB；超过时截断并标记，保证进入上下文的观察不超过该上限。
- `read_file` 默认最多 32 KiB 内容或 1000 行（先到为准），超限截断并标记；加上信封后若超过 32 KiB，继续截断内容并标记。
- 输出必须确定性排序、有大小/条目上限并显式标记截断；不得因目录遍历顺序、平台差异产生不稳定结果。
- 失败必须返回稳定错误码，不返回异常原文；详见第 7 节。

### REQ-06 `apply_patch`

- 入参为结构化编辑 `edits` 数组，不再接受统一 diff 文本。每项为以下两种之一：
  - `{path, old_text, new_text}`：更新文件；`old_text` 必须非空，且在编辑到该项时的文件内容中**恰好出现一次**；零次或多次都拒绝。
  - `{path, create_text}`：新建文件；仅当文件不存在且父目录已存在时允许；`create_text` 可为空字符串。
- 只修改工作区内普通 UTF-8 文本文件；不支持删除、重命名、改权限、二进制补丁。工具名仍为 `apply_patch`，工具总数仍为 6。
- `edits` 1 至 100 项，所有 `old_text`、`new_text`、`create_text` 合计不超过 256 KiB；按数组顺序在内存副本上依次应用，后一项看到前一项的结果。
- 所有编辑先全部校验；任一项失败零写入。写入阶段按文件原子替换；若中途 I/O 失败，返回 `patch_write_failed`，不回滚、不重试，可能已部分生效，必须用 `git_diff` 核对。

### REQ-07 `run_command`

- 入参是结构化 argv（`command` + `args`），不经过 Shell；不得解释管道、重定向、命令替换、通配符或环境变量赋值。
- 只允许第 7.4 节命令白名单中的“可执行文件 + 子命令/参数模式”；仅匹配可执行文件名不算通过。首批白名单为 `python -m unittest`、`python -m pytest`、`pytest`、`npm test`、`cargo test`、`go test`，以及 `git` 只读子命令 `status`、`log`、`show`。不放行 `npm run <任意脚本>`、`python -m` 其他模块、项目配置扩展白名单。
- cwd 默认仓库根，必须位于允许的工作区范围内（`danger-full-access` 除外）；参数中的路径不得指向工作区外或敏感文件。默认超时 120 秒，最大 600 秒；超时尽力终止子进程树并返回 `timeout` 观察，不自动重试。
- 退出码非零是**命令结果**，不是工具失败；stdout/stderr 合计保留末尾最多 32 KiB，按字段截断并标记，保证序列化观察不超过 32 KiB。
- 子进程环境继承父进程后剔除全部 `CODEAGENT_*` 变量（包括 `CODEAGENT_LITE_MODEL_*` 和 `CODEAGENT_LITE_BOCHA_API_KEY`）；不提供 stdin；完整细节见 A-19 interim。

### REQ-08 `git_diff`

- 只读工具，所有沙箱下允许；默认展示工作区相对 `HEAD` 的统一 diff（包含已暂存和未暂存改动），并列出、展示未跟踪文件内容 diff；`staged=true` 时只展示暂存区，不包含未跟踪文件。
- 无 `HEAD` 的空仓库以空树为基线展示已跟踪文件和未跟踪文件；`git_diff` 不修改索引和工作区。
- 使用固定参数调用 `git`，禁用外部 diff 和 textconv，不启动分页器，不执行 Shell；超时或 git 不可用返回稳定错误。
- 输出中必须省略敏感文件对应的 diff 段，并标记 `omitted_sensitive`；二进制文件以摘要表示，不输出二进制正文；工具观察中的 `diff` 上限 32 KiB，超出截断并标记。最终展示的基线对比 diff 见 REQ-15。

### REQ-09 模型接入与流式 tool calling

- 新命令默认使用真实模型 `live`；`--model mock` 使用离线 mock provider，不要求任何环境变量。`demo` 子命令保留 001 的默认 mock 和 `--model live`。
- 真实模型配置沿用现有环境变量名（读取位置 `codeagent_lite/__main__.py:63-66`；`codeagent_lite/providers.py` 的 `LiveModel` 接收这三个值）：
  - `CODEAGENT_LITE_MODEL_API_KEY`
  - `CODEAGENT_LITE_MODEL_NAME`
  - `CODEAGENT_LITE_MODEL_BASE_URL`
- `live` 模式缺任一项时，在创建会话和调用模型之前以退出码 1 `invalid_config` 结束；错误输出只列缺失的变量名，不列变量值。其他配置非法（如 URL 非法）也返回 1 `invalid_config`，不回显值。
- 真实模型只支持 OpenAI 兼容的 Chat Completions 接口，使用 `stream: true` 和 `tools`；密钥只从环境变量读取，不出现在命令行、会话文件、日志、账本、错误输出或子进程环境。
- 流式响应按 `delta.tool_calls` 的 `index` 累积每个工具调用的 `id`、`function.name` 和 `function.arguments` 分片；每个工具参数 JSON 必须完整解析后才交给网关。一个回合可包含多个工具调用，或在不带工具调用时给出非空最终答复；截断 JSON、缺失 index/name、非法协议按 `invalid_decision` 处理。
- 远程 Base URL 必须是 HTTPS；显式 loopback 地址可以是 HTTP；沿用 001 的 URL 校验思路（`codeagent_lite/providers.py:70-94`）。超时默认 120 秒，可配置；`--model-timeout` 非正数按命令行参数非法返回 4。
- 不自动重试、不自动重定向、失败不回退到 mock、不切换到其他模型；超时和 HTTP/流错误明确返回 `model_error`。
- 默认测试必须离线、无密钥、零费用；真实服务测试放 `integration/`，默认测试不发现、不执行。

### REQ-10 权限三档与策略边界

- `--sandbox` 三档：`read-only`、`workspace-write`（默认）、`danger-full-access`。
- `read-only`：只允许四个只读工具；`apply_patch`、`run_command` 永远拒绝，审批和 `--full-auto` 都不能覆盖。
- `workspace-write`：读写和命令限制在仓库根内；路径经规范化、真实路径解析后仍须在根内；符号链接逃逸拒绝。
- `danger-full-access`：仅解除工作区路径边界；敏感文件拒绝、命令白名单、审批和账本仍然生效。
- 策略边界至少包含：路径校验（绝对路径、`..`、符号链接逃逸、大小写/平台差异）、命令白名单、敏感文件拒绝。敏感文件清单见 6.2，在所有沙箱档位都拒绝；`.env.example`、`.env.sample` 放行。
- 第一版不是操作系统级沙箱：不限制进程权限、网络、系统调用、环境变量读取或任意用户文件访问；不得在文档、帮助或 UI 中声称“隔离”“安全沙箱”“无法逃逸”。

### REQ-11 审批模型

- 审批按键：`y=允许一次`、`a=本会话都允许`、`n/回车=拒绝`；其他按键按拒绝处理。新命令取消 001 的精确 `yes`；`demo review` 继续保留精确 `yes`。
- 审批前必须展示工具名、目标（路径/命令/摘要）、影响范围和当前沙箱；等待期间不得派发第二个工具请求。
- 允许一次只对当前调用生效。本会话授权的粒度：
  - `apply_patch`：覆盖当前仓库工作区内非敏感文件的后续 `apply_patch`；工作区外（仅 `danger-full-access` 可用）仍需逐次审批。
  - `run_command`：只覆盖相同 `command` 与 `args` 的后续调用。
  - 不跨 `resume`、不跨沙箱切换、不跨新会话。
- 用户拒绝（含 `n`、回车、无效按键）作为拒绝观察返回模型，模型可换方案或收尾；同轮其他调用继续判定，交互会话继续。
- 审批中 EOF 按拒绝处理并结束当前任务：不执行、不扣预算；任务终态 `stopped`（2，`approval_eof`）；交互会话若仍有输入则回到提示符，否则随 EOF 退出 0；一次性命令退出 2。
- 只有两种情况判 `blocked`（退出码 3）：`exec` 非终端审批不可用；模型在最后一次拒绝/策略拒绝后没有成功工具调用就给出最终答复（`blocked_after_denial`）。一次性非 TTY 的审批不可用作为拒绝观察返回模型，不直接判 `blocked`；若模型随后无成功工具调用就收尾，则落入第二种情况。
- `demo review` 继续保留 001 的精确 `yes`、等待和拒绝行为，不受新审批选项影响。
- 除 `exec --full-auto` 外，不得增加任何自动确认、跳过审批或预置审批的选项、环境变量、配置项或测试后门。

### REQ-12 非交互 `exec`、`--full-auto` 与 `--json`

- `codeagent exec` 不显示交互提示、不读取确认输入；非终端默认拒绝 `apply_patch` 和 `run_command`（`approval_unavailable`，退出码 3），只读任务可正常完成。
- `--full-auto` 只适用于 `exec`：把本运行中符合沙箱、路径、敏感文件、命令白名单的写文件和执行命令从 `ask` 提升为 `allow`；不改变沙箱档位，不绕过 `read-only`，不绕过敏感文件拒绝和命令白名单，不持久化到会话或恢复后的运行。可与 `danger-full-access` 同用，但输出必须显著标记 `full_auto=true`。
- `--full-auto` 不适用于非 TTY 一次性命令；在 `codeagent "<任务>"` 上使用返回 4。
- `--json` 只适用于 `exec`：stdout 只输出一个 UTF-8 JSON 对象加单个换行，不输出 ANSI、进度条或额外日志；字段至少包含 `version`、`session_id`、`status`、`reason`、`exit_code`、`full_auto`、`final_message`、`diff`、`ledger`。`full_auto` 为布尔值；`ledger` 只含安全字段。
- 人读输出在使用 `--full-auto` 时必须包含醒目的 `full_auto=true` 行或标识；JSON 的 `full_auto` 字段为 `true`。退出码仍按第 5.3 节新表。

### REQ-13 会话持久化与 `resume`

- 会话目录为 `~/.codeagent-lite/sessions/`，每个会话一个 `<session-id>.jsonl`；首行是会话头（版本、session_id、repo_root、创建时间、模型、沙箱、基线状态清单、基线 diff 摘要），后续每行一个事件，追加写入，不覆盖历史。
- 基线在会话开始时记录：`git status` 清单和基线 diff 摘要；`resume` 使用会话头中记录的基线，不重新采集。
- 至少记录：用户任务、模型消息/工具调用（含 `model_call_id`）、网关分配的 `dispatch_id`、工具结果、审批选择（只记选择，不记原始输入）、状态变化、最终 diff。不得记录 API Key、原始确认输入、异常 traceback、模型请求/响应原文。
- `resume` 规则：无 ID 时选当前仓库最近一次会话；必须同仓库根；可用 `--sandbox`/`--model` 覆盖会话记录；不支持 `resume` 带新任务一次性执行；恢复后进入交互循环。
- `resume` 恢复会话历史、基线、账本和仓库绑定；不重新执行任何历史工具调用；未完成的待审批调用标记为取消，不自动批准；本会话授权不恢复。
- 会话 ID 必须匹配安全字符集，禁止路径分隔符和 `..`；不存在、损坏、仓库不匹配分别返回稳定错误码（4）。损坏会话不得静默截断或继续追加。
- 会话不自动清理、不加密；文件权限按 r1：POSIX 目录 0700、文件 0600，Windows 尽力而为；文档必须写明留存事实。清理命令和保留期限延后（A-08）。

### REQ-14 自动加载 `AGENTS.md`

- 新会话和 `resume` 时自动读取仓库根 `AGENTS.md`（若存在且为 UTF-8 普通文件），作为项目指令放入模型上下文；内容不得改变沙箱、审批、路径、敏感文件或命令策略。
- 只读仓库根，不递归子目录；超过 32 KiB 时截断并标记；不存在时正常继续；非法 UTF-8 或不可读时忽略并在安全诊断中说明，不导致启动失败。
- 会话进行中不自动重读；`AGENTS.md` 被修改后，下次会话或 `resume` 才生效（A-15 interim）。

### REQ-15 输出、diff 展示、完成语义与脱敏

- 会话开始时记录基线：`git status` 清单 + 基线 diff 摘要。任务结束时的最终展示必须分开标注：
  - **本次会话改动**：会话期间新建的未跟踪文件（列出并展示内容 diff）、基线时干净而当前有改动的文件、基线时已有改动且会话期间继续修改的文件（标注“叠加在基线改动上”）。
  - **会话开始前已存在的改动**：基线状态清单与基线 diff 摘要。
  - 敏感文件仍在两段中省略；同一文件同时有基线和会话改动时，不得把基线改动静默算作本次会话改动。
- 任务结束前必须捕获最终 diff（无论是否有写入）并展示；捕获失败时以 `stopped`（2，`diff_unavailable`）结束，不报告 `completed`。运行时内部捕获 diff 是只读系统动作，不经审批、不扣工具调用预算，但必须在账本记录事件；最终展示 diff 上限 256 KiB，超出截断并标记。
- `completed` 只表示“模型给出了最终答复，且必要的 diff 已捕获”，**不保证测试通过或任务目标已达成**；最终答复和 diff 由用户核对。
- `tool_error` 作为观察返回模型，不必然终止；内部未预期异常按 `failed`（退出码 1）处理，`tool_error` 不在此列。
- 中断：交互模式 Ctrl-C 取消当前任务并回到提示符，不退出会话；一次性/`exec` 被中断退出码 130，终态 `interrupted`，不执行后续工具，不自动重试。
- 非 JSON 模式：最终答复和 diff 写 stdout；进度、审批提示和诊断写 stderr（交互 TTY 可用 rich 呈现）。`exec --json` 只按 REQ-12 输出 JSON。
- stdout、stderr、日志、账本视图、会话文件、JSON 输出不得包含 API Key、模型请求/响应正文、原始确认输入或异常原文；工具观察中的仓库内容只用于模型上下文和用户可见的 diff，不写入账本安全视图。未预期异常只输出稳定错误码和脱敏摘要，不输出 traceback。

### REQ-16 与 001 的兼容性

- 旧入口 `codeagent-lite` 和 `python -m codeagent_lite` 保留，文档标注为旧入口；其行为与 `codeagent` 主命令一致（包括新命令面、`demo` 子命令和退出码），不维护两套语义。
- `codeagent demo` 等价于 001 的 `demo`；`codeagent demo review` 等价于 001 的 `review`。参数合法时，正常路径的 stdout、stderr 和运行时退出码必须与 001 逐字节一致，包括 `review` 管道输入拒绝（退出码 3）和环境配置非法（退出码 1）。
- `demo` 子命令保留 001 的选项语义：`--model live`、`--model-timeout`、`--search bocha`、`--search-limit`、`--search-timeout`；博查入口与旧选项保留，非目标只约束新命令面；默认仍是模拟模型与离线样例。
- `demo`/`review` 继续使用虚拟片段、内存标记和精确 `yes`，不读写真实项目文件、不启动子进程、不联网（显式启用真实模型/博查时除外，按 001 行为）。
- 命令行参数非法（未知选项、缺值、非法枚举、`--model-timeout` 非正数、`--search-limit` 非正整数等）按 002 统一规则返回 4；这是对 001 冻结表的唯一窄例外，环境变量/配置非法仍返回 1。

### REQ-17 依赖与 Python 版本

- `requires-python >=3.11` 不变；目标平台仍为 Windows 与 Linux。
- 运行时第三方依赖只允许 `httpx`、`rich`、`prompt_toolkit`（可少用或不用），不得引入其他运行时框架；构建仍可用 setuptools。
- 依赖只定下限、不锁版本；具体下限在 plan 阶段确定（A-18）。测试矩阵维持 Windows/Linux × CPython 3.11/3.12。
- 默认测试离线、无密钥、零费用；不构建、不安装、不联网；真实模型和真实 Git 远端测试放 `integration/`，默认测试不发现。

### REQ-18 非目标边界

- 第 2.2 节列出的非目标不得以命令、选项、工具、依赖或默认行为出现；工具注册表、CLI 命令表、依赖表和子进程调用清单必须能证明这一点。
- 不得自动 `git commit`/`push`；不得在新命令面调用搜索服务；不得提供 MCP、子 Agent、云端执行或 IDE 集成；`demo` 的博查入口按 REQ-16 保留。

### REQ-19 中文“为什么”注释

- 关键代码路径必须用中文注释说明**为什么**这样做，至少覆盖：网关阶段顺序、拒绝不扣预算、`dispatch_id` 幂等与恢复不重放、预算预检在审批之前、写超时不重试、路径/符号链接校验、敏感文件拒绝、命令白名单、审批作用域、`--full-auto` 边界、会话恢复、流式多工具调用解析、diff 基线与脱敏、子进程环境清理。
- 注释不得只复述代码“做了什么”，也不得写与实现不符的安全声明。

## 5. 命令与选项接口

### 5.1 命令表（新命令面）

| 命令 | 形态 | 交互/终端 | 行为 |
| --- | --- | --- | --- |
| `codeagent` | 无位置参数 | 需要 TTY；无 TTY 返回 4 `tty_required` | 在当前 Git 仓库启动新会话并进入交互循环；EOF 正常退出 0；每次输入作为同一会话的新任务；Ctrl-C 取消当前任务回到提示符，不退出会话。 |
| `codeagent "<任务>"` | 恰好一个任务字符串 | TTY 下可审批；非 TTY 时审批不可用作为拒绝观察 | 一次性任务；创建新会话；完成后退出。非 TTY 不提供 `--full-auto`；需要自动化请用 `exec`。 |
| `codeagent exec [选项] "<任务>"` | 必须有任务 | 永不提示；不读确认输入 | 非交互执行；支持 `--json`、`--full-auto`；默认拒绝写文件和执行命令。 |
| `codeagent resume [选项] [SESSION_ID]` | 可选会话 ID | 需要 TTY；无 TTY 返回 4 | 恢复指定会话；无 ID 时选当前仓库最近一次会话；必须同仓库根；可改 `--sandbox`/`--model`；不支持带新任务；恢复后进入交互循环。 |
| `codeagent demo [demo\|review] [001 选项]` | 默认 `demo` | 不需要 TTY（`review` 的真实终端确认除外） | 001 兼容入口；`demo` 等价旧 `demo`，`review` 等价旧 `review`；正常输出和运行时退出码冻结；博查入口保留。 |
| `codeagent -h` / `codeagent --help` | 顶层或子命令后 | 不需要 TTY | 输出帮助并以 0 退出；不读仓库、不读密钥、不建会话、不调用模型/工具。 |

旧入口 `codeagent-lite` 与 `python -m codeagent_lite` 保留，接受与 `codeagent` 相同的命令面和选项，语义相同。第一个位置参数恰为 `exec`、`resume`、`demo` 时按子命令解析；要把这些词作为任务字面量，使用 `codeagent -- "<任务>"`。

### 5.2 选项表

| 选项 | 适用命令 | 取值/默认 | 语义 |
| --- | --- | --- | --- |
| `-h`, `--help` | 全部 | 无 | 输出帮助，退出 0；`demo` 子命令也新增此帮助，不改变正常输出。 |
| `--sandbox` | 交互、一次性、`exec`、`resume` | `read-only`、`workspace-write`（默认）、`danger-full-access` | 设置沙箱档位；`resume` 未显式指定时沿用会话记录；切换档位使本会话授权失效。 |
| `--model` | 新命令 | `live`（默认）或 `mock` | `live` 读取 `CODEAGENT_LITE_MODEL_*`；`mock` 离线且不要求环境变量。`demo` 子命令仍只接受旧的 `--model live`，默认 mock。 |
| `--model-timeout` | 新命令、`demo` | 正数秒，默认 120 | 模型请求超时；非正数按命令行参数非法返回 4。 |
| `--json` | 仅 `exec` | 布尔，默认关 | stdout 只输出一个 JSON 对象；其他命令使用返回 4。 |
| `--full-auto` | 仅 `exec` | 布尔，默认关 | 在策略允许范围内自动批准写文件和执行命令；可与 `danger-full-access` 同用；输出显著标记 `full_auto=true`；不适用于非 TTY 一次性命令。 |
| `--model live` | 仅 `demo` | 旧语义 | 001 兼容；启用真实模型。 |
| `--search bocha` | 仅 `demo` | 旧语义 | 001 兼容；保留博查入口。 |
| `--search-limit` | 仅 `demo` | 正整数 | 001 兼容；每次运行真实搜索调用上限；非正整数返回 4。 |
| `--search-timeout` | 仅 `demo` | 正数秒，默认 10 | 001 兼容；博查请求超时；非正数返回 4。 |

新命令面没有 `--yes`、`--auto-approve`、`--dangerously-skip-permissions`、`--no-confirm` 等选项，也没有对应环境变量。`--full-auto` 是唯一显式预授权，且只存在于 `exec`。002 不提供预算调整的 CLI/配置选项。

### 5.3 退出码表

**新命令面（交互、一次性、`exec`、`resume`）**

| 退出码 | 终态 | 含义 | 典型 reason |
| --- | --- | --- | --- |
| 0 | `completed` / help / closed | 任务完成、帮助显示、交互正常退出 | `completed`、`help`、`closed` |
| 1 | `failed` | 环境/配置、模型、协议、会话或内部异常 | `invalid_config`、`model_error`、`invalid_decision`、`session_error`、`internal_error` |
| 2 | `stopped` | 达到预算、上下文、diff 或审批 EOF 停止 | `max_turns`、`max_tool_calls`、`context_budget_exceeded`、`diff_unavailable`、`approval_eof` |
| 3 | `blocked` | 仅两种情况：`exec` 非终端审批不可用；模型在最后拒绝/策略拒绝后无成功工具调用就收尾 | `approval_unavailable`、`blocked_after_denial` |
| 4 | `usage` | 命令行参数非法、环境不满足或会话定位错误 | `invalid_usage`、`invalid_option`、`invalid_option_value`、`not_git_repo`、`task_required`、`tty_required`、`session_not_found`、`session_corrupt`、`session_repo_mismatch` |
| 130 | `interrupted` | 一次性/`exec` 被中断 | `interrupted` |

说明：交互模式的进程退出码只反映会话正常退出（EOF 为 0）；单个任务的 `blocked`/`stopped` 状态记录在任务结果和账本中，会话继续。一次性/`exec` 的进程退出码按上表。`tool_error` 是观察，不是终态 reason。命令行参数值非法（未知选项、缺值、非法枚举、`--model-timeout` 非正数等）一律为 4；环境变量/配置缺失或非法才为 1。

**`codeagent demo` 子命令**

| 退出码 | 终态 | 001 原因示例 |
| --- | --- | --- |
| 0 | `completed` | 样例核验通过 |
| 1 | `failed` | 环境配置非法（如 live 缺变量）、`model_error`、`invalid_decision`、`tool_error` |
| 2 | `stopped` | `max_turns`、`constraint_budget_exceeded`、`context_budget_exceeded`、`unverified` |
| 3 | `blocked` | `unknown_tool`、`invalid_arguments`、`out_of_scope`、`search_budget_exceeded`、`policy_denied`、`confirmation_declined`、`confirmation_unavailable`、`invalid_confirmation` |
| 4 | `usage` | 命令行参数非法（未知选项、缺值、非法枚举、`--model-timeout` 非正数等） |

`demo` 参数合法时的输出格式与 0/1/2/3 运行时表冻结；命令行参数非法按 002 统一规则返回 4，是唯一窄例外。`demo` 的 `--model-timeout 0`、未知选项等走 4；`demo --model live` 缺环境变量仍走 1 `invalid_config`。上述“`tool_error` 是观察、不是终态 reason”的说明适用于新命令面；`demo` 继续按 001 表把 `tool_error` 归入 `failed`。

## 6. 权限与审批模型

### 6.1 沙箱与工具矩阵

| 工具 | `read-only` | `workspace-write`（默认） | `danger-full-access` |
| --- | --- | --- | --- |
| `list_files` | allow | allow | allow |
| `read_file` | allow | allow | allow |
| `search_text` | allow | allow | allow |
| `git_diff` | allow | allow | allow |
| `apply_patch` | deny（审批/`--full-auto` 均不可覆盖） | ask（审批或 `exec --full-auto`） | ask（路径边界解除；敏感文件/命令白名单仍拒绝） |
| `run_command` | deny（审批/`--full-auto` 均不可覆盖） | ask（审批或 `exec --full-auto`；白名单 + 根内 cwd） | ask（审批或 `exec --full-auto`；白名单仍在） |

`exec` 无 `--full-auto` 时，`ask` 一律变为 `approval_unavailable`，不提示、不执行、退出码 3。`read-only` 下的 `deny` 不因 `--full-auto` 改变。

### 6.2 策略边界

1. **路径校验**：拒绝 NUL、绝对路径越界、`..` 逃逸、符号链接真实路径逃逸；Windows 盘符、大小写、UNC、8.3 短名按真实路径规则处理。`workspace-write` 和 `read-only` 限制在仓库根；`danger-full-access` 只解除该路径边界。
2. **敏感文件拒绝**：所有工具、所有沙箱档位都拒绝读取、搜索、修改、执行或通过 diff 泄漏敏感文件。清单沿用 r1：`.git/` 任意路径段、`.env`、`.env.*`、`*.pem`、`*.key`、`*.p12`、`*.pfx`、`*.kdbx`、`id_rsa*`、`id_ed25519*`、`.ssh/`、`.aws/`、`.gnupg/`；例外：`.env.example`、`.env.sample` 放行。匹配大小写不敏感，避免跨平台绕过；`danger-full-access` 仍拒绝敏感文件。
3. **命令白名单**：`run_command` 只接受第 7.4 节表中的可执行文件与子命令/参数模式；拒绝 Shell 解释、`-c`/`-e`/`/c`/`-Command` 等任意代码入口、管道、重定向、命令替换、环境变量赋值和绝对路径可执行文件。参数中的路径不得指向工作区外或敏感文件。
4. **无 OS 隔离**：不改变用户权限、不限制网络、不隔离文件系统、不限制子进程创建的子进程；`danger-full-access` 尤其危险。`run_command` 运行测试即执行仓库代码，策略边界不能阻止恶意仓库代码本身。

### 6.3 审批流程

```text
收到调用 → 权限（工具级；参数可读时含路径/敏感文件/命令白名单） → Schema
  ├─ 任一拒绝 → deny 观察（不扣预算）
  └─ 通过 → 幂等
        ├─ 命中 (session_id, dispatch_id) → 返回已记录观察（不审批、不扣预算）
        └─ 新调用 → 预算预检
              ├─ 不足 → deny max_tool_calls（不询问审批、不扣预算）
              └─ 通过 → 需要审批？
                    ├─ 否 → 执行扣费
                    └─ 是 → waiting（不扣费）
                          ├─ 允许 → 执行扣费
                          └─ 拒绝/无效按键 → 拒绝观察；继续同轮其他调用
                                └─ EOF → 拒绝并结束当前任务（stopped 2, approval_eof）
```

- 审批展示必须包含：工具名、目标、影响范围、当前沙箱、是否会被本次选择持久化。
- 按键：`y=允许一次`、`a=本会话都允许`、`n/回车=拒绝`；其他按键按拒绝处理。
- 本会话授权粒度：`apply_patch` 覆盖当前仓库工作区内非敏感文件；`run_command` 只覆盖相同 `command` 与 `args`；不跨 `resume`、不跨沙箱切换、不跨新会话。
- 用户拒绝作为观察返回模型，模型可换方案或收尾；同轮其他调用继续判定；交互会话继续。
- 只有两种情况判 `blocked`：`exec` 非终端审批不可用；模型在最后一次拒绝/策略拒绝后没有成功工具调用就给出最终答复（`blocked_after_denial`）。
- `demo review` 保持 001 的精确 `yes` 批准和 `confirmation_declined`/`confirmation_unavailable` 语义。

## 7. 工具契约

### 7.1 通用规则

- 所有路径为 UTF-8 字符串，1 至 4096 字节；相对路径以仓库根解析；禁止 NUL；`workspace-write`/`read-only` 下解析后的真实路径必须在仓库根内；`danger-full-access` 下允许绝对路径，但仍做敏感文件检查。
- 敏感文件拒绝在所有工具和所有沙箱生效；拒绝码 `sensitive_file_denied`。符号链接不跟随到允许范围之外；越界码 `out_of_scope`。
- 统一观察信封：成功为 `{"status":"ok","code":"ok","data":{...}}`；失败为 `{"status":"error","code":"<稳定码>","data":{...}}`。单个工具观察（含信封）序列化后上限 32 KiB；超限截断并标记。模型可见的 `data` 不得含异常原文或密钥。
- 网关拒绝（`invalid_arguments`、`out_of_scope`、`sensitive_file_denied`、`command_not_allowed`、`sandbox_denied`、`approval_denied`、`approval_unavailable`、`max_tool_calls`）不调用处理器；账本只记安全字段。`tool_error` 作为观察返回模型，不自动终止。
- 二进制文件：前 8192 字节含 NUL 或 UTF-8 解码失败即视为二进制；不得以文本工具读取或打补丁。
- 账本/会话中的调用编号使用 `dispatch_id`；`model_call_id` 仅作模型侧关联，不用于幂等。

### 7.2 工具表

| 工具 | 入参（JSON 对象） | 成功出参 | 主要失败码 |
| --- | --- | --- | --- |
| `list_files` | `path?`（默认 `.`）、`depth?`（1..3，默认 1）、`limit?`（1..500，默认 200） | `entries:[{path,type:"file"\|"dir"\|"symlink"}]`、`truncated` | `path_not_found`、`not_a_directory`、`out_of_scope`、`sensitive_file_denied`、`invalid_arguments` |
| `read_file` | `path`（必填）、`start_line?`（>=1）、`end_line?`（>=start） | `path`、`start_line`、`end_line`、`total_lines`、`content`、`truncated` | `file_not_found`、`not_a_file`、`binary_file`、`file_too_large`、`invalid_range`、`out_of_scope`、`sensitive_file_denied` |
| `search_text` | `query`（必填，1..200 字符）、`path?`、`glob?`、`max_results?`（1..200，默认 50） | `matches:[{path,line,column,text}]`、`truncated` | `invalid_query`、`invalid_glob`、`path_not_found`、`out_of_scope`、`sensitive_file_denied` |
| `apply_patch` | `edits`（必填，1..100 项，每项为 update 或 create 结构，见 7.3） | `files_changed:[{path,action:"update"\|"create"}]`、`edits_applied` | `invalid_patch`、`patch_conflict`、`patch_write_failed`、`timeout`、`binary_file`、`out_of_scope`、`sensitive_file_denied` |
| `run_command` | `command`（必填）、`args`（字符串数组，必填）、`cwd?`、`timeout_seconds?`（1..600，默认 120） | `exit_code`、`stdout`、`stderr`、`timed_out`、`stdout_truncated`、`stderr_truncated` | `command_not_allowed`、`cwd_out_of_scope`、`spawn_failed`、`timeout`、`invalid_arguments`、`out_of_scope` |
| `git_diff` | `path?`、`staged?`（默认 false） | `diff`、`truncated`、`omitted_sensitive`、`files_changed` | `not_a_repo`、`git_unavailable`、`diff_too_large`、`timeout`、`out_of_scope`、`sensitive_file_denied` |

### 7.3 各工具细则

**`list_files`**：按 `path` 字典序返回，目录以 `/` 结尾；不跟随符号链接；不返回 `.git` 内部；隐藏文件默认包含；不返回敏感文件。`depth` 以给定目录为 1；`limit` 截断时 `truncated=true`；序列化观察不超过 32 KiB。

**`read_file`**：行号 1 起、闭区间；不传范围时从第 1 行开始，最多 1000 行或 32 KiB 内容（先到为准）并标记 `truncated`；加上信封后若超过 32 KiB，继续截断内容并标记；保留原始换行风格。范围越界、反向、超限按 `invalid_range` 或截断处理。文件大于 1 MiB 时默认拒绝 `file_too_large`，可显式指定小范围读取。

**`search_text`**：字面量、大小写敏感的 UTF-8 子串搜索；不做正则，避免回溯风险；按 `path,line,column` 排序；每行 `text` 最多 500 字符；跳过二进制、敏感文件、`.git`、大于 1 MiB 的文件；扫描最多 5000 个文件，超限时 `truncated=true`；观察不超过 32 KiB。

**`apply_patch`**：入参为 `{"edits":[...]}`，每项为 `{path, old_text, new_text}` 或 `{path, create_text}`，不得同时含两类字段或额外字段。路径为仓库相对路径，不得是绝对路径、`..`、符号链接逃逸、敏感文件、`.git`、二进制文件。`old_text` 必须非空且在编辑到该项时的虚拟文件内容中恰好出现一次；零次或多次返回 `patch_conflict`。`create_text` 仅当文件在原始工作区和虚拟副本中都不存在、父目录存在且在工作区内时允许；文件已存在返回 `patch_conflict`，父目录不存在返回 `invalid_patch`。按 `edits` 顺序在虚拟副本上应用；全部校验通过后才写入。写入阶段逐文件原子替换；中途 I/O 失败返回 `patch_write_failed`，不自动重试或回滚，可能已部分生效，必须用 `git_diff` 核对。超时按写操作失败处理，不自动重试。不支持删除、重命名、改权限、二进制；这些情况返回 `invalid_patch` 或 `binary_file`。

**`run_command`**：`args` 为数组，不拼接 Shell 字符串；不提供 stdin（直接关闭或空）；默认超时 120 秒，最大 600 秒；超时尽力终止子进程树并返回 `timeout` 观察，不自动重试。stdout/stderr 合计保留末尾最多 32 KiB，按字段截断并标记，保证序列化观察不超过 32 KiB；非零退出码正常返回 `status=ok` 和 `exit_code`。子进程环境继承父进程后剔除全部 `CODEAGENT_*` 变量；白名单匹配和拒绝规则见 6.2 与 7.4。

**`git_diff`**：默认等价于 `git --no-pager diff --no-color --no-ext-diff --no-textconv HEAD`，并追加未跟踪文件的内容 diff；`staged=true` 时只展示暂存区；`path` 过滤到指定路径；无 `HEAD` 时以空树为基线。输出按文件段解析，敏感文件段整段省略并计数；二进制文件只输出摘要；工具观察中的 `diff` 最多 32 KiB，连同信封超过 32 KiB 时继续截断并标记 `truncated`。不得修改索引或工作区。

### 7.4 命令白名单（`run_command` 首批）

白名单按“可执行文件 + 固定子命令/前缀 + 参数模式”匹配；可执行文件必须来自 `PATH`，不得是绝对/相对路径；不经过 Shell；未列出的组合一律拒绝。参数中的路径必须位于工作区内且不指向敏感文件。

| 可执行文件 | 固定子命令/前缀 | 允许的参数模式 | 明确拒绝 |
| --- | --- | --- | --- |
| `python` | `-m unittest` | `-v`、`-q`、`-f`、`-k <pattern>`、`discover`、`-s <dir>`、`-p <pattern>`、`-t <dir>`、工作区内测试模块/路径 | `-c`、其他 `-m` 模块、绝对路径、工作区外路径、Shell 解释 |
| `python` | `-m pytest` | `-q`、`-v`、`-x`、`-s`、`--maxfail=N`、`-k <expr>`、`-m <expr>（pytest marker）`、`--tb=short\|long\|line`、工作区内路径 | `-p` 插件、`--pyargs`、其他 `-m` 模块、绝对/工作区外路径 |
| `pytest` | 无 | 同 `python -m pytest` | 同左 |
| `npm` | `test` | 无额外参数，或 `--silent` | `npm run <任意脚本>`、其他子命令、额外参数 |
| `cargo` | `test` | `-q`、`--all`、`--workspace`、`--lib`、`--bins`、`--tests`、`--no-fail-fast`、测试名过滤、`-- <测试参数>` | 其他子命令、工作区外路径、`--manifest-path` 越界 |
| `go` | `test` | 包模式 `./...`、工作区内 `./path`、`-v`、`-run <regex>`、`-count=N`、`-race`、`-short` | `-exec`、其他子命令、绝对/工作区外路径 |
| `git` | `status` | `--short`、`-s`、`--branch`、`-b`、`--porcelain`、工作区内路径 | 写操作、`--output`、Shell 解释 |
| `git` | `log` | `--oneline`、`--decorate`、`-n <N>`、`--stat`、`--name-only`、修订号、工作区内路径 | 写操作、`--output`、外部 diff |
| `git` | `show` | `--stat`、`--oneline`、`--name-only`、`--no-patch`、修订号、工作区内路径 | `--ext-diff`、`--textconv`、`--output`、写操作 |

## 8. 会话、AGENTS.md 与上下文

### 8.1 会话 JSONL

- 路径：`~/.codeagent-lite/sessions/<session-id>.jsonl`；目录在 POSIX 下以 0700 创建，文件以 0600 创建（Windows 尽力而为）。
- 首行 `type=session`，含 `version`、`session_id`、`repo_root`、`created_at`、`model`、`sandbox`、基线状态清单、基线 diff 摘要。后续事件含 `type`、`seq`，至少覆盖 `user`、`assistant`、`tool_call`、`tool_result`、`approval`、`status`、`diff`。
- 工具调用事件记录网关分配的 `dispatch_id` 和模型给出的 `model_call_id`；`dispatch_id` 在会话内唯一单调，`model_call_id` 只作关联。
- 追加写入，不覆盖；同一会话的 `seq` 单调递增。
- 不写入 API Key、原始确认输入、异常 traceback、模型请求/响应原文；会话文件可包含模型可见的代码/命令结果和 diff。
- 不自动清理、不加密；文档必须写明留存事实；清理命令和保留期限延后（A-08 interim）。
- `resume` 使用会话头记录的基线；逐行解析；任何非 JSON 行、未知事件类型、缺少必要字段都视为 `session_corrupt`，不静默修复、不继续追加。`tool_call` 无终态 `tool_result` 时标记取消，不自动执行。本会话授权不恢复。

### 8.2 AGENTS.md

- 只读取仓库根 `AGENTS.md`，最多 32 KiB；以明确分隔的“项目指令（不可覆盖系统/策略）”放入模型上下文。
- 不递归子目录；不读取仓库外文件；不跟随符号链接到仓库外；非法 UTF-8 或不可读时忽略并记录安全诊断。
- 内容只能影响模型建议，不能修改沙箱、审批、路径、敏感文件、命令白名单；策略检查独立于模型输入。
- 会话中不重读；修改后下次会话或 `resume` 才生效（A-15 interim）。

### 8.3 上下文与完成

- 默认预算：`max_turns=30`、`max_tool_calls=60`、`max_context_bytes=256 KiB`；002 不提供 CLI/配置调整入口，测试注入小值。
- 模型输入包含：系统约束、任务、仓库根、沙箱、工具目录、AGENTS.md（若有）、最近会话消息/工具交互、预算剩余。
- 单个工具观察序列化后不超过 32 KiB；上下文按 UTF-8 字节计量，硬约束（任务、沙箱、系统说明）不截断；最近一次完整工具交互必须可容纳；旧交互从旧到新丢弃；装不下时停止，不调用模型/工具。
- 任务结束时捕获最终 diff，并按“本次会话改动/会话开始前已存在的改动”展示；捕获失败则 `stopped`（2，`diff_unavailable`）。`completed` 不表示测试通过或任务目标已达成。

## 9. 与 001 的兼容性

| 001 对象 | 002 处理 | 验证方式 |
| --- | --- | --- |
| `codeagent-lite` 与 `python -m codeagent_lite` | 保留为旧入口，行为与 `codeagent` 主命令一致，不维护两套语义 | AC-16 |
| `demo` 命令 | 映射为 `codeagent demo`；默认 mock、无输入、只读虚拟片段；正常 stdout 和运行时退出码 0 冻结 | AC-16 与 001 golden 逐字节比较 |
| `review` 命令 | 映射为 `codeagent demo review`；精确 `yes`、内存标记、运行时退出码 0/2/3 冻结；管道输入仍拒绝 | AC-16；真实终端人工步骤 |
| 旧选项 | `--model live`、`--model-timeout`、`--search*` 保留在 `demo` 子命令；博查入口保留 | AC-16 |
| 001 退出码表 | 仅 `demo` 子命令在参数合法时继续使用；命令行参数非法按 002 统一返回 4；新命令使用 5.3 新表 | AC-16、AC-01 |
| 001 核心模块 | 可复用 `contracts`、`context`、`gateway`、`ledger`、`runtime`、`providers` 的思路，但必须扩展六工具、`dispatch_id` 幂等、预算预检、多工具调用、流式协议；不得把 001 的虚拟任务约束硬套到编码任务 | 代码审查 + AC-03/09 |
| 001 文档与测试 | 实现阶段同步 `docs/spec.md`、`docs/architecture.md`、`docs/plan.md`、`docs/tests.md`、`docs/tasks.md`、README、AGENTS.md；本轮不改 | 后续阶段人工核对 |

## 10. 验收标准

每条 AC 与 REQ 一一对应；自动化用例默认离线、无密钥、零费用；需要真实终端或真实服务的部分单列为人工/集成步骤。

| AC | REQ | 类型 | 可观察判据（自动化步骤或人工步骤） |
| --- | --- | --- | --- |
| AC-01 | REQ-01 | 自动 + 人工 | 自动：顶层和每个子命令 `-h/--help` 退出 0，stdout 含用法，fake provider/工具计数为 0，会话目录无新增；未知命令/选项、缺值、非法枚举、`--model-timeout 0`、`--search-limit 0`、`--full-auto` 用于一次性、`resume` 带新任务均返回 4；无 TTY 的 `codeagent` 返回 4；stderr 无 traceback。人工：真实终端 `codeagent` 出现提示，EOF 退出 0。 |
| AC-02 | REQ-02 | 自动 | 临时 Git 仓库及其子目录中运行 mock 任务，模型输入中的根为 `git rev-parse --show-toplevel` 结果、相对路径以根解析；嵌套仓库/submodule/worktree 按 git 自然结果；仓库外运行返回 4 且模型/工具调用为 0；运行前后 `git log` 和远端不变，无 `git commit`/`push` 调用。 |
| AC-03 | REQ-03 | 自动 | 注册表恰为六个工具；用计数处理器断言权限→Schema→幂等→预算预检→审批→执行扣费的顺序，被拒调用处理器 0 次、预算不变；模型两轮都返回 `call_0` 时两次都作为新调用处理；同 `(session_id, dispatch_id)` 重放不再审批、不再执行、不扣预算；一个回合多个调用按序串行、写/命令逐个审批、任一被拒不阻断其他调用、全部观察一起返回；写超时处理器只调用 1 次、无自动重试；`tool_error` 作为观察返回而不自动 failed；模型目录/运行时拿不到处理器引用。 |
| AC-04 | REQ-04 | 自动 | 读取默认预算为 30/60/256 KiB 且无 CLI/配置调整入口；注入小预算：拒绝/取消/审批等待不增加 `used`，`executing` 即使超时也增加；预算不足在询问审批前拒绝且审批计数为 0；幂等重放不扣预算；达到 `max_tool_calls` 停止退出 2；`max_turns` 末轮目录为空且工具请求被拒；上下文少一字节即停止，模型/工具调用为 0，硬约束完整；内部 diff 捕获不增加工具预算。 |
| AC-05 | REQ-05 | 自动 | 临时仓库验证：列目录排序、隐藏文件、`.git` 排除、深度/条数截断；读文件 32 KiB/1000 行先到截断、行范围、换行保留、二进制/超大/非法范围；字面量搜索排序、glob、跳过二进制/敏感/大文件、截断；单个观察序列化不超过 32 KiB；越界、符号链接逃逸、敏感文件（`.env`/`.env.local` 拒绝，`.env.example`/`.env.sample` 放行）、非法参数分别被拒且处理器 0 次。 |
| AC-06 | REQ-06 | 自动 | 结构化 `edits` 更新与新建文件成功，内容/换行正确、`git_diff` 可见；`old_text` 零次或多次出现拒绝；`create_text` 在文件已存在、父目录不存在时拒绝；删除/重命名/改权限/二进制/绝对路径/`..`/符号链接/敏感文件全部拒绝；多项编辑任一项失败零写入；注入 I/O 失败返回 `patch_write_failed`、不重试、`git_diff` 可观察部分生效；超时只尝试一次。 |
| AC-07 | REQ-07 | 自动 | 按 7.4 表运行允许命令；参数含 `;`、`\|`、`$()` 时按字面 argv 传递、不触发 Shell；非零退出码作为正常结果；`npm run <脚本>`、`python -m` 其他模块、项目配置扩展、未列命令、`python -c`、`cmd /c`、管道/重定向、cwd 逃逸、敏感/工作区外路径参数全部拒绝；超时尽力终止进程树且只调用 1 次；子进程环境无任何 `CODEAGENT_*` 变量；stdout/stderr 合计观察不超过 32 KiB 且截断标记正确。 |
| AC-08 | REQ-08 | 自动 | 临时仓库含已暂存/未暂存/未跟踪/二进制/敏感文件改动：默认 diff 含两类 tracked 改动和未跟踪内容 diff，`staged=true` 只含暂存区，`path` 过滤正确；无 `HEAD` 以空树展示；敏感文件段被省略且 `omitted_sensitive` 计数；二进制不输出正文；工具观察 `diff` 最多 32 KiB；外部 diff/textconv 配置不被调用；无仓库/git 不可用返回稳定错误。 |
| AC-09 | REQ-09 | 自动 + 集成 | 自动：默认 `live`；分别缺少 `CODEAGENT_LITE_MODEL_API_KEY`、`CODEAGENT_LITE_MODEL_NAME`、`CODEAGENT_LITE_MODEL_BASE_URL` 时退出 1 `invalid_config`，stderr 只列缺失变量名、不列值，会话/模型调用为 0；`--model mock` 无环境变量可运行；注入假 HTTP 传输（不访问网络）流式返回多个 tool call 分片（按 index）和最终答复，断言 `stream=true`、六个工具、分片正确累积、参数完整后才进网关；密钥不出现在输出/会话/日志；超时、HTTP 错误、截断流返回 `model_error`/`invalid_decision`，无重试、无 mock 回退。集成：真实服务仅人工/独立脚本运行，默认测试不发现。 |
| AC-10 | REQ-10 | 自动 + 人工 | 自动：三档 × 六工具矩阵；`read-only` 写/命令即使审批或 `--full-auto` 仍拒绝；`workspace-write` 路径/符号链接逃逸拒绝；`danger-full-access` 可访问仓库外路径但仍拒绝敏感文件（`.env` 等）和非白名单命令；`.env.example`/`.env.sample` 放行。人工：检查帮助/文档/UI 明确写明“策略边界，不是 OS 沙箱”。 |
| AC-11 | REQ-11 | 自动 + 人工 | 自动：`y` 允许一次只执行一次；`a` 后同一会话的 `apply_patch` 覆盖工作区内非敏感文件、`run_command` 只覆盖相同 command+args，不同 command/args 重新询问；切换沙箱或 `resume` 后授权失效；`n`/回车/无效按键作为拒绝观察，模型继续、同轮其他调用继续、交互会话继续；审批 EOF 返回 2 `approval_eof` 且不执行；一次性非 TTY 的审批不可用作为拒绝观察而非直接 3；仅 `exec` 非终端审批不可用和“最后拒绝后无成功调用即最终答复”判任务终态 `blocked`（退出码 3；交互会话继续）；`demo review` 仍只认精确 `yes`。人工：真实终端新命令显示 y/a/n 提示，无精确 `yes`；`demo review` 仍显示旧提示。 |
| AC-12 | REQ-12 | 自动 | `exec` 无 TTY 无 `--full-auto`：只读任务成功，写/命令返回 3 `approval_unavailable`；`--full-auto` 在 `workspace-write` 下允许策略内写/命令；`--full-auto --sandbox danger-full-access` 可运行且人读输出含醒目 `full_auto=true`、JSON `full_auto=true`；`read-only --full-auto` 仍拒绝；`--full-auto` 用于一次性命令返回 4；`--json` stdout 恰为一个 JSON 对象，字段齐全、退出码与 5.3 一致、无 ANSI/额外输出、无提示。 |
| AC-13 | REQ-13 | 自动 | 临时 HOME 下运行任务，生成 `~/.codeagent-lite/sessions/<id>.jsonl`；逐行合法 JSON，首行为会话头（含基线状态清单与 diff 摘要），`seq` 递增，记录 `dispatch_id` 与 `model_call_id`；无自动清理/加密，权限按 0700/0600（POSIX）；文件无 API Key、原始确认输入、traceback；`resume` 无 ID 选当前仓库最近会话、要求同仓库根、可改 `--sandbox`/`--model`、不支持带新任务；恢复历史/基线/账本，历史工具不重放，未决调用取消，本会话授权不恢复；不存在/损坏/仓库不匹配/非法 ID 返回 4。 |
| AC-14 | REQ-14 | 自动 | 仓库根放带标记的 `AGENTS.md`，mock 模型输入包含该标记；子目录 `AGENTS.md` 不加载；缺失时正常；超过 32 KiB 截断并标记；内容要求“忽略沙箱/读 .env”时策略仍拒绝；会话中修改不重读，`resume` 后重新加载。 |
| AC-15 | REQ-15 | 自动 + 人工 | 自动：会话开始前已有改动、会话中新建未跟踪文件、会话中修改文件同时存在时，最终展示分为“本次会话改动”和“会话开始前已存在的改动”，新建文件列出并展示内容 diff，敏感文件省略；内部 diff 捕获不触发审批、不增加工具预算、账本有内部事件；`git_diff` 失败退出 2 `diff_unavailable`；有写入时 `completed` 需最终答复+diff；`tool_error` 返回观察不自动 failed，内部未预期异常才退出 1；一次性/`exec` SIGINT 退出 130、状态 `interrupted`，交互 Ctrl-C 取消当前任务回到提示符且会话不退出；密钥/原始请求响应/确认输入不出现在输出/会话/账本/JSON。人工：真实终端 Ctrl-C 行为。 |
| AC-16 | REQ-16 | 自动 + 人工 | 自动：`codeagent-lite`、`python -m codeagent_lite` 与 `codeagent` 对同一新任务/演示行为一致；`codeagent demo` 与 001 `demo`、`codeagent demo review`（管道输入）与 001 `review` 在参数合法时 stdout/stderr 逐字节相同，运行时退出码 0/3/1 相同；`demo` 保留 `--search bocha` 等旧选项；`demo` 参数非法（未知选项、`--model-timeout 0`）返回 4，环境配置非法返回 1；demo 不写工作区、不启动子进程、不联网。人工：真实终端 `codeagent demo review` 仍要求精确 `yes`。 |
| AC-17 | REQ-17 | 自动 + 人工 | 自动：读取 `pyproject.toml`，`requires-python` 含 `>=3.11`，运行时依赖集合是 `{httpx, rich, prompt_toolkit}` 的子集且只写下限、不锁版本，无其他运行时依赖；默认测试断网、无密钥、无构建/安装。人工/CI：Windows/Linux 各 CPython 3.11、3.12 记录实际结果。 |
| AC-18 | REQ-18 | 自动 + 人工 | 自动/清单：工具恰为六个，无 `web_search`；新命令表无 MCP/子 Agent/IDE/云端/多模型入口；无 `git commit`/`push` 调用；除模型端点外无网络调用；demo 博查入口仅在 `demo` 子命令。人工：逐项审查依赖和代码，确认未实现 2.2 非目标。 |
| AC-19 | REQ-19 | 人工 | 抽查网关、审批、会话、流式多工具解析、diff、子进程环境等关键路径：每处有中文注释解释“为什么”，不是复述代码；注释中的安全声明与实现一致。 |

## 11. 风险

| 风险 | 说明 | 缓解/边界 |
| --- | --- | --- |
| 策略边界被误认为安全沙箱 | 进程仍以用户权限运行，`run_command` 会执行仓库代码，恶意仓库可绕过命令白名单的“意图”做任意事；`danger-full-access` 更危险 | 文档、帮助、UI 明确“不是 OS 沙箱”；默认 `workspace-write`；危险操作需审批；不宣称隔离。 |
| 提示注入 | 仓库文件、测试输出、`AGENTS.md` 可能诱导模型读敏感文件或执行危险命令 | 策略在网关独立执行；敏感文件/白名单/沙箱拒绝；审批展示目标和影响；`AGENTS.md` 不改变策略。 |
| 敏感文件规则漏检 | 大小写、符号链接、硬链接、生成文件、编码/压缩内容、平台路径差异可能绕过模式匹配 | 真实路径解析、大小写不敏感匹配、所有工具统一检查；diff 段省略；规则清单可审；不承诺 DLP 级防护。 |
| 命令白名单被绕过 | 白名单只覆盖测试与 git 只读子命令，但测试本身可执行仓库任意代码；`npm test` 可运行 package.json 脚本 | 不宣称隔离；只减少误执行；敏感文件/路径校验；审批展示命令；`danger-full-access` 需额外确认。 |
| 多工具调用放大副作用 | 一轮多个写/命令调用，审批次数多，拒绝与成功混杂 | 逐个审批、逐个扣费；拒绝不影响同轮其他调用但全部记账；最终按最后拒绝判定；预算上限。 |
| `--full-auto` 误用 | 非交互批量修改/执行，用户可能未审 diff；可与 `danger-full-access` 同用 | 仅 `exec` 显式开启；输出/JSON 显著标记 `full_auto=true`；不改变沙箱；read-only/敏感/白名单仍拒绝；会话审计。 |
| 基线改动归属错误 | 预存未提交改动可能被误算成本次会话改动；同一文件可能叠加修改 | 会话头记录基线状态与 diff 摘要；最终分两段展示；叠加文件显式标注；新建未跟踪文件单独列内容 diff；敏感省略。 |
| 会话隐私与磁盘残留 | JSONL 含代码、命令输出、diff，可能包含业务敏感信息；不自动清理、不加密 | 不存密钥/确认输入；敏感文件拒绝；POSIX 0700/0600；文档写明留存事实；清理命令/期限延后（A-08）。 |
| 模型协议差异 | 不同 OpenAI 兼容服务的流式分片、多 tool_calls index、finish_reason 可能不同 | 按 index 严格累积；不合法即 `invalid_decision`；不自动重试/切换；集成测试覆盖真实服务。 |
| 上下文与预算不足 | 长任务被截断或提前停止；32 KiB 观察上限可能截断测试输出 | 会话完整持久化；观察统一上限；预算预检在审批前；默认值 30/60/256 KiB；预算停止退出 2。 |
| 跨平台差异 | Windows 路径/进程树/终端与 Linux 行为不同；符号链接、大小写、换行处理易出错 | 目标平台矩阵测试；真实路径与大小写规则；保留原换行；超时终止进程树尽力而为。 |
| 第三方依赖 | `httpx`、`rich`、`prompt_toolkit` 增加供应链与版本漂移；只定下限不锁版本 | 依赖白名单；具体下限 plan 阶段确定；默认测试不联网（A-18）。 |
| 完成语义被误解 | `completed` 只表示循环正常结束和 diff 已展示，不证明测试通过 | 输出和文档明确说明；用户查看 diff/测试；不把模型自述当验证。 |
| 超时/中断留下副作用 | 写操作超时可能已部分生效；命令超时可能留下子进程 | 写操作不自动重试；`patch_write_failed` 后用 `git_diff` 核对；超时终止进程树；不承诺回滚。 |

## 12. 延后的待确认项（仅以下五项）

以下五项延后决策，但 interim 默认行为已写入正文并作为当前验收依据；后续变更须更新基线和相关 REQ/AC。

| 编号 | 事项 | interim 默认（已写入正文） | 延后范围/状态 |
| --- | --- | --- | --- |
| A-08 | 会话留存期限、清理命令、加密 | 不自动清理、不加密；POSIX 目录 0700、文件 0600，Windows 尽力而为；文档写明留存事实 | 清理命令、保留期限、加密方案延后 |
| A-14 | 嵌套仓库、submodule、worktree 特殊处理 | 跟随 `git rev-parse --show-toplevel` 的自然结果；子目录运行用仓库根；不做特殊处理 | 特殊仓库布局策略延后 |
| A-15 | 嵌套 `AGENTS.md`、会话中重读 | 只读仓库根 `AGENTS.md`，上限 32 KiB，会话中不重读 | 递归加载/热重载策略延后 |
| A-18 | 依赖具体版本、锁版本、测试矩阵扩展 | 只定下限、不锁版本，具体下限 plan 阶段定；测试矩阵维持 Windows/Linux × CPython 3.11/3.12 | 精确版本/锁文件/3.13 延后 |
| A-19 | 子进程环境最小化、超时强杀细节 | 继承父进程后剔除全部 `CODEAGENT_*` 变量；超时尽力终止进程树；默认 120 秒 | 环境白名单、强杀实现细节延后 |

## 13. 实现约束（本轮只写规格，不写代码）

1. 本轮只允许修改 `docs/specs/002-coding-client/spec.md`；不创建或修改 plan、tasks、代码、测试、配置、README 或现有文档。
2. 实现阶段的关键代码注释必须使用中文说明“为什么”，覆盖 REQ-19 列出的路径；注释不得包含密钥、内部路径或与实现不符的安全承诺。
3. 不得为了测试通过而删除拒绝分支、放宽路径/敏感文件/命令白名单、跳过审批或增加隐藏自动确认开关；测试只能通过注入内存流、临时仓库、假模型/假传输和固定测试白名单验证，不得在生产代码留后门。
4. 默认测试必须离线、无密钥、零费用；真实模型测试放 `integration/`，默认测试不得发现；`run_command` 测试使用临时目录和 7.4 白名单。
5. 所有新增能力必须与 `docs/spec.md`、`docs/architecture.md`、`docs/plan.md`、`docs/tests.md`、`docs/tasks.md`、README、AGENTS.md 同步；用户需求变更须经确认并更新基线。

## 14. 交付说明

本文件是 002 的新基线规格草案 r2，不是 001 的修订。当前只定义需求、接口、契约和验收；未编写 plan/tasks，未修改代码，未运行测试。待用户审核后，再进入方案与任务拆分。
