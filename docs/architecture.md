# CodeAgent Lite v0.1 架构与设计

基线：lite-0.1-r5

**核心流程与可选适配器已实现。** 本文件描述 Lite 的组件和接口。需求来源和设计决策的编号见[规格](spec.md#需求基线)。

## Lite 组件图

AC 编号见[规格](spec.md#验收标准)。

箭头表示调用或数据传递。每次 CLI 运行生成一组对象，状态不跨运行共享。

```text
CLI ──任务、硬约束、配置──▶ AgentRuntime ──投影请求──▶ ContextBuilder
 │                              │  ▲                     │
 │                              │  └────只读输入─────────┘
 │                              ├────输入 ⇄ 决策────▶ ModelProvider（模拟 / 真实）
 │                              ├────结论与事实─────▶ 样例核验
 │                              │
 │                  工具请求 / 确认答复 ⇅ 观察 / 待确认
 │                              │
 └──人工输入 ⇄ 确认端口 ◀── AgentRuntime
                                │
                        ToolPolicyGateway ──追加事件──▶ Tool Ledger
                                │
                         注册表与参数校验
                                │ 仅获准后
                          虚拟片段、内存标记或 SearchProvider（样例 / 博查）
```

### 接口与数据所有权

| 接口 | 输入、输出和边界 |
| --- | --- |
| `AgentRuntime.run(task, limits) → RunResult` | 持有轮次、交互组和已核验的工具事实。结果含状态、原因、已用轮数、安全账本视图，只有完成时附结论。无额外模型重试 |
| `ContextBuilder.build(task, constraints, groups, catalog, limits) → Projection` | 返回不可变模型输入及独立统计（字节数、删除组数）。约束为有序的 `(id, kind, value, text)`，支持目标范围和只读。非法、缺失必要范围或冲突的配置在启动时失败 |
| `ModelProvider.decide(input) → Call(name, args) 或 Finish(includes_three)` | 输入含任务目标、剩余轮次、可用工具描述、硬约束和可见交互。模型只能返回单个变体。形状错误为协议失败，能识别为单个 Call 的非法名称和参数交网关拒绝并记账 |
| `SearchProvider.search(query) → Observation` | 仅供网关的 web_search 处理器调用。样例和博查均返回标题、链接、摘要列表，不打开结果链接。API 异常交网关记失败 |
| `ToolPolicyGateway.dispatch(call, turn) → Observation 或 Pending` | 网关在组装时绑定本次任务、约束、轮次上限、注册表和账本。调用 ID 由网关顺序生成。模型不能提供身份、策略或批准状态 |
| `Confirm.ask(pending) → Reply` 与 `ToolPolicyGateway.resolve(reply) → Observation` | 仅运行时能连接人工输入端口。确认引用由本次未决对象绑定，答复不能替换工具或参数。等待期间禁止第二次派发。确认组件由入口用输入流、输出流和终端状态构造，测试传入内存流和指定的状态 |
| `__main__.main() → int` | 源码和安装命令共用的进程入口。配置标准流的 UTF-8 编码与换行，读取参数和终端状态，调用 `run()` 并返回退出码 |
| `__main__.run(argv, stdin, stdout, stderr, interactive) → int` | 唯一装配函数。组装任务、运行时、网关和确认组件，返回退出码。确认判定只依据传入的输入流和终端状态 |
| `Ledger.append(event)`、`Ledger.view() → 只读事件序列` | 网关独占追加权。每条含序号、轮次、调用 ID、允许展示的工具名或 unknown、决定、阶段、executed、原因或结果码。只保留固定枚举和计数，观察正文单独存于运行时 |

### 可选外部接入 · AC-10、AC-11

CLI 分别选择模型和搜索模式，默认模拟与离线样例。真实模型只支持 OpenAI 兼容的 Chat Completions 接口，配置模型名、Base URL 和专用 API Key。远程 Base URL 必须是 HTTPS；主机为 `localhost`、`127.0.0.1` 或 `::1` 的显式地址可以是 HTTP，用于本地模型。博查使用固定服务地址和独立 API Key，另设每次运行的真实搜索调用上限（默认 0，启用时须显式指定正整数）。密钥从环境读取，仅交对应适配器。启动时检查所选配置，缺失或非法报 `invalid_config`，不发请求。

真实模型每轮仅发送一次投影及必要协议字段，字节预算只计投影。适配器把投影映射为 Chat Completions 请求的 messages 与 tools 字段。响应须能解析为单个动作，只有以下两种形式：

- **工具请求**：`tool_calls` 中恰好一个条目，`function.name` 为工具名，`function.arguments` 为 JSON 对象文本。允许附带普通说明文字，说明不进入下一轮投影。附带结构化结论时拒绝整个响应。
- **结束结论**：`tool_calls` 为空，assistant 消息的 `content` 去掉首尾空白后是一个 JSON 对象，含两个字段：`action` 为字符串 `"finish"`，`includes_three` 为 JSON 布尔值。示例：`{"action":"finish","includes_three":false}`。

投影的系统说明中写明结束结论的格式。以下情况均为 `invalid_decision`：无工具调用时 `content` 不是 JSON 对象或缺少上述字段；`action` 不是 `"finish"`；`includes_three` 不是布尔值（例如 `0`、`1` 或 `"true"`）；`tool_calls` 多于一个条目；同时给出工具请求和结束结论。v0.1 不做多协议适配。双端启用时搜索观察可能随投影发给模型。超时时长可配置，模型默认 120 秒、博查默认 10 秒。禁止自动重定向、重试和失败回退，超时和错误均明确按失败返回。模型请求失败报 `model_error`，决策格式错误报 `invalid_decision`，博查请求或响应错误报 `tool_error`。日志、账本和错误输出不含密钥、请求或响应正文。

[博查 Web Search](https://docs.bocha.cn/api/web-search) 请求带 `query` 和 `summary: true`。从 `data.webPages.value` 读取 `name`、`url` 和 `summary`。摘要缺失、为 `null` 或为空白时，使用非空白的 `snippet`。选中的字段必须是可编码为 UTF-8 的非空白字符串。

按 KISS、YAGNI，配置和人工输入在入口检查，模型输出只解析一次，工具参数与权限由网关检查，外部响应由适配器解析。内部直接传递已解析值，保留执行前预算检查与批准复核，不增加通用校验层。

### 投影算法与执行权限

1. 用稳定 JSON 表示模型输入，键排序、紧凑分隔、保留 Unicode、无换行，按 UTF-8 字节计数。工具目录、结构符号与轮次信息也计费。裁剪统计不发给模型。
2. 先检查任务、系统说明、目录和轮次等基本内容，再加入全部硬约束。前者超限报 `context_budget_exceeded`，后者超限报 `constraint_budget_exceeded`。从不截断单条约束。末轮目录为空。
3. 如果已有工具交互，必须放下最新的完整请求和对应观察，否则报 `context_budget_exceeded`。旧组从近到远试放，遇到首个不适配的组即舍弃它及更早组。恢复时间顺序后复算总量。历史压缩只改变模型视图，不改变约束、事实或账本。
4. 网关独立读取原始结构化约束。即使模型忽略投影或工具正文要求修改权限，白名单和只读限制仍生效。任意文本的语义识别不在保证范围内。

### 网关和确认状态流

读取与标记两个注册项都只接受含唯一字段 `path` 的对象，值为 1 至 64 个 UTF-8 字节的字符串。精确匹配内置键 `demo/limit.py` 及本次范围，无路径拼接、解码、文件系统解析或动态执行。重复注册在启动时失败，未配置策略默认拒绝。

| 工具 | 基础决定 | 唯一可见效果 |
| --- | --- | --- |
| `read_snippet` | allow | 返回固定虚拟片段，不打开文件 |
| `mark_reviewed` | ask | 仅在同一目标读取成功、允许标记且批准后，把本次内存标志置真。已标记则拒绝重复写入 |
| `web_search` | 任务明确允许搜索才 allow，否则 deny | 只接受唯一字段 `query`，须为非空白字符串。默认查内置样例，博查另受调用上限约束 |

只有可信任务显式授予搜索权限时才在目录展示搜索，网关仍独立检查。博查在其他检查通过后、进入处理器前检查余额，耗尽则拒绝并记 `search_budget_exceeded`。进入博查处理器即扣一次，每次只尝试一次请求，超时或失败不退回。账本为搜索事件增加来源和本次扣次，按调用 ID 汇总 executing 事件，在安全视图展示已用次数与上限。离线、拒绝均扣零次。账单只反映本地调用尝试，不推算服务商费用。

```text
收到 Call → 分配 ID → 末轮、注册、参数、范围、约束、前置条件检查
  ├─ 任一不通过 → deny → denied（executed=false）
  ├─ allow ────────────────────────────────────────┐
  └─ ask → waiting（executed=false）               │
             ├─ 拒绝、缺席或绑定不符 → canceled    │
             └─ 明确同意 → 复核 → 消费批准 ────────┤
                          └─ 不通过 → denied       │
                                                   ▼
                                executing（executed=true）→ succeeded / failed
```

决定事件先于处理器调用写入，进入处理器的次数按 `executing` 事件计。终态事件保留原决定和最终结果。确认时展示工具、已校验目标与影响，终端状态为交互且输入为精确的 `yes` 才算同意。无终端、空输入、EOF、取消或其他答复均关闭本次等待。批准绑定运行实例、调用 ID、工具和冻结参数。等待结束或运行退出即过期，旧答复不能重开终态或触发第二次执行。无持久令牌和跨进程恢复。

### 命令行与装配

`run(argv, stdin, stdout, stderr, interactive) → int` 是唯一装配函数。源码命令和安装命令都先进入 `main()`。它配置标准流，将 `sys.argv[1:]`、标准流和 `sys.stdin.isatty()` 的结果传给 `run()`，再返回退出码。测试在进程内传入内存流和指定的终端状态，调用的是同一个函数。确认判定只依据这两个传入值。

命令行接口仅限下表。其中没有跳过、预置或自动确认的选项，也没有用于此目的的环境变量。

| 命令或选项 | 作用 |
| --- | --- |
| `demo` | 只读的虚构审查任务，无需输入 |
| `review` | 含人工确认的虚构任务 |
| `--model live` | 启用真实模型，读取 `CODEAGENT_LITE_MODEL_NAME`、`CODEAGENT_LITE_MODEL_BASE_URL`、`CODEAGENT_LITE_MODEL_API_KEY` |
| `--model-timeout 秒` | 真实模型的请求超时，默认 120 |
| `--search bocha` | 启用博查，读取 `CODEAGENT_LITE_BOCHA_API_KEY` |
| `--search-limit N` | 每次运行的真实搜索调用上限，N 为正整数 |
| `--search-timeout 秒` | 博查的请求超时，默认 10 |

不带选项时使用模拟模型和离线样例。

默认的 `demo` 和 `review` 任务都不授权搜索。在这两条命令上启用博查不会产生真实搜索请求，模型提出的搜索请求一律被网关拒绝。真实博查调用只经可选集成入口 `integration/live_bocha.py` 发生。

### 运行状态与退出码

`准备 → 构建 → 模型决策 → 工具或结束`。工具成功才追加完整交互并进入下一轮。等待确认时暂停调用模型。末轮模型仍请求工具时由网关优先记录 `deny/max_turns`，不进入确认。没有额外的总结轮。

| 终态 | 原因示例 | CLI 退出码 |
| --- | --- | --- |
| completed | 仅当 Finish 的布尔值与内置样例预期相符、存在该目标的成功读取，且 review 另有同一目标的成功标记 | 0 |
| stopped | `max_turns`、`constraint_budget_exceeded`、`context_budget_exceeded`、`unverified` | 2 |
| blocked | `unknown_tool`、`invalid_arguments`、`out_of_scope`、`search_budget_exceeded`、`policy_denied`、`confirmation_declined`、`confirmation_unavailable`、`invalid_confirmation` | 3 |
| failed | `invalid_config`、`model_error`、`invalid_decision`、`tool_error` | 1 |

核验只查运行时获得的成功观察及独立样例预期，模型无法读取预期表。错误或停止时输出已发生的安全事实和原因，不显示模型提出的成功结论。进程被强杀时内存记录会丢失，本设计不提供崩溃恢复或持久审计。
