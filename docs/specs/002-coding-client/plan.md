# CodeAgent 002 · 本地编码客户端实施计划

基线：`coding-client-02-r3`（来源：`docs/specs/002-coding-client/spec.md`）
范围：仅本计划。不包含实现代码；r3 增补审计、语义幂等、归档与 Verifier 的方案，不改变 S1 已实现行为。
原则：spec 是唯一真相来源；本计划只做方案取舍，任何与 spec 不一致之处以 spec 为准并在第 0 节显式列出，不在计划中改需求、加功能或放宽安全边界。

---

## 0. 与 spec 的关系、冲突与解释口径

### 0.1 未发现需求级冲突

逐条核对 REQ-01 至 REQ-23、AC-01 至 AC-23 与第 5–9 节接口后，未发现两条 REQ 相互否定或 AC 与 REQ 语义相反的情况。r3 的 32 KiB 摘要+归档口径见第 0.3 节，不改变 7.1 的含信封 ≤32 KiB 硬约束。以下三处是**文本张力**，计划按“更严格者优先、不新增行为”的口径落地，并列入待确认：

1. **32 KiB 上限的两种表述**：7.1 规定“单个工具观察（含信封）序列化后上限 32 KiB”；REQ-05/07/08 又分别写“内容 32 KiB”“stdout/stderr 合计保留末尾最多 32 KiB”“观察中的 diff 上限 32 KiB”。两者同时成立时，载荷必须先预留信封字节，再按 7.1 继续截断，保证**序列化后的整个观察** ≤ 32 KiB。计划按 7.1 为硬约束。
2. **最终 diff 捕获失败的错误来源**：REQ-15 写“捕获失败时以 `stopped`（2，`diff_unavailable`）结束”，AC-15 写“`git_diff` 失败退出 2 `diff_unavailable`”。计划把两者统一为：内部最终 diff 捕获失败与工具 `git_diff` 自身失败都映射到稳定码 `diff_unavailable`/`timeout` 语义，但**内部捕获**失败直接终止任务为 `stopped/diff_unavailable`；工具 `git_diff` 失败仍按 7.2 返回观察（不直接终止）。不改变 AC 的可观察结果。
3. **`demo` 的非法参数退出码**：001 现有 `Parser.error` 抛 `ValueError("invalid_config")` 后返回 1；002 REQ-16 明确把“参数非法返回 4”作为冻结表的唯一窄例外。计划通过 `demo` 适配层在进入 001 `run` 之前完成参数校验并返回 4，**不改 001 `run` 内部逻辑**，从而同时满足 001 正常输出冻结与 002 退出码规则。

### 0.2 不拍板的事项

spec 第 12 节延后的 A-08、A-14、A-15、A-18、A-19 按正文 interim 默认执行；A-18 委托 plan 确定依赖下限，本计划第 4 节给出下限与理由，但仍列入第 9 节待审核确认。其余实现层取舍（会话 ID 形态、Windows `.cmd` 启动细节、`tool_error` 是否算“成功工具调用”等）列入第 9 节，不当作既定事实。

### 0.3 r3 增补口径

1. 对齐 vibe-code 内核机制但不移植服务端形态：不引入关系库、Redis、Worker、Outbox、分布式调度或远端审计汇聚；工具仍恰好六个，审计查询是 CLI 命令。
2. 审计文件与会话 JSONL 分开，`coding/audit.py` 是唯一写审计文件的模块；gateway/runtime 只发审计事件，不直接写文件；`audit` 不依赖 runtime。审计写入失败或审计文件被删除/尾校验失败时写文件与执行命令 fail-closed（`audit_unavailable`），只读工具可继续但输出警告。
3. 32 KiB 观察上限不变；r3 REQ-22 将超限处理细化为“结构化摘要进上下文 + 脱敏原文归档到 `~/.codeagent-lite/sessions/<session-id>.results/<dispatch_id>.txt`”，摘要含信封序列化仍 ≤32 KiB。
4. 语义幂等键与 `dispatch_id` 并存：`dispatch_id` 管派发去重，语义键管 `apply_patch` 副作用回执核对；`run_command` 只记回执不拦截，只读工具不建回执。
5. Verifier 是运行时内的规则步骤，不调用模型；证据来自本次 run 的审计事件，`diff_captured` 与 `verifier_result` 均落审计。
6. 切片归属：审计事件与哈希链、语义幂等随 S2（T08/T11 扩展）；归档随 S2 上下文（T15 扩展）；Verifier 随 S3（T24 扩展）；会话/恢复配合 T30/T33 扩展；`audit` 查询命令新增为 S7 任务 T43。S1 任务 T01–T07 不改。

---

## 1. 模块划分

### 1.1 目录与模块职责

新增代码全部放在 `codeagent_lite/coding/` 子包，避免把 002 语义混入 001 冻结模块；`pyproject.toml` 的 `[tool.setuptools].packages` 增加 `codeagent_lite.coding`（及必要子包）。模块划分按“策略、执行、会话、展示”分层，保持 KISS，不引入通用校验层、插件系统或缓存层。

| 模块 | 职责 | 对外接口（语义级） | 依赖方向 |
| --- | --- | --- | --- |
| `coding/cli.py` | 命令面解析（交互/一次性/`exec`/`resume`/`demo`/`audit`、`-h/--help`）、参数合法性校验、退出码映射、装配各组件、`--json` 与人读输出选择 | `main(argv, stdin, stdout, stderr, isatty) -> int`；`parse(argv) -> Command`；`dispatch(cmd, io) -> int` | 只依赖 `config`、`runtime`、`session`、`output`、`terminal`、`demo` 适配、`audit` 查询；不直接接触工具处理器 |
| `coding/config.py` | 读取并校验 `CODEAGENT_LITE_MODEL_*`、沙箱/模型枚举、超时、默认预算常量（30/60/256 KiB）；区分“命令行非法（4）”与“配置非法（1）”；提供依赖注入入口（测试用） | `load_model_config(env, model, timeout)`；`CodingLimits`（默认值固定，仅内部构造可注入）；`UsageError`/`ConfigError` 分类 | 仅依赖标准库与 `contracts` 兼容层；不读仓库 |
| `coding/workspace.py` | 仓库根探测（`git rev-parse --show-toplevel`）、路径规范化与根边界、敏感文件判定、跨平台大小写/盘符/UNC/符号链接处理、二进制判定 | `RepoRoot.discover(cwd)`；`validate_path(raw, mode, root, purpose)`；`is_sensitive(rel_or_abs)`；`is_binary(sample)` | 依赖标准库；子进程仅用于 `git rev-parse` 与 git 只读调用（由 `diff`/`tools` 调用） |
| `coding/policy.py` | 三档沙箱矩阵（工具级 allow/deny/ask）、敏感文件清单、命令白名单匹配器（含 `git` 的 `rev:path` 拒绝与路径段检查） | `permission(tool, sandbox) -> allow/deny/ask`；`check_command(argv, root, mode) -> ok/code`；`check_path_args(...)` | 依赖 `workspace`；无 I/O 之外副作用 |
| `coding/gateway.py` | 六阶段管线：权限 → Schema → 幂等（`dispatch_id` 键 + 语义键）→ 预算预检 → 审批 → 执行扣费；分配 `dispatch_id`；维护幂等表与回执写入；拒绝不扣预算；处理器引用只存网关内部；按阶段发出审计事件（经注入的 audit 端口，不直接写文件）；审计不可用时写/命令 fail-closed | `CodingGateway.dispatch(request) -> Observation | Pending`；`resolve(reply)`；`catalog()`；`view()`；`restore(events)` | 依赖 `policy`、`ledger`、工具注册表、`audit` 事件接口（只发事件，不写文件；不暴露处理器引用给 runtime/model） |
| `coding/ledger.py` | 002 账本与预算计数：`dispatch_id` 单调分配、工具调用计数、回合计数、安全事件视图；语义幂等键 `session_id:tool:sha256(canonical_args)` 与副作用回执表（`apply_patch` 成功回执、`run_command` 只记不拦截、只读工具不建回执）；从会话事件恢复计数器与回执 | `Ledger(max_tool_calls)`；`allocate_dispatch()`；`semantic_key(...)`；`receipt(...)`；`record(...)`；`view()`（安全字段）；`restore(events)` | 只依赖标准库；被 gateway/runtime/session 使用；不导入 audit 的写文件实现 |
| `coding/audit.py` | 审计事件构造、规范化序列化、哈希链、append-only 写入（会话开始建文件、每次追加前校验文件存在与尾部哈希/长度）、链校验、查询（事件流/`--verify`/归档分页读取） | `AuditWriter.append(event) -> record`；`verify_chain(records) -> VerifyResult`；`query_events(session_id)`；`read_result_page(session_id, dispatch_id, page)` | 只依赖标准库；不导入 gateway/runtime/session；被 gateway/runtime 通过端口调用，被 `cli` 的 `audit` 子命令调用 |
| `coding/context.py` | 模型上下文装配：系统约束、任务、仓库根、沙箱、工具目录、`AGENTS.md`、会话历史、工具观察、预算剩余；字节预算与旧交互丢弃；超 32 KiB 工具观察生成结构化摘要并脱敏归档到 `~/.codeagent-lite/sessions/<session-id>.results/<dispatch_id>.txt` | `ContextAssembler.build(state) -> Projection | ContextStop`；`load_agents_md(root)`；`summarize_and_archive(observation, dispatch_id, session_id)` | 依赖标准库；只写 results 归档目录，不写审计文件；不读策略之外的路径；不调用模型 |
| `coding/providers.py` | 模型端口：`MockModel`（离线、脚本化、可计数）与 `LiveModel`（OpenAI 兼容流式 Chat Completions）；流式 SSE 解析与 `delta.tool_calls` 按 index 累积；超时/HTTP/截断分类；URL 校验沿用 001 思路 | `ModelProvider.next(messages, catalog, timeout) -> TurnDecision`（含多个 `ToolRequest` 或最终答复）；`parse_stream(events)` | 依赖 `httpx`（仅 live）、`check_timeout` 复用、`contracts` 新类型；不自动重试/重定向/回退 |
| `coding/runtime.py` | 一次任务循环：上下文装配 → 模型调用 → 多工具按序串行经网关 → 观察回填 → 结束判定；审批等待、拒绝、预算、取消、最终 diff 捕获；`blocked_after_denial` 判定；Run/Step 状态机与状态迁移审计；最终 diff 成功后执行 Verifier 证据核对步骤 | `TaskRunner.run(task, session) -> TaskResult`；`cancel()`；`verify_completion(...)` | 依赖 `context`、`gateway`、`providers`、`ledger`、`approval`、`diff`、`session`、`audit` 事件端口；不持有处理器引用，不直接写审计文件 |
| `coding/approval.py` | 审批请求构造（工具名/目标/影响范围/沙箱/是否持久化）、按键解析（y/a/n/回车/其他）、会话授权作用域（`apply_patch` 工作区内非敏感、`run_command` 精确 command+args）、沙箱切换/恢复失效 | `ApprovalPort.ask(pending) -> Choice`；`ApprovalPolicy.grant/check/clear`；内存流测试入口 | 依赖 `terminal`（仅在交互 TTY 时）；不接触工具处理器 |
| `coding/session.py` | 会话 JSONL 创建/追加/解析；首行会话头与基线；事件 schema 校验；`seq`/`dispatch_id` 恢复；权限 0700/0600；`resume` 查找、同仓库校验、损坏检测、未决调用标记取消；与会话审计文件分离并用 `session_id`+`dispatch_id` 关联；持久化副作用回执事件供恢复 | `SessionStore.create(...)`；`append(event)`；`load(session_id/repo_root)`；`latest(repo_root)`；`resolve_id(raw)` | 依赖标准库、`workspace`；不写密钥/原始确认输入/traceback/原始 HTTP 正文；不写审计文件 |
| `coding/diff.py` | `git_diff` 工具实现与最终 diff 捕获、基线与本次改动分离、敏感段省略、二进制摘要、32 KiB/256 KiB 截断；固定 git 参数、禁用外部 diff/textconv/pager | `git_diff(args, root, mode) -> Observation`；`capture_final(root, baseline, mode) -> FinalDiff`；`capture_baseline(root)` | 依赖 `workspace`、`policy`；子进程仅 `git` 只读命令 |
| `coding/tools/read.py` | `list_files`、`read_file`、`search_text` 的确定性实现与截断、二进制/敏感/`.git` 跳过、观察信封 | 处理器函数（仅由注册表持有，交给网关） | 依赖 `workspace`、`policy`、`tools/common.py` |
| `coding/tools/patch.py` | `apply_patch`：结构校验、虚拟副本顺序应用、全量校验后逐文件原子替换、无回滚/无重试、超时单次 | 处理器函数 | 依赖 `workspace`、`policy` |
| `coding/tools/command.py` | `run_command`：argv 直传、白名单复核、cwd/路径参数校验、环境剔除 `CODEAGENT_*`、无 stdin、末尾 32 KiB 截断、超时终止进程树 | 处理器函数 | 依赖 `policy`、`workspace`、平台子进程适配 |
| `coding/tools/__init__.py` | 恰好六个工具的注册表、工具 Schema、观察信封与统一截断、工具目录描述 | `registry(root, mode, ...) -> ToolRegistry`；`catalog()`；`envelope(...)` | 依赖上述工具模块；处理器引用只交给网关 |
| `coding/terminal.py` | 交互终端边界：`rich` 渲染、`prompt_toolkit` 输入/历史、TTY 判定；非 TTY 与 `--json` 完全不导入交互组件 | `TerminalRenderer`、`InteractiveInput`；惰性导入 | 仅在交互 TTY 分支导入 `rich`/`prompt_toolkit`；其他模块不得直接导入二者 |
| `coding/output.py` | 人读输出（最终答复与 diff 写 stdout，进度/审批/诊断写 stderr，`full_auto=true` 醒目行；审计降级警告与 Verifier 缺失证据说明）与 `exec --json` 单对象输出、字段构造（含 `verifier`、`warnings`）、安全账本视图；`audit` 查询的人读/JSON 输出 | `render_human(result)`；`render_json(result)`；`exit_code(result)`；`render_audit(...)` | 依赖 `terminal`（仅 TTY 渲染）、`diff` 数据结构、`audit` 查询结果；不读取模型密钥 |
| `coding/demo_cli.py` | 001 兼容适配：识别 `demo [demo|review]` 与旧选项、参数非法返回 4、调用 001 的 `run/Confirm/display`；不加载 002 运行时 | `run_demo(argv, stdin, stdout, stderr, isatty) -> int` | 依赖 `codeagent_lite.__main__` 现有符号；不导入 `coding` 其余模块（避免污染 demo） |
| `coding/errors.py` | 稳定错误码常量、异常到安全码映射、脱敏摘要（不含异常原文）；新增 `audit_unavailable`、`audit_not_found`、`audit_result_not_found`、`audit_corrupt`、`audit_chain_broken`、`unverified` 等稳定码 | 常量与映射函数 | 仅标准库 |

### 1.2 与现有代码的关系

| 现有文件/符号 | 关系 | 说明 |
| --- | --- | --- |
| `codeagent_lite/contracts.py`（`Limits`、`Task`、`Call`、`Finish`、`Observation`、`Group`、`Pending`、`Reply`、`RunResult`、`ModelProvider`、`SearchProvider`、`InvalidDecision`、`decision`） | **复用（冻结）** | 001 demo 原样使用，不修改字段/默认值；002 的 `CodingLimits`、多工具决策、流式分片、审批选择、任务结果等新类型放在 `coding/` 内新建，避免改变 001 的 `Limits`（4 轮/4096 字节）和单动作语义。 |
| `codeagent_lite/context.py`（`ContextBuilder.build`、`Projection`） | **复用（冻结）+ 新建** | `demo` 继续使用 `ContextBuilder`；002 上下文装配在 `coding/context.py` 新建，因为 001 固定 `system` 文案、单 group 结构、无 `AGENTS.md`/多工具观察/流式消息，直接改会破坏 001 golden。 |
| `codeagent_lite/gateway.py`（`ToolPolicyGateway.dispatch/resolve/view/catalog`、`_check`） | **复用（冻结）+ 新建** | 001 网关只做权限/参数/范围/审批，无幂等、无预算扣减、只认 `read_snippet/mark_reviewed/web_search`（spec 1.2 已明示不是既有能力）。002 在 `coding/gateway.py` 新建六阶段管线，不继承、不修改 001 类；`demo` 继续用旧网关与精确 `yes`。 |
| `codeagent_lite/ledger.py`（`Ledger`、`Event`、`_CODES`、`_FIRST`、`_NEXT`） | **复用（冻结）+ 新建** | 001 `Ledger` 拒绝新工具名/新错误码且只按 `call_id` 顺序校验，无法承载 `dispatch_id` 恢复、工具调用预算、多工具观察；002 在 `coding/ledger.py` 新建，旧账本只服务 demo。 |
| `codeagent_lite/runtime.py`（`AgentRuntime.run`） | **复用（冻结）+ 新建** | 001 运行时假设单工具、`Finish.includes_three`、无审批等待之外的状态；002 在 `coding/runtime.py` 新建多工具、流式、审批/取消/diff 流程。`demo` 仍走 `AgentRuntime`。 |
| `codeagent_lite/providers.py`（`LiveModel`、`Bocha`、`OfflineSearch`、`post`、`check_timeout`、`_parse`） | **复用（局部）+ 新建** | `demo` 继续使用 `LiveModel`/`Bocha`/`OfflineSearch`/`check_timeout`；002 流式客户端在 `coding/providers.py` 新建，复用 `check_timeout` 与 001 的 URL 校验思路（HTTPS/loopback HTTP、拒绝凭据/非法端口/非 ASCII/危险字符），不修改 001 非流式 `LiveModel`。 |
| `codeagent_lite/tools.py`（`Memory`、`Tool`、`definitions`） | **复用（冻结）+ 新建** | 001 虚拟片段工具与 `Memory` 仅服务 demo；002 六工具在 `coding/tools/` 新建，处理器引用只交给 `CodingGateway`。 |
| `codeagent_lite/demo.py`（`SimulatedModel`、`sample`、`verifier`、`SNIPPET`、`EXPECTED`） | **复用（冻结）** | 001 模拟模型与样例不修改；002 的离线模型在 `coding/providers.py` 新建 `MockModel`（支持脚本化多工具/最终答复），不复用 `SimulatedModel` 的固定两动作。 |
| `codeagent_lite/__main__.py`（`run`、`display`、`Confirm`、`Parser`、`parser`、`live_model`、`bocha`、`main`） | **扩展（最小改动）** | 保留全部旧符号与 001 行为。`main()` 改为：先做 UTF-8 流重配，再委托 `coding.cli.main_entry(argv, streams, isatty)`；若需保持 `demo` 零第三方导入，`main_entry` 在识别 `demo` 后直接调用 `demo_cli` → 001 `run`。旧入口 `codeagent-lite`、`python -m codeagent_lite` 指向同一 `main`。 |
| `pyproject.toml` | **扩展** | `dependencies` 从空改为 `httpx`/`rich`/`prompt_toolkit` 下限（第 4 节）；`[project.scripts]` 增加 `codeagent = "codeagent_lite.__main__:main"`，保留 `codeagent-lite`；`packages` 增加 `codeagent_lite.coding`；`requires-python >=3.11` 不变。 |
| `tests/`（001 测试） | **复用（冻结）** | 001 全部测试继续通过；新增 002 测试放 `tests/` 下新文件，不修改旧断言。 |
| `integration/`（`install_cli.py`、`test_install_cli.py`、`live_model.py`、`live_bocha.py`） | **扩展** | 新增真实流式模型与评测集脚本放 `integration/`，默认测试不发现；`install_cli.py` 在 S7 扩展验证 `codeagent` 入口与依赖声明。 |

### 1.3 `demo` 子命令的隔离保留

- **导入隔离**：`coding/cli.py` 的顶层只导入标准库、`coding.errors` 与轻量命令解析；识别为 `demo` 后调用 `coding/demo_cli.py`，该模块只导入 001 的 `__main__` 符号与标准库，**不导入** `httpx`、`rich`、`prompt_toolkit`、`coding.runtime/gateway/session/workspace`。因此 `codeagent demo` 不要求 Git 仓库、不读模型密钥（除非 `--model live`）、不创建 `~/.codeagent-lite`、不写会话、不启动子进程。
- **行为隔离**：001 的 `parser`、`run`、`display`、`Confirm` 不改；`demo_cli` 只做“参数前置校验 + 分发”。`demo` 的 `--model` 仍只接受 `live`（不接受 `mock`）、默认 mock；`--search bocha`/`--search-limit`/`--search-timeout` 旧语义保留；`review` 继续用 `Confirm` 精确 `yes` 与 `confirmation_unavailable/declined`。参数非法（未知选项、缺值、非法枚举、`--model-timeout` 非正数、`--search-limit` 非正整数等）在 `demo_cli` 返回 4，不进入 `run`；环境/配置非法仍由 `run` 返回 1 `invalid_config`。
- **输出隔离**：`demo` 正常路径的 stdout/stderr 完全由 001 `display` 产生；`demo_cli` 不插入任何提示、时间、颜色或额外行；`-h/--help` 走 002 帮助，不进入 `run`（REQ-16 明确新增）。
- **共享边界**：`demo` 与 002 唯一共享的是 `main` 入口与 `check_timeout`（只读纯函数），不共享会话、账本、网关或上下文。

### 1.4 依赖方向约束

`cli → runtime → {context, providers, gateway, approval, diff, session, output}`；`cli → audit`（仅 `audit` 查询命令）；`gateway → {policy, ledger, tools registry, audit 事件端口}`；`runtime → {context, gateway, providers, ledger, approval, diff, session, audit 事件端口}`；`tools → {policy, workspace}`；`diff → {workspace, policy}`；`session → workspace`；`terminal` 只被 `approval` 与 `output` 在交互 TTY 分支惰性导入。`audit` 只依赖标准库，不导入 `runtime`/`gateway`/`session`；gateway/runtime 只调用 audit 的事件构造/提交接口，不直接写审计文件；`context` 只写 results 归档目录，不写审计文件；`ledger` 不导入 audit 的写文件实现。禁止反向依赖：`workspace/policy/tools` 不导入 `runtime`/`cli`；`providers` 不导入 `gateway`/`runtime`；`ledger` 不导入 `gateway`；`demo_cli` 不导入 `coding` 运行时。所有子进程调用只出现在 `workspace`（git 根探测）、`diff`（git 只读）、`tools/command`（白名单命令及进程树终止），且仅新命令路径可达。

---

## 2. 数据流

### 2.1 主路径（一次任务）

1. **CLI 解析**：`main` 重配 UTF-8 输出流 → `cli.parse` 按 5.1 规则识别子命令（首位置参数恰为 `exec`/`resume`/`demo` 时按子命令；`--` 后为字面任务）→ 校验选项枚举/取值/互斥（`--full-auto` 仅 `exec`、`resume` 禁新任务、`--json` 仅 `exec`、超时/limit 正数等）。非法参数在**任何副作用之前**返回 4，不读仓库、不读密钥、不建会话。`-h/--help` 在顶层与每个子命令返回 0，不读仓库/密钥/不建会话。`demo` 分支直接进入 1.3 的隔离路径。
2. **配置校验**：非 demo 命令由 `config` 读取 `--sandbox`（默认 `workspace-write`）、`--model`（默认 `live`）、`--model-timeout`（默认 120）；`live` 模式下校验 `CODEAGENT_LITE_MODEL_API_KEY/NAME/BASE_URL` 与 URL（HTTPS 或 loopback HTTP），缺失/非法返回 1 `invalid_config`，错误只列缺失变量名；`mock` 不读环境变量。此时尚未创建会话或调用模型。
3. **仓库定位**：`workspace.discover(cwd)` 运行 `git rev-parse --show-toplevel` 得到仓库根；失败/非仓库返回 4 `not_git_repo`（`demo` 不走此步）。`resume` 在此之后定位会话并校验同仓库根（4 类稳定错误）。
4. **会话创建/恢复与基线采集**：新会话生成 `session_id`（安全字符集），在 `~/.codeagent-lite/sessions/` 以 0700/0600 创建 `<id>.jsonl`，首行写会话头（版本、ID、仓库根、创建时间、模型模式、沙箱、基线状态清单、基线 diff 摘要）；同时在 `~/.codeagent-lite/audit/` 以 0700/0600 创建独立 `<id>.jsonl` 审计文件并写 `run_started`（会话 JSONL 与审计 JSONL 分开，用 `session_id`+`dispatch_id` 关联）。基线由内部只读动作采集：`git status` 清单 + 基线 diff 摘要（敏感省略、截断标记），不审批、不扣工具预算，但记入账本/会话事件与 `diff_captured` 审计事件。`resume` 读取会话头沿用基线、不重新采集；不恢复会话授权；把未决 `tool_call` 标记取消，并依据审计中“有 executing 无 finished”的记录把对应 `dispatch_id` 标记为结果未知（写 `resumed` 事件，不自动重放）；恢复回执表与审计链。
5. **交互/一次性准备**：交互/`resume` 要求 TTY，否则 4 `tty_required`；一次性非 TTY 允许运行但审批不可用作为拒绝观察；`exec` 永不提示、不读确认输入。`AGENTS.md` 在会话开始（新会话或 resume）读取仓库根普通 UTF-8 文件，≤32 KiB 截断标记，缺失/非法忽略并记安全诊断，内容只进上下文。
6. **上下文装配**：`context.build` 将系统约束（含“策略边界不是 OS 沙箱”、工具结果仅作数据）、任务、仓库根、沙箱、工具目录（最后一回合为空）、`AGENTS.md`、历史消息/工具交互、预算剩余按 UTF-8 字节计量装配；硬约束不截断；最近一次完整工具交互必须容纳，旧交互从旧到新丢弃（记 `context_dropped` 审计事件）；单个工具观察超过 32 KiB 时由 `context.summarize_and_archive` 生成结构化摘要、脱敏原文归档到 `~/.codeagent-lite/sessions/<session-id>.results/<dispatch_id>.txt`，摘要含归档位置与 `dispatch_id`；装不下则**在调用模型和工具之前**停止为 `stopped/context_budget_exceeded`（2）。
7. **流式模型调用**：`providers.next` 发出带 `stream: true` 与 `tools` 的请求（`mock` 为进程内脚本）。SSE 分片按 `delta.tool_calls[].index` 累积 `id`、`function.name`、`function.arguments`；每个参数 JSON 完整解析且为对象后才形成 `ToolRequest`；无工具调用时取非空最终答复。每次模型调用消耗一回合；最后一回合只给空工具目录。超时/HTTP/流错误 → `failed/model_error`（1）；截断 JSON/缺 index/name/非法协议 → `failed/invalid_decision`（1）；不重试、不重定向、不回退 mock。
8. **多工具调用累积与串行处理**：一个回合的多个 `ToolRequest` 按模型给出顺序逐个交给网关；每个调用在**进入网关时**分配 `dispatch_id`（会话内唯一单调），`model_call_id` 仅作关联。单个调用走完整六阶段，每个实际经过的阶段发 `gateway_decision` 审计事件；幂等阶段先查 `(session_id, dispatch_id)` 再查语义键（`apply_patch` 命中返回已有回执观察，不审批/不执行/不扣费；`run_command` 只记回执不拦截）；写/命令逐个审批并发 `approval`、`budget_charge`、`tool_executing`（先落盘）→ 处理器 → `tool_finished`（后落盘）→ `side_effect_receipt`（适用时）；除审批 EOF、`exec` 非终端审批不可用、预算耗尽等终止情形外，全部观察按调用顺序收集后一起回填模型。被拒不影响同轮其他调用。
9. **网关管线**：见 3.1。通过则执行处理器并扣费（`executing` 即扣工具调用预算）；返回统一观察信封（成功 `status=ok`，失败 `status=error` + 稳定码；序列化 ≤32 KiB）。`tool_error` 作为观察返回模型，不自动终止；内部未预期异常才 `failed/internal_error`（1）。
10. **观察回填**：工具观察（含模型可见数据，不含异常原文/密钥）写入会话 `tool_result` 事件并加入历史；同轮所有观察一起作为下一回合模型输入的一部分；`AGENTS.md`/仓库内容只作为数据，不改变策略。
11. **结束、最终 diff 与 Verifier**：模型给出最终答复后（或停止/阻断路径），运行时执行内部只读最终 diff 捕获（不经审批、不扣工具预算、记账本事件，并发 `diff_captured` 审计事件）：与基线对比，分离“本次会话改动”（新建未跟踪文件列内容 diff、基线干净而现改动的文件、基线已有改动且继续修改的标注“叠加在基线改动上”）与“会话开始前已存在的改动”（基线状态清单与 diff 摘要）；敏感段省略、二进制摘要、256 KiB 截断标记。捕获失败 → `stopped/diff_unavailable`（2），不得报 `completed`。捕获成功后运行规则式 Verifier：最终答复无完成声称则 `verifier_result=no_claim`、`completed` 语义不变；有固定完成声称时核对审计证据（最后一次成功 `apply_patch` 之后最后一次测试类 `run_command` 退出码 0 且未超时、最终 diff 已捕获），证据不足或最后一次测试失败 → `stopped/unverified`（2）并输出缺失证据；证据齐全 → `verified` 并正常 `completed`；Verifier 不额外调用模型。人读输出最终答复+diff 到 stdout、进度/诊断/缺失证据说明到 stderr；`exec --json` 仅输出单个 JSON 对象+换行（含 `verifier`、`warnings`）；按 5.3 映射退出码（交互会话单任务状态记账本，会话继续；进程退出码仅反映会话正常退出）。

### 2.2 四条异常路径

**A. 审批等待**：网关在“审批”阶段发现需要审批（`apply_patch`/`run_command` 在非只读档且非 `--full-auto`/非会话授权）→ 记录 `approval`/`waiting` 事件与 `tool_call` 记录，**不扣预算、不执行处理器、不分配后续调用的派发**；运行时暂停同轮后续调用，向审批端口提交待审批对象（含工具名、目标、影响范围、沙箱、是否持久化）。交互 TTY 等待按键；一次性 TTY 同样按键；`exec` 无终端直接走不可用分支（见下）；EOF 按拒绝并终止任务（见 D 之外的 `approval_eof`）。等待期间不派发第二个请求。`y` 允许一次；`a` 按作用域记录会话授权（`apply_patch`：当前仓库工作区内非敏感文件；`run_command`：相同 command+args；不跨 resume/沙箱切换/新会话）；`n`/回车/其他键按拒绝；超时/取消按中断。批准后回到执行扣费；拒绝后生成拒绝观察，继续同轮其余调用。

**B. 拒绝观察**：任一阶段拒绝（权限/Schema/幂等之外/预算预检/审批拒绝或不可用）都记录安全账本事件、返回稳定码观察、不调用处理器、不扣预算；拒绝观察返回模型，模型可换方案或收尾。同轮其他调用继续（除终止情形）。运行时维护“最后一次拒绝/策略拒绝后是否有成功工具调用”：若模型在最后拒绝后无成功调用即给出最终答复，任务终态 `blocked/blocked_after_denial`（3，交互会话继续）；`exec` 非终端审批不可用本身直接 `blocked/approval_unavailable`（3）；一次性非 TTY 审批不可用只作为拒绝观察，若随后无成功调用收尾才落入 `blocked_after_denial`。`tool_error` 不在此列。

**C. 预算耗尽**：
- `max_turns`：每次模型调用计一回合；最后一回合工具目录为空；模型仍请求工具时以 `stopped/max_turns`（2）停止，不执行。
- `max_tool_calls`：预算预检在审批**之前**；不足时直接以 `max_tool_calls` 拒绝并终止任务（`stopped`，2），不询问审批、不执行、不扣费，同轮剩余调用不再处理。拒绝/取消/审批不可用/幂等重放不消耗；`executing` 即使超时或失败也消耗一次。等待审批不消耗回合与工具预算。
- 上下文预算：装配阶段装不下（含最近一次完整工具交互）→ 在模型/工具调用前 `stopped/context_budget_exceeded`（2）。
- 最终 diff 捕获失败 → `stopped/diff_unavailable`（2）。

**D. Ctrl-C 取消**：交互模式捕获 `KeyboardInterrupt`（任务执行中，含审批等待）→ 取消当前任务：不再派发后续工具、终止当前命令进程树（尽力）、把未决审批标记取消、写 `status/interrupted` 事件与账本，回到提示符，会话不退出、进程退出码仍按正常退出（EOF 0）；一次性/`exec` 收到 SIGINT/KeyboardInterrupt → 终态 `interrupted`、退出码 130，不执行后续工具、不自动重试；已发生的文件写入不回滚，由用户用 `git_diff` 核对。交互在提示符按 Ctrl-C 不退出会话。

### 2.3 审计写入点与顺序

```text
run_started（step=0）
  └─ step_started(step=N) → model_turn
       └─ 每个工具请求 dispatch_id：
            gateway_decision(permission) → gateway_decision(schema) → gateway_decision(idempotency)
              ├─ 拒绝/语义命中：结束该调用（拒绝不发 executing；命中发 side_effect_receipt replayed=true）
              └─ 通过 → gateway_decision(budget_precheck)
                    ├─ 不足：结束（不审批、不执行、不扣费）
                    └─ 通过 → [需审批] approval → waiting_approval →（决策）→ running
                          └─ gateway_decision(approval)
                                └─ 执行阶段：budget_charge → tool_executing【先落盘】
                                      ├─ 审计写失败/文件被删/尾校验失败：
                                      │    写/命令 → audit_unavailable（不调用处理器、不扣预算）
                                      │    只读工具 → 继续执行但输出警告
                                      └─ 处理器执行
                                            └─ tool_finished【执行后落盘：duration_ms/exit_code/files_changed/diff_hash】
                                                  └─ side_effect_receipt（apply_patch 成功/run_command）
       └─ 回合结束：context_dropped（若发生）
  └─ 最终 diff：diff_captured（trigger=final_capture）
       └─ Verifier：verifier_result
  └─ run_finished（终态/退出码/计数）
```

规则：`tool_executing` 未成功落盘前不得调用处理器；`tool_finished` 只能在处理器返回后写；崩溃留下的“有 executing 无 finished”由 `resume` 标记结果未知、不自动重放；所有 Run/Step 迁移另发 `state_transition`。

---

## 3. 关键机制设计

### 3.1 网关管线与 `dispatch_id`

- **阶段顺序固定**：权限 → Schema → 幂等 → 预算预检 → 审批 → 执行扣费。任何阶段拒绝立即返回，不进入后续阶段、不调用处理器、不扣工具预算。
- **权限阶段**：先做工具级判定（六工具 × 三档矩阵：只读四工具恒 `allow`；`apply_patch`/`run_command` 在 `read-only` 恒 `deny`，在 `workspace-write`/`danger-full-access` 为 `ask`，`exec --full-auto` 将 `ask` 提升为 `allow` 但不改沙箱、不越过敏感文件/白名单/`read-only`）。对**形态可读**的参数同时做路径、敏感文件、命令白名单校验（如 `path` 是字符串、`edits[].path` 可读、`command/args` 为字符串数组）；参数形态不足以做权限校验时不在权限阶段猜测，交由 Schema 返回 `invalid_arguments`。拒绝码使用稳定集合（`sandbox_denied`、`out_of_scope`、`sensitive_file_denied`、`command_not_allowed`、`cwd_out_of_scope` 等）。
- **Schema 阶段**：严格按 7.2/7.3 校验字段集合、类型、范围、额外字段、互斥字段（如 `apply_patch` 每项不得同时含 update/create 字段或额外字段）；失败 `invalid_arguments`。
- **`dispatch_id` 分配**：网关在**收到每个工具请求时**分配，会话内唯一、单调递增，不依赖模型 `call_id`；幂等键 `(session_id, dispatch_id)`。幂等表记录每个 `dispatch_id` 的终态观察；同一键重复派发直接返回已记录终态，不再审批、不执行、不扣预算（兼容服务每轮复用 `call_0` 因 `model_call_id` 不参与幂等而两次都是新调用）。`resume` 时从会话事件中 `dispatch_id` 的最大值续增（无事件从 0 起），**不得复用**；恢复时“已记录调用但无终态结果”的记录只标记为取消/未知，不自动重放。
- **预算预检**：在审批前检查 `tool_calls_used + 1 <= max_tool_calls`；不足直接 `max_tool_calls` 拒绝（终止语义见 2.2C），不询问审批、不扣费。批准后执行时在 `executing` 事件扣费，即使随后超时/失败也计数；拒绝/取消/审批不可用/幂等重放不扣。
- **审批**：`ask` 且无会话授权/`--full-auto` 时创建 `Pending`，网关只保留一个待审批对象；等待期间拒绝新派发（同轮串行，运行时也不会发起第二个）；`resolve` 只接受对应 `Pending` 的回复；批准后重新做权限/Schema 复核（防止状态变化）再执行；拒绝/不可用返回观察并记账。审批选择只记选择，不记原始输入。
- **执行扣费**：处理器引用只存在网关私有表；调用处理器前记 `executing`，成功后记 `succeeded`，处理器抛 `tool_error` 记 `failed` 观察（不终止任务），未预期内部异常由运行时映射 `failed/internal_error`。写操作超时/不确定不重试、不回滚。

### 3.2 流式解析

- **请求**：OpenAI 兼容 `/chat/completions`，`stream: true`，`tools` 为六工具目录（最后一回合为空/不发工具）；`messages` 由上下文装配结果构造。`httpx` 客户端禁用自动重定向与重试，超时按 `--model-timeout`（默认 120，正数校验）。
- **SSE 处理**：按行解析 `data:` 事件，`[DONE]` 结束；每个 chunk 取 `choices[0].delta`。工具调用分片按 `delta.tool_calls[].index` 建槽累积：`id` 取首个非空值，`function.name` 取首个非空值（后续同名允许，改名/缺失视为协议错误），`function.arguments` 按到达顺序拼接。无 `index`、重复/非法 index 结构、缺失 `name`、非对象 JSON、`finish_reason` 与内容矛盾、流提前结束（未见 `[DONE]` 且未正常结束）分类为 `invalid_decision`（1）。
- **完整性判定**：一个回合结束时，每个槽的 `arguments` 拼接串必须能完整解析为 JSON 对象（且无重复键），才算完整工具参数；任一槽 JSON 截断/非法 → 整回合 `invalid_decision`，不把部分参数交给网关；解析成功的多个槽按 index 升序（同 index 视为同一调用）形成 `ToolRequest` 列表。无工具调用时 `content` 必须是非空最终答复；两者皆空或两者冲突按 `invalid_decision`。
- **失败分类**：超时、连接错误、非 200、流读取中断、TLS/URL 错误 → `model_error`（1）；HTTP 200 但协议/JSON/字段结构非法 → `invalid_decision`（1）。均不自动重试、不切换模型、不回退 mock；错误输出不含响应正文、密钥或异常原文。`MockModel` 走同一 `TurnDecision` 接口，支持脚本化多工具分片与最终答复，用于默认测试。

### 3.3 上下文装配

- **内容分区**：系统约束（含策略边界声明、工具结果仅作数据、`AGENTS.md` 不可覆盖策略）、任务（原文）、仓库根、沙箱档位、工具目录（最后一回合为空）、`AGENTS.md`（可选，明确分隔，≤32 KiB 截断并标记）、历史（用户任务/助手消息/工具调用与观察）、预算剩余（剩余回合/工具调用）。
- **计量**：按 UTF-8 字节计，以稳定序列化（键排序、无多余空白、`ensure_ascii=False`）测量整体大小，目标 ≤ `max_context_bytes`（默认 256 KiB，内部可注入小值）。
- **硬约束**：任务、沙箱、系统约束、当前回合必需信息不截断；若这些已超预算 → `context_budget_exceeded`（2），在模型/工具前停止。
- **丢弃算法**：按交互组（一次模型调用及其全部工具调用/观察）为单位，从最旧开始尝试丢弃，保留顺序；**最近一次完整工具交互必须能放下**（单组含所有同轮观察，不拆半组）；装不下即停止 `context_budget_exceeded`（2）。丢弃不删除会话文件内容（仅影响本次模型输入），并在事件/投影中记录丢弃计数。单工具观察在工具层已保证 ≤32 KiB（含信封），上下文层不再二次截断单个观察。
- **`AGENTS.md`**：只读仓库根普通 UTF-8 文件，不递归、不跟随符号链接出根；会话开始读取一次，会话中不重读，下次会话/resume 重新读取；非法 UTF-8/不可读忽略并记安全诊断（不导致启动失败）；内容仅进入上下文，不参与任何策略判定。

### 3.4 会话 JSONL 事件 schema

文件 `~/.codeagent-lite/sessions/<session-id>.jsonl`，UTF-8，一行一个 JSON 对象，追加写入不覆盖；目录 POSIX 0700、文件 0600（Windows 尽力而为）。`seq` 会话内从 1 单调递增（会话头为第 0 行/首行）。**禁止字段**：API Key、原始确认输入、异常 traceback、模型 HTTP 请求/响应原文。会话可含模型可见的代码/命令结果与 diff（spec 8.1）。

**首行 `session`（会话头）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `type` | `"session"` | 固定 |
| `version` | int | 会话格式版本（1） |
| `session_id` | string | 安全字符集，无路径分隔符/`..` |
| `repo_root` | string | `git rev-parse --show-toplevel` 结果 |
| `created_at` | string | UTC ISO-8601 |
| `model` | string | `"live"` 或 `"mock"`（不记密钥、不记模型请求正文） |
| `sandbox` | string | `read-only` / `workspace-write` / `danger-full-access` |
| `baseline_status` | array | `[{path, status}]`（`git status` 清单，敏感文件省略） |
| `baseline_diff_summary` | object | `{files_changed, added, removed, truncated, omitted_sensitive, digest}`（摘要，不存完整大 diff） |

**事件行**

| `type` | 必需字段 | 可选/说明 |
| --- | --- | --- |
| `user` | `seq`, `task` | 用户任务文本 |
| `assistant` | `seq`, `turn`, `content` | 模型最终文本或同轮说明；`turn` 从 1 起 |
| `tool_call` | `seq`, `turn`, `dispatch_id`, `model_call_id`, `tool`, `arguments` | `dispatch_id` 网关分配、会话内唯一单调；`model_call_id` 仅模型关联；`arguments` 为已解析的结构化参数（含补丁内容/命令 argv，属模型可见数据） |
| `tool_result` | `seq`, `dispatch_id`, `status`, `code`, `data`, `executed` | 统一观察信封；`executed` 表示是否进入执行（扣费依据）；不写异常原文 |
| `approval` | `seq`, `dispatch_id`, `tool`, `choice`, `scope` | `choice` ∈ `once`/`session`/`deny`/`unavailable`/`eof`/`canceled`；`scope` ∈ `apply_patch_workspace`/`command_exact`/null；**只记选择，不记原始按键/输入** |
| `status` | `seq`, `phase`, `status`, `reason`, `turn` | 任务级状态变化；终态 `completed`/`failed`/`stopped`/`blocked`/`interrupted`；`reason` 为稳定码 |
| `diff` | `seq`, `trigger`, `status`, `summary`, `truncated`, `omitted_sensitive` | `trigger` ∈ `baseline`/`final_capture`/`diff_unavailable`；内部 diff 捕获作为只读系统动作记账本但不含 `dispatch_id`、不扣工具预算；最终展示内容另由输出层从捕获结果渲染，不重复写超限大字段 |
| 预算/内部（可合并入 `status`） | `seq`, `kind`, `used`, `limit` | 记录回合/工具调用预算变化、上下文丢弃计数等安全计数 |

**恢复与校验**：逐行严格解析；非 JSON 行、未知 `type`、缺必需字段、类型错误、`seq` 不递增 → `session_corrupt`（4），不静默修复、不继续追加。`resume` 恢复历史、基线、账本计数与仓库绑定；`dispatch_id` 从事件最大 `dispatch_id` + 1 续增；未决 `tool_call` 无终态 `tool_result` 标记取消且不执行；会话授权不恢复；`--sandbox`/`--model` 可覆盖会话记录并记录新状态（切换沙箱使授权失效）。

### 3.5 `--json` 输出与 diff 字段结构

`exec --json` 的 stdout 恰好一个 UTF-8 JSON 对象加单个换行，无 ANSI/进度/日志/提示。顶层字段至少包含 spec 要求的 `version`、`session_id`、`status`、`reason`、`exit_code`、`full_auto`（布尔）、`final_message`、`diff`、`ledger`（仅安全字段：`seq/turn/dispatch_id/tool/decision/stage/code/executed/charge/used/limit`，不含原始参数/文件正文/确认输入/异常原文）。`diff` 结构：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `diff.session.files` | array | 本次会话改动：每项 `{path, change, added, removed, binary, diff}`；`change` ∈ `created`（会话新建未跟踪，附内容 diff）/`modified`（基线干净，现改动）/`modified_on_baseline`（基线已有改动且继续修改，标注“叠加在基线改动上”） |
| `diff.session.truncated` | bool | 最终 diff 超过 256 KiB 截断标记 |
| `diff.session.omitted_sensitive` | int | 省略的敏感文件段计数 |
| `diff.baseline.status` | array | 基线状态清单 `[{path, status}]`（敏感省略） |
| `diff.baseline.summary` | object | 基线 diff 摘要 `{files_changed, added, removed, truncated, omitted_sensitive}` |
| `diff.baseline.diff` | string | 基线 diff（受最终上限与敏感省略约束，可空） |
| `diff.baseline.truncated` | bool | 基线摘要/展示截断标记 |
| `diff.truncated` | bool | 两段合并截断总标记 |

同一文件同时有基线与会话改动时必须落在 `modified_on_baseline`，不得把基线改动静默算作本次改动；敏感文件在两段均省略；二进制只给摘要不输出正文。人读模式使用同一数据结构渲染两段标题与截断/省略提示。

### 3.6 `apply_patch` 虚拟副本校验与逐文件原子替换

- **结构校验**：`edits` 1–100 项；每项严格为 `{path, old_text, new_text}`（update）或 `{path, create_text}`（create）之一，不得混用字段或含额外字段；所有文本字段合计 ≤256 KiB；`old_text` 非空；路径为仓库相对路径，经 3.8 校验（拒绝绝对路径、`..`、符号链接逃逸、敏感文件、`.git`、工作区外；`danger-full-access` 仅解除根边界，敏感与 `.git` 仍拒绝）；目标必须是普通 UTF-8 文本，按 3.8 二进制判定拒绝二进制；不支持删除/重命名/改权限。
- **虚拟副本**：以 `path -> 初始内容` 建立内存副本；按 `edits` 顺序依次应用，后一项看到前一项结果：update 要求 `old_text` 在当前虚拟内容中**恰好出现一次**（0 次或多次 → `patch_conflict`）；create 要求文件在原始工作区与虚拟副本均不存在、父目录存在且在工作区内（文件已存在 → `patch_conflict`，父目录缺失 → `invalid_patch`）。任一项失败即整批失败、零写入。全部通过后再进入写入阶段。
- **写入**：按涉及文件逐个原子替换：在同目录创建临时文件、写入完整内容（保留换行风格）、flush/关闭后 `os.replace` 覆盖目标（新建文件在替换前确认目标仍不存在，若被并发创建按 `patch_conflict`/`patch_write_failed` 处理）；每个文件独立替换。中途 I/O 失败立即返回 `patch_write_failed`，**不回滚、不重试**（可能已部分生效），观察提示用 `git_diff` 核对；超时按写失败处理且只尝试一次，不自动重试。写入后更新会话/账本事件；返回 `files_changed:[{path,action}]` 与 `edits_applied`。
- **沙箱关系**：`read-only` 在权限阶段即拒绝（`sandbox_denied`），审批与 `--full-auto` 不可覆盖；`workspace-write` 限制根内；`danger-full-access` 仍只写敏感规则允许的目标，且敏感文件/`.git` 在所有档位拒绝。

### 3.7 `run_command` 白名单匹配器

- **基本规则**：入参 `command`（字符串）与 `args`（字符串数组）；不经过 Shell，不拼接字符串，不解释管道、重定向、命令替换、通配符、环境变量赋值；`command` 不得含路径分隔符/盘符，不得是绝对或相对路径，必须通过 `shutil.which` 从 `PATH` 解析；未列出的可执行文件+子命令/参数组合一律 `command_not_allowed`。`cwd` 默认仓库根，必须位于允许工作区（`danger-full-access` 除外）且非敏感；`timeout_seconds` 1–600，默认 120。
- **匹配器结构**：每个白名单项 = 可执行文件名（精确小写匹配，Windows 兼容 `.exe`/`.cmd` 解析后核对）+ 固定前缀（如 `["-m","unittest"]`、`["test"]`、`["status"]`）+ 参数模式（逐 token 的允许选项/取值/路径/位置参数规则）+ 明确拒绝规则。按 7.4 表实现 `python -m unittest`、`python -m pytest`、`pytest`、`npm test`、`cargo test`、`go test`、`git status/log/show`；不放行 `npm run <任意脚本>`、`python -m` 其他模块、项目配置扩展白名单。`args` 中任何 NUL/控制字符、Shell 元字符（尤其 Windows 下 `& | < > ^ % ! " ( )` 与换行）直接拒绝。
- **路径参数**：任何形似路径的参数（含 `/`、`\`、盘符、`..`、以 `.` 开头或已知为路径的选项值）必须经 3.8 校验位于工作区内（`danger-full-access` 可放宽根边界但仍查敏感）且非敏感；选项需要取值时校验取值形态（如 `-k <pattern>`、`--maxfail=N`、`-n <N>`、`-run <regex>`、`-count=N`、`--tb=short|long|line` 等）。
- **`git` 的 `rev:path` 堵死**：`git show`/`git log` 的输出不做敏感过滤（输出可能包含 `.env` 内容），因此必须在参数侧堵死。匹配器对 `git` 子命令的每个参数：**拒绝任何含 `:` 的参数**（覆盖 `HEAD:.env`、`HEAD:path`、`<rev>:<path>` 形式；同时拒绝 `--output`、`--ext-diff`、`--textconv`、写操作及其他子命令）；拒绝任何含敏感路径段（按 `/`、`\`、`:` 切分后大小写不敏感匹配 6.2 清单，含 `.git` 任意路径段）的参数；拒绝绝对路径与工作区外路径；修订号参数仅允许符合修订号词法且不含 `:`/敏感段的 token。`git show/log` 的输出仍按工具观察 32 KiB 截断，且不做敏感过滤这一事实写入注释与测试（参数侧必须拒绝）。
- **通用敏感参数**：所有白名单命令的 `args` 都做敏感路径段检查（大小写不敏感），拒绝任何参数含 `.env`/`.env.*`（`.env.example`/`.env.sample` 例外）、`*.pem`/`*.key`/`*.p12`/`*.pfx`/`*.kdbx`、`id_rsa*`/`id_ed25519*`、`.ssh`/`.aws`/`.gnupg`、`.git` 段等；无法确定为路径但含敏感片段的参数一律拒绝（宁可误拒，不放行泄漏）。

### 3.8 路径与敏感文件校验（Windows 与 Linux 统一）

- **输入约束**：路径为 UTF-8 字符串、1–4096 字节、禁止 NUL；拒绝空串/仅空白；相对路径以仓库根解析；`workspace-write`/`read-only` 拒绝绝对路径、盘符路径、UNC 路径与 `..` 逃逸；`danger-full-access` 允许绝对路径/UNC 但仍做敏感与 `.git` 检查（不解除命令白名单/审批/账本）。
- **规范化与真实路径**：先做词法规范化（统一分隔符、折叠 `.`、处理 `..`），再对存在的路径取 `os.path.realpath`（解析符号链接/Windows 8.3 短名/联接点），对不存在目标（如 `create_text` 新文件）解析其最近存在父目录的真实路径后拼接剩余段；以 `os.path.normcase`（Windows 大小写不敏感、盘符/UNC 归一）做根包含判定，POSIX 按字面大小写。根内判定基于真实路径，因此符号链接指向根外即 `out_of_scope`。
- **Windows 专项**：识别盘符（`C:`、`C:\`、`C:relative` 盘符相对路径拒绝）、UNC（`\\server\share`）、扩展长度/设备路径（`\\?\`、`\\.\` 在受限档位拒绝）、保留设备名；大小写不敏感比较；8.3 短名通过真实路径解析后再比较；NTFS 交替数据流（`:`）在路径中拒绝。Linux 专项：不折叠大小写、`/` 为分隔符、解析符号链接、拒绝 NUL；对大小写不敏感敏感文件匹配仍用 `casefold`（spec 6.2 要求避免跨平台绕过）。
- **敏感文件判定**：对**词法路径与真实路径**都检查；按路径段/文件名大小写不敏感匹配：`.git` 任意路径段、`.env`、`.env.*`（例外 `.env.example`、`.env.sample` 放行）、`*.pem`、`*.key`、`*.p12`、`*.pfx`、`*.kdbx`、`id_rsa*`、`id_ed25519*`、`.ssh/`、`.aws/`、`.gnupg/`。命中返回 `sensitive_file_denied`；所有工具、所有沙箱档位（含 `danger-full-access`）一致生效。`list_files`/`search_text` 遍历时跳过敏感项，`git_diff` 整段省略并计数 `omitted_sensitive`，最终展示两段均省略。
- **二进制判定**：读取前 8192 字节，含 NUL 或 UTF-8 解码失败即二进制；`read_file` 返回 `binary_file`，`search_text` 跳过，`apply_patch` 拒绝，`git_diff` 以摘要表示不输出正文。

### 3.9 子进程：Windows `.cmd` 垫片、无 Shell 启动、超时终止进程树

- **启动方式**：`command` 仅允许白名单可执行名，内部用 `shutil.which` 在 `PATH` 中解析为绝对路径（模型不能提供路径）。POSIX 直接 `subprocess.Popen([resolved, *args], shell=False, stdin=DEVNULL, ...)`；Windows 上 `npm` 解析为 `npm.cmd` 垫片，不自行拼接 `cmd /c` 字符串，而是用 `Popen([resolved, *args], shell=False)` 交给 `CreateProcess` 启动 `.cmd`（由系统按批处理语义进入命令解释器），同时白名单参数模式与元字符拒绝保证模型不能注入命令解释器语法；Python 3.11/3.12 对批处理参数的引号处理按 CPython 的规则执行，不额外手工拼接。若解析结果不是 `PATH` 中的预期垫片（如工作区内伪造 `npm.cmd`）则 `command_not_allowed`。这一残余的命令解释器介入在文档/注释中明确“不是 OS 沙箱”。
- **环境与输入**：继承父进程环境后删除所有 `CODEAGENT_*` 变量（Windows 环境变量名大小写不敏感，按 `name.upper().startswith("CODEAGENT_")` 过滤，含 `CODEAGENT_LITE_MODEL_*` 与 `CODEAGENT_LITE_BOCHA_API_KEY`）；不提供 stdin（`DEVNULL`/关闭）；`cwd` 为校验后的仓库根或允许路径。
- **输出收集与截断**：独立读取 stdout/stderr 管道（避免死锁），保留末尾窗口，合计最多 32 KiB（按字段截断并标记 `stdout_truncated`/`stderr_truncated`，并继续收敛以保证含信封序列化 ≤32 KiB）；非零退出码为正常结果（`status=ok` + `exit_code`），`spawn_failed` 为启动失败。
- **超时终止进程树**：POSIX 以 `start_new_session=True` 启动，超时先向进程组 `SIGTERM`，短暂等待后 `SIGKILL`（`os.killpg`）；Windows 以 `taskkill /T /F /PID <pid>`（或等价 Job Object 方案，见待确认 A-19）尽力终止整棵进程树，随后回收句柄；尽力而为，不承诺清理被脱离的孙进程。超时返回 `timeout` 观察，不自动重试，只调用一次。

### 3.10 终端层：`rich` / `prompt_toolkit` 使用边界

- **惰性加载**：只有交互 TTY 且非 `--json` 时，`terminal.py` 才在函数内部导入 `rich`（渲染 diff/表格/状态）与 `prompt_toolkit`（提示符输入、历史、Ctrl-C/EOF 处理）。非 TTY（管道、CI）、`exec`、`--json`、`demo` 路径完全不导入这两个库，也不输出 ANSI/进度条/额外日志。
- **职责边界**：`rich` 仅负责 TTY 下的展示（审批面板、最终答复、两段 diff、进度），不参与策略判断与数据生成；`prompt_toolkit` 仅负责交互输入与按键读取，审批按键解析、作用域判断仍在 `approval.py`（以便内存流测试不依赖真实终端）。非 TTY 一次性命令的审批走普通 `stdin.readline` 或直接不可用，不加载交互组件；`exec` 不读确认输入。
- **降级**：若交互终端中第三方库导入失败或渲染异常，退化为纯文本输出（仍满足字段与安全要求），不因展示失败改变任务状态或退出码；错误输出仍走 stderr 且不含 traceback。`demo review` 的提示与精确 `yes` 仍由 001 `Confirm` 输出，不经过 002 终端层。

### 3.11 审计事件、哈希链与 fail-closed

- **唯一写入者**：`coding/audit.py` 负责事件构造、规范化序列化、哈希链、append-only 写入、尾部校验、链校验与查询；gateway/runtime 只通过注入的 audit 端口发事件，不直接打开审计文件；`audit` 不导入 runtime/gateway/session。
- **记录与哈希**：每条记录含 `seq`（会话审计文件内从 1 严格递增）、`ts`（UTC ISO-8601）、`session_id`、`run_id`、`step`、`dispatch_id`（适用时）、`event`、`prev_hash`、`event_hash` 与安全载荷。首条 `prev_hash` 为 64 个 `0`；`event_hash = sha256_hex(prev_hash + canonical_json(record_without_prev_hash_and_event_hash))`，规范化 JSON 键排序、数组保序、无多余空白、UTF-8、`ensure_ascii=False`。校验时逐行重算并核对 `prev_hash`/`seq`，报告首个断裂 `seq`。
- **事件载荷**：`gateway_decision` 每个实际经过的阶段一条（`stage`/`result`/`code`，拒绝后不再记录后续阶段）；`tool_executing` 含 `tool`/`args_hash`/`target_summary`/`sandbox`；`tool_finished` 含 `duration_ms`/`exit_code`/`timed_out`/`command_kind`/`files_changed`/`diff_hash`/观察字节数/归档标志；`side_effect_receipt` 含语义键、`files_changed`、变更后文件哈希摘要、`replayed`；`diff_captured` 含 `trigger`/`status`/`diff_hash`；`verifier_result` 见 3.14；`state_transition` 记录 Run/Step 每次迁移。字段只含安全信息，不写密钥、原始参数、文件正文、确认输入或异常原文。
- **写入顺序与失败处理**：`tool_executing` 先落盘成功才调用处理器；`tool_finished` 执行后落盘。审计写入器在会话开始建文件并记录尾部长度/哈希，每次追加前校验文件存在且尾部一致；写入失败、文件被删除、截断或尾校验失败进入降级：写/命令直接返回 `audit_unavailable`（不调用处理器、不扣预算），只读工具可继续但输出警告（stderr 或 JSON `warnings`）。`resume` 遇到有 executing 无 finished 的 `dispatch_id` 标记结果未知，不自动重放，并写 `resumed` 事件。
- **Run/Step 状态机**：Run 状态 `created/running/waiting_approval/completed/stopped/blocked/failed/interrupted`，终态不迁移；Step 为每个模型回合。运行时把每次迁移（含等待审批进入/返回、中断、停止、失败、完成）发 `state_transition` 审计事件；`run_started`/`run_finished` 记录任务边界与计数。
- **查询命令**：`cli` 的 `audit` 子命令调用 `audit.py` 的查询接口：事件流（`--json` 单对象 `{version,session_id,events}`）、`--verify`（合法 0；断裂/损坏 1 并给出 `broken_seq`）、`--result <dispatch_id> [--page N]`（按 UTF-8 字节分页，每页内容 ≤32 KiB；JSON 含 `page/total_pages/total_bytes/content`；越界页为空内容退出 0；缺失归档 4）。`audit` 不要求 Git 仓库、不读模型密钥、不建会话/审计文件。

### 3.12 语义幂等键与副作用回执

- **键**：`semantic_key = session_id:tool:sha256(canonical_json(arguments))`，对象键排序、数组保序；与 `dispatch_id` 并存。幂等阶段先按 `(session_id, dispatch_id)` 查派发终态，再对 `apply_patch` 查语义键回执；两者都不使用 `model_call_id`。
- **回执**：`apply_patch` 成功返回后，网关把语义键、`dispatch_id`、`files_changed` 与变更后文件 SHA-256 写入 ledger 回执表并发 `side_effect_receipt`；同会话同语义键再次提交（含新 `dispatch_id`、对象键重排、`resume` 后）在幂等阶段直接返回已有回执观察（`status=ok`、`data.replayed=true`、原 `files_changed`/文件哈希、`receipt_dispatch_id`），不进入审批/预算/处理器，不重复扣费，并发 `side_effect_receipt`（`replayed=true`）。失败 `apply_patch` 不建回执。
- **`run_command`**：执行后只记回执（语义键、`dispatch_id`、`exit_code`、`timed_out`），不拦截重复调用；每次调用仍走完整管线并扣预算。只读四工具不建回执。回执表随会话持久化并在 `resume` 恢复，不跨会话共享。

### 3.13 大结果摘要与脱敏归档

- **触发**：工具观察（含信封）按 UTF-8 序列化 >32 KiB 时，由 `context.summarize_and_archive(observation, dispatch_id, session_id)` 处理；≤32 KiB 原样返回、不归档。
- **摘要**：`status`/`code`、总字节数、总行数、前 10 行、后 10 行、错误行（大小写不敏感匹配 `error`/`fail`/`exception`/`traceback`，最多 20 行）、`truncated=true`、`archive:{dispatch_id,path,bytes}`；摘要序列化 ≤32 KiB，不含密钥。
- **归档**：先脱敏再写入 `~/.codeagent-lite/sessions/<session-id>.results/<dispatch_id>.txt`（POSIX 目录 0700/文件 0600，Windows 尽力而为）。脱敏规则：环境变量名含 `KEY`/`TOKEN`/`SECRET`/`PASSWORD` 或前缀 `CODEAGENT_`（大小写不敏感）的值替换为 `[REDACTED]`；常见 token 形态（`sk-...`、`Bearer ...`、`ghp_...`、`AKIA...`、`-----BEGIN ... PRIVATE KEY-----` 块等）替换为 `[REDACTED]`。摘要也基于脱敏后内容生成。
- **取回**：不新增第七个工具；只能通过 `codeagent audit <session-id> --result <dispatch_id> [--page N] [--json]` 分页读取，按 UTF-8 字节切分、不拆多字节字符，每页内容 ≤32 KiB；页码 1 起，越界页返回空内容退出 0，缺失归档返回 4 `audit_result_not_found`。

### 3.14 Verifier 规则证据核对

- **时机**：最终 diff 捕获成功后、`run_finished` 前；规则判定，不调用模型、不做模型自评。最终 diff 捕获失败先按 REQ-15 返回 `stopped/diff_unavailable`，不进入 Verifier 覆盖。
- **声称识别**：最终答复大小写不敏感匹配固定列表 `测试通过`、`测试全部通过`、`已修复`、`tests pass`、`all tests pass`；不匹配则 `verifier_result=no_claim`，`completed` 语义不变。
- **证据**：边界为本次 run 最后一次成功 `apply_patch` 的审计 `seq`；无成功 patch 时以 `run_started` 的 `seq` 为界。边界之后必须有至少一次测试类 `run_command`（7.4 中 `python -m unittest`、`python -m pytest`、`pytest`、`npm test`、`cargo test`、`go test`；`git` 只读子命令不算），且最后一次测试类 `run_command` 的 `exit_code=0`、`timed_out=false`；同时 `diff_captured(trigger=final_capture,status=ok)` 存在。
- **判定与输出**：有声称但缺测试证据 → `stopped/unverified`（2），缺失码 `missing_test_pass`；最后一次测试失败 → `stopped/unverified`（2），`last_test_failed`；缺最终 diff → `diff_not_captured`（正常路径先被 `diff_unavailable` 拦截）。人读输出列出缺失证据说明；`exec --json` 的 `verifier` 对象含 `claim`/`result`/`missing_evidence`。每次运行都发 `verifier_result` 审计事件（安全字段）。

---

## 4. 依赖

仅允许 `httpx`、`rich`、`prompt_toolkit`（REQ-17），只定下限、不锁版本，`requires-python >=3.11` 不变；构建仍为 setuptools。版本下限按“支持 Python 3.11/3.12、所需 API 稳定、无额外运行时传递依赖”选择：

| 依赖 | 下限 | 理由（为何需要、不用会付出什么代价） |
| --- | --- | --- |
| `httpx` | `>=0.27` | 002 需要 `stream: true` 的 SSE 流式读取、连接/读取超时控制、明确禁用自动重定向与重试、可控 TLS/URL 校验，并能在默认测试中注入 `MockTransport` 做离线流式测试（AC-09）。标准库 `http.client` 无内置流式迭代/超时分层/重定向控制，需自写 SSE 缓冲、重定向拒绝、代理/连接生命周期与测试替身，代码量和协议缺陷风险更高；0.27 起流式与 transport 接口稳定且支持 3.11/3.12。 |
| `rich` | `>=13.7` | 交互 TTY 下展示审批面板、分两段的 diff 与截断/省略标记、状态进度（REQ-15 允许交互 TTY 用 rich 呈现）。不用则需手写 ANSI 转义、宽度换行与颜色降级，Windows 终端兼容性差；13.7 支持 Python 3.11/3.12 且渲染 API 稳定。仅交互 TTY 惰性导入，非 TTY/JSON 零加载。 |
| `prompt_toolkit` | `>=3.0.43` | 交互模式需要可用的行编辑、历史、Ctrl-C 取消当前任务回到提示符、EOF 退出（REQ-15/5.1），且审批输入需与任务执行分离。只用内置 `input()` 时行编辑/历史缺失、Ctrl-C 与多字节输入处理受平台终端差异影响，难以稳定实现“取消任务不退出会话”；3.0.43 支持 3.11/3.12。仅交互 TTY 惰性导入，审批逻辑本身不依赖它（测试用内存流）。 |

说明：三者均为 spec 明确允许的运行时依赖，不引入任何非目标库（无 MCP、搜索 SDK、数据库、调度、缓存、插件框架）；`pyproject.toml` 只写 `>=` 下限，不写上限/精确版本/锁文件；默认测试不联网、不构建、不安装（REQ-17）。

---

## 5. 实施切片

每片独立可验收、独立提交，不出现“最后一起联调”；每片结束默认测试离线通过，且 001 既有测试与 demo golden 不回归。

### S1 CLI 骨架 + help + 配置 + `exec`/`mock` 空任务（含 `demo` 迁移）

- **包含 REQ/AC**：REQ-01、REQ-02（仓库根与 `not_git_repo`）、REQ-09（配置缺失/非法、`mock` 默认离线行为）、REQ-12（`--json` 单对象与退出码骨架、`--full-auto` 校验）、REQ-16、REQ-17（依赖声明与入口）、REQ-18（命令表/工具表骨架清单）；AC-01、AC-02（模型/工具计数为 0 部分）、AC-12（骨架部分）、AC-16、AC-17、AC-18（清单部分）。
- **完成判据（可运行验证）**：`python -m unittest discover -s tests -p "test_*.py" -v` 全绿且无跳过；顶层与各子命令 `-h/--help` 退出 0 且 fake provider/工具计数 0、会话目录无新增；非法参数（未知命令/选项、缺值、非法枚举、`--model-timeout 0`、`--search-limit 0`、`--full-auto` 用于一次性、`resume` 带新任务）返回 4 且 stderr 无 traceback；`live` 缺三变量返回 1 且只列缺失变量名、不建会话/不调用模型；`exec --model mock --json "..."` 输出单个 JSON 对象且字段齐全、退出码符合 5.3；仓库外返回 4；`codeagent demo`/`codeagent demo review`（管道输入）与 001 golden 逐字节一致；`codeagent-lite`/`python -m codeagent_lite` 行为一致。
- **依赖**：无前置；交付 CLI/配置/错误码/输出骨架与 demo 适配。

### S2 只读三工具 + `git_diff` + 网关管线 + 账本 + 审计/语义幂等/归档

- **包含 REQ/AC**：REQ-03（六工具注册表、管线顺序、`dispatch_id` 幂等、语义幂等键、多调用串行、拒绝不扣费）、REQ-04（默认预算、预检、回合/工具计数核心）、REQ-05、REQ-08、REQ-10（路径/敏感/只读档、跨平台校验核心）、REQ-19（网关/拒绝/幂等/路径/敏感注释）、REQ-20（审计事件/哈希链/写入顺序/fail-closed/Run-Step 状态机核心）、REQ-21（语义幂等与回执核心）、REQ-22（摘要+归档部分）；AC-03、AC-04（核心部分）、AC-05、AC-08、AC-10（只读与路径/敏感部分）、AC-20（核心）、AC-21（核心）、AC-22（摘要/归档部分）。
- **完成判据**：用注入的脚本化 `MockModel` 与临时 Git 仓库跑：注册表恰为六工具；计数处理器断言阶段顺序、被拒处理器 0 次、预算不变；`call_0` 两轮复用仍是新调用；同 `(session_id, dispatch_id)` 重放不再审批/执行/不扣费；多调用按序、任一被拒不阻断、观察一起返回；`list_files/read_file/search_text/git_diff` 排序/截断/二进制/敏感/`.git`/符号链接逃逸/无 HEAD 仓库/暂存区/未跟踪/外部 diff 禁用全部符合 AC-05/08；单观察序列化 ≤32 KiB；上下文注入小预算验证停止与硬约束不截断；r3 增补：`coding/audit.py` 哈希链/篡改定位/安全字段/尾校验/失败 fail-closed；`tool_executing` 先落盘、`tool_finished` 后落盘；审计失败时写/命令 `audit_unavailable`、只读继续并警告；Run/Step 状态迁移全审计；同语义键 `apply_patch` 重复提交返回回执且不重复审批/执行/扣费，`run_command` 只记不拦截，只读工具不建回执；超 32 KiB 观察生成摘要并脱敏归档、截断标记含路径与 `dispatch_id`。T08、T11、T15 按 r3 增补扩展。
- **依赖**：S1（CLI/配置/错误码/输出骨架）。账本与会话暂在内存，S5 落盘；审计文件 S2 起落盘（独立于会话文件）。

### S3 `apply_patch` + 审批 + 基线 diff 展示 + Verifier

- **包含 REQ/AC**：REQ-06、REQ-10（`workspace-write` 写边界）、REQ-11（y/a/n/回车/无效键、作用域、EOF、不可用、blocked 判定）、REQ-12（`exec --full-auto` 对写文件、只读不覆盖）、REQ-15（基线采集、两段 diff 展示、`diff_unavailable`、最终 diff 256 KiB、敏感省略）、REQ-19（审批/`--full-auto`/diff 基线脱敏注释）、REQ-23（Verifier 证据核对）；AC-06、AC-10（写边界部分）、AC-11（自动部分）、AC-12（`--full-auto` 写部分）、AC-15（基线/diff 部分）、AC-23。
- **完成判据**：临时仓库验证 update/create、`old_text` 0/多次冲突、父目录/已存在冲突、零写入失败、注入 I/O 失败 `patch_write_failed` 不重试且 `git_diff` 可见部分生效、超时单次；审批内存流测试 `y`/`a`/`n`/回车/无效键/EOF、授权作用域与失效、同轮其他调用继续、`blocked_after_denial`、一次性非 TTY 拒绝观察 vs `exec` 不可用 3；基线已有改动 + 会话新建 + 叠加修改 + 敏感文件场景两段展示正确；`exec --full-auto --sandbox read-only` 仍拒绝；`--full-auto` 用于一次性返回 4；r3 增补：最终 diff 捕获发 `diff_captured`；Verifier 在 diff 捕获后规则核对完成声称（固定中英文模式、最后一次 patch 后最后一次测试类 `run_command` 退出码 0 且未超时、diff 已捕获），无证据/测试失败判 `stopped/unverified`（2）并输出缺失证据，有证据正常 `completed`，无声称语义不变，`verifier_result` 记审计，Verifier 不额外调用模型；diff 捕获失败优先 `diff_unavailable`。T24 按 r3 增补扩展。
- **依赖**：S2（网关/只读工具/账本/路径敏感）。

### S4 `run_command` + 白名单 + 沙箱三档

- **包含 REQ/AC**：REQ-07、REQ-10（三档完整矩阵、命令白名单、`danger-full-access` 仅解除路径边界）、REQ-12（`--full-auto` 对命令、显著 `full_auto=true`）、REQ-04（超时扣费/不重试）、REQ-19（命令白名单/子进程环境清理/超时注释）；AC-07、AC-10（完整）、AC-12（完整）、AC-03/04（命令相关部分）。
- **完成判据**：临时仓库运行 7.4 允许命令；`; | $()` 作为字面 argv 不触发 Shell；非零退出码正常结果；`npm run <脚本>`、`python -m` 其他模块、`python -c`、`cmd /c`、管道/重定向、cwd 逃逸、敏感/工作区外路径参数全部拒绝；`git HEAD:.env`/`git show HEAD:.env` 等 `rev:path` 与含敏感段参数全部拒绝；超时终止进程树且只调用 1 次；子进程环境无任何 `CODEAGENT_*`；stdout/stderr 合计与观察 ≤32 KiB 且截断标记正确；Windows 上 `npm test` 通过 `.cmd` 垫片无 Shell 字符串拼接启动（在 Windows 测试环境验证）；三档矩阵与 `--full-auto` 输出 `full_auto=true` 验证。
- **依赖**：S3（审批/`--full-auto` 框架）。

### S5 会话持久化 + `resume` + `AGENTS.md`

- **包含 REQ/AC**：REQ-13、REQ-14、REQ-02（resume 仓库绑定）、REQ-11（授权不恢复/切换沙箱失效）、REQ-15（会话文件脱敏/权限）、REQ-19（会话恢复/不重放注释）、REQ-20（resume 未知结果标记/审计链续接）、REQ-21（回执随会话持久化与恢复）；AC-13、AC-14、AC-11（resume 相关）、AC-02（仓库绑定部分）、AC-20（resume 部分）、AC-21（回执恢复部分）。
- **完成判据**：临时 HOME 下生成 `~/.codeagent-lite/sessions/<id>.jsonl`，首行会话头含基线清单/摘要、`seq` 递增、记录 `dispatch_id` 与 `model_call_id`、无 Key/原始确认输入/traceback、POSIX 0700/0600；`resume` 无 ID 选当前仓库最近会话、要求同仓库根、可改 `--sandbox`/`--model`、不支持带新任务；恢复历史/基线/账本、`dispatch_id` 从最大事件续增、历史工具不重放、未决调用取消、授权不恢复；不存在/损坏/仓库不匹配/非法 ID 返回 4 且不追加；`AGENTS.md` 标记进入 mock 模型输入、子目录不加载、缺失正常、超 32 KiB 截断标记、要求越权内容仍被策略拒绝、会话中修改不重读而 resume 重读；r3 增补：会话 JSONL 与审计 JSONL 分离、权限 0700/0600、以 `session_id`+`dispatch_id` 关联，会话持久化回执事件；`resume` 依据“有 executing 无 finished”标记结果未知、不自动重放，续接审计链并写 `resumed` 事件，恢复回执表且不跨会话。T30、T33 按 r3 增补扩展。
- **依赖**：S4（六工具/审批/账本完整事件模型）；会话文件事件 schema 在此片统一落盘。

### S6 真实模型流式接入 + 交互终端

- **包含 REQ/AC**：REQ-09（live 流式、多工具分片、失败分类、超时/URL）、REQ-04（流式下回合/预算）、REQ-11（交互 y/a/n 展示与真实终端行为）、REQ-15（人读输出分工、Ctrl-C 交互/一次性、脱敏）、REQ-19（流式多工具解析注释）；AC-09（自动假传输部分）、AC-11（人工终端部分）、AC-15（Ctrl-C/输出/脱敏部分）、AC-01（人工终端部分）。
- **完成判据**：注入假 HTTP 传输（不联网）流式返回多 tool_calls 分片与最终答复：断言 `stream=true`、工具目录六工具、按 index 累积、参数 JSON 完整后才进网关、`call_0` 复用不被误判；超时/HTTP 错/截断流分别 `model_error`/`invalid_decision`，无重试/无重定向/无 mock 回退；密钥不出现在输出/会话/日志；`live` 缺变量与 URL 非法返回 1；交互 TTY 显示 y/a/n 提示与面板、Ctrl-C 取消当前任务回提示符且会话不退出、一次性/`exec` Ctrl-C 130 `interrupted`；非 TTY 与 `--json` 不加载 `rich`/`prompt_toolkit`（导入钩子断言）。真实服务验证仅人工/`integration/` 脚本，默认测试不发现。
- **依赖**：S5（会话持久化以记录流式多调用与中断）。

### S7 评测集（10–20 个迷你仓库任务）+ 打包分发（pipx）+ 审计查询命令

- **包含 REQ/AC**：REQ-17（打包/入口/依赖下限校验）、REQ-18（非目标清单审计）、REQ-19（注释抽查工具化/人工清单）、REQ-16（安装后旧入口兼容）、REQ-20（`audit` 命令事件流/`--verify`）、REQ-22（`audit --result` 分页取回）；AC-17、AC-18、AC-19（人工抽查支撑）、AC-20（查询部分）、AC-22（分页取回部分）。
- **完成判据**：`integration/` 下提供 10–20 个迷你 Git 仓库夹具与任务清单（覆盖只读排查、修复测试、多文件补丁、拒绝危险操作、拒绝审批、resume、预算/上下文停止、敏感文件、`--full-auto`、`--json` 等），离线模式用脚本化 mock 可重复通过并校验退出码/状态/账本/diff 分档；可选真实模型运行脚本独立于默认测试；`pipx install .`/构建安装验收（由 `integration/install_cli.py` 扩展或新增脚本）验证 `codeagent`/`codeagent-lite` 入口、`requires-python`、依赖集合与下限；README 分发与 pipx 说明、留存/非 OS 沙箱声明核对；默认测试仍离线零费用；r3 增补：新增 T43 实现 `codeagent audit <session-id> [--json] [--verify] [--result <dispatch_id> [--page N]]`，不要求 Git 仓库/不读模型密钥/不建会话，`--verify` 断裂退出 1 并指出断裂 `seq`，`--result` 每页 ≤32 KiB、UTF-8 安全、越界空页退出 0、缺失归档返回 4。
- **依赖**：S1–S6 全部功能；不改变前面切片语义。

---

## 6. 测试策略

### 6.1 AC 映射（自动 / 人工 / 集成）

| AC | 自动化（默认测试，`tests/`） | 人工（真实终端/评审） | 集成（`integration/`，默认不发现） |
| --- | --- | --- | --- |
| AC-01 | 帮助/非法参数/退出码/无副作用/无 traceback；`tty_required` 用非 TTY 流 | 真实终端 `codeagent` 提示与 EOF 退出 0 | — |
| AC-02 | 临时 Git 仓库与子目录/嵌套/submodule/worktree、仓库外 4、模型输入根、git log/远端不变 | — | — |
| AC-03 | 注册表六工具、阶段顺序计数、幂等、多调用串行、重放、超时单次、`tool_error` 观察、处理器不可见 | — | — |
| AC-04 | 默认预算常量与无调整入口；注入小预算的回合/工具/上下文/内部 diff 不扣费 | — | — |
| AC-05 | 只读三工具全部边界、截断、敏感、符号链接、参数非法、观察 ≤32 KiB | — | — |
| AC-06 | `apply_patch` 更新/新建/冲突/零写入/注入 I/O 失败/超时单次/路径与敏感拒绝 | — | — |
| AC-07 | 白名单正反例、字面 argv、非零退出码、`rev:path` 拒绝、超时进程树、环境清理、截断 | — | Windows/Linux 真实命令行为在 CI 矩阵验证 |
| AC-08 | `git_diff` 暂存/未暂存/未跟踪/二进制/敏感/无 HEAD/外部 diff 禁用/32 KiB/错误码 | — | — |
| AC-09 | 配置缺失/非法、mock 无环境变量、假 HTTP 传输流式多工具、超时/HTTP/截断、密钥不泄漏 | — | 真实模型服务脚本（人工/独立执行） |
| AC-10 | 三档 × 六工具矩阵、只读不可覆盖、路径/符号链接逃逸、danger 敏感仍拒、`.env.example` 放行 | 帮助/文档/UI 写明“策略边界，不是 OS 沙箱” | — |
| AC-11 | 审批按键/作用域/失效/EOF/不可用/blocked 两情形/`demo review` 精确 `yes` | 真实终端 y/a/n 提示与 `demo review` 旧提示 | — |
| AC-12 | `exec` 无 TTY 拒绝、`--full-auto` 写/命令/危险档/只读仍拒/一次性 4、`--json` 单对象与字段 | — | — |
| AC-13 | 临时 HOME 会话文件 schema/权限/脱敏、resume 全部规则与 4 类错误 | — | — |
| AC-14 | `AGENTS.md` 加载/不递归/缺失/截断/越权仍拒/会话中不重读/resume 重读 | — | — |
| AC-15 | 两段 diff 归属、新建文件、敏感省略、内部捕获不扣费、`diff_unavailable`、`tool_error` 与内部异常、SIGINT 130 | 真实终端 Ctrl-C 交互行为 | — |
| AC-16 | 三入口一致、`demo`/`demo review` 与 001 golden 逐字节、旧选项、非法参数 4、环境 1、无工作区/子进程/网络副作用 | 真实终端 `demo review` 精确 `yes` | 安装后入口验证 |
| AC-17 | 读取 `pyproject.toml` 校验依赖集合/下限/`requires-python`；默认测试离线不构建 | — | Windows/Linux × 3.11/3.12 CI 记录 |
| AC-18 | 工具/命令表/依赖表/子进程调用清单静态审计；无 `git commit/push`、无新命令搜索 | 人工逐项审查非目标 | — |
| AC-19 | — | 抽查关键路径中文“为什么”注释与实现一致性 | — |
| AC-20 | 审计文件分离/append-only、事件分类、哈希链与篡改定位、安全字段、写入顺序、fail-closed、Run/Step 状态机、审计查询流/`--verify` | — | — |
| AC-21 | 语义键规范化、重复 `apply_patch` 返回回执且只改一次、`run_command` 只记不拦截、只读无回执、失败不建回执、恢复回执不跨会话 | — | — |
| AC-22 | >32 KiB 摘要+脱敏归档、环境值/token 脱敏、截断标记、六工具不变、`audit --result` 分页/越界/缺失 | — | — |
| AC-23 | 无声称不变、有证据 completed、缺证据/测试失败/顺序错/非测试命令 unverified 2、模式识别、`verifier_result` 审计、无额外模型调用 | — | — |

### 6.2 注入与离线保证

- **模型注入**：`runtime` 只依赖 `ModelProvider` 协议（`next(...)`）。默认测试注入 `MockModel`（按脚本返回多 `ToolRequest`/最终答复/错误，记录调用次数与请求内容，不读环境变量、不联网）；真实流式解析用 `coding/providers.py` 的解析函数 + 注入 `httpx.MockTransport`（构造 SSE 字节流分片、HTTP 错误、截断流、超时），不启动真实连接。`exec`/一次性/交互通过向 `cli.main_entry` 传入内存 `stdin/stdout/stderr` 与 `isatty` 布尔值测试，不依赖真实 TTY；审批测试向 `ApprovalPort` 传入内存按键流。
- **Git 夹具**：`tests/` 内提供夹具工厂（计划只定义行为，不写代码）：在 `tempfile.TemporaryDirectory()` 中 `git init`、配置本地 user.name/email、提交初始文件，按需创建分支/暂存/未暂存/未跟踪/二进制/敏感文件/符号链接/无 HEAD 仓库/子目录/嵌套仓库；所有 git 子进程使用固定本地配置，不访问远端；测试结束清理临时目录。测试不修改真实仓库，不写真实 HOME（会话测试通过临时 HOME/USERPROFILE 环境变量隔离）。
- **离线零费用**：默认测试只用 mock provider、假 HTTP transport、临时目录与白名单内的本地命令（python/unittest 等），不访问网络、不要求密钥、不安装依赖、不构建；`integration/` 的真实模型/真实远端/安装验收不被默认 `unittest discover` 发现（按 001 约定放 `integration/` 且默认只发现 `tests/test_*.py`）。可用 socket 守卫在默认测试中断言无外连（仅测试进程内），但不得在生产代码留后门。
- **兼容 golden**：S1 起保存 001 `demo`/`review` 的预期输出（从 001 现有行为生成固定 golden 文件，含 stdout/stderr/退出码），默认测试逐字节比较 `codeagent demo`、`codeagent demo review`（管道拒绝）、旧入口三种调用；任何后续切片改动 CLI 分派都必须通过 golden。

---

## 7. 风险与回退

### 7.1 分片风险与回退

| 切片 | 主要风险 | 失败时回退方式 |
| --- | --- | --- |
| S1 | CLI 分派改动破坏 001 `demo` 输出/退出码；参数错误码与配置错误码混淆；`main` 改动导致旧入口回归 | 保留 001 `run/display/Confirm/parser` 原符号，`demo` 走独立 `demo_cli`；S1 引入 golden 逐字节测试，失败即回退到上一提交（001 原 `__main__`）并只保留纯新增的 `coding/` 空骨架与测试；不合并破坏 golden 的提交 |
| S2 | 路径/敏感校验跨平台漏检；网关阶段顺序/预算计数错误；`git_diff` 参数或敏感段处理错误；观察超 32 KiB | 以计数处理器测试锁定阶段顺序与零副作用；路径校验集中单点（`workspace.py`）便于回退；若某工具实现不达标，回退该切片提交，保持 S1 的 CLI 可用与 demo 兼容，不把未通过的工具有条件放行 |
| S3 | `apply_patch` 部分写入/回滚误实现；审批作用域过宽或 EOF/blocked 判定错误；基线归属错误 | 写入严格“全量校验后逐文件原子替换、失败不重试不回滚”，用注入 I/O 失败测试锁定；审批以内存流测试覆盖矩阵；若基线展示缺陷，回退到 S2（无写工具）状态，禁用 `apply_patch` 入口前先回退提交而非放宽策略 |
| S4 | 白名单被绕过（`rev:path`、敏感段、Shell 元字符、`.cmd` 垫片）；超时进程树残留；Windows 平台差异 | 白名单匹配器默认拒绝、集中测试正反例；`git` 参数侧禁止 `:` 与敏感段；若 Windows `.cmd` 启动或进程树终止不可靠，回退 S3 提交并保持 `run_command` 未启用（不以放宽白名单换取通过）；`danger-full-access` 仅路径放宽的断言必须通过 |
| S5 | 会话文件泄漏密钥/确认输入；损坏会话被继续追加；`dispatch_id` 恢复复用；resume 重放历史调用 | 会话写入只接受白名单字段，敏感扫描测试；损坏即 4 且不追加；`dispatch_id` 从最大事件续增测试；若持久化/恢复缺陷，回退 S4 提交（内存会话仍可运行，功能可用但不含 resume） |
| S6 | 流式协议分片解析错误、截断 JSON 误入网关；真实服务行为差异；非 TTY 误加载交互库；Ctrl-C 状态错误 | 解析器纯函数 + 假 transport 覆盖分片/截断/超时；终端库惰性导入断言；若真实模型接入不稳定，回退 S5 提交并保持 `--model mock` 可用，不自动回退/不切换模型；不把真实服务测试放入默认测试 |
| S7 | 评测集依赖真实服务或引入非目标；打包遗漏入口/依赖；pipx 安装失败 | 评测集默认走离线 mock，真实运行独立脚本；打包验收独立于默认测试；失败只回退 S7 提交，保留 S1–S6 功能；不引入白名单外依赖 |

### 7.2 001 `demo` 行为被破坏的检测

- **检测时点**：**S1 引入 golden 逐字节比较**（REQ-16/AC-16），之后每个切片的完成判据都包含该测试，且 CI/本地默认测试均运行。
- **检测内容**：`codeagent demo`、`codeagent demo review`（含管道输入拒绝退出 3）、`codeagent-lite demo`、`python -m codeagent_lite demo` 的 stdout、stderr、运行时退出码与 001 基线逐字节比较；参数合法路径要求 0/1/2/3 表不变；`demo` 无工作区/会话目录/子进程/网络副作用（计数/目录断言）。
- **防绕过**：golden 文件在 S1 从 001 当前实现生成后冻结，后续切片不得修改 golden 或断言；任何差异先定位是分派层还是 001 模块被改，回退到上一可用提交；参数非法返回 4 与 `demo -h` 作为明确新增行为单独测试，不混入 golden 冻结路径。

### 7.3 r3 新增风险与回退

- **审计写入失败/被删除**：审计模块作为写/命令执行前的强制关卡；写入失败或尾部校验不匹配直接 `audit_unavailable`，不允许“先执行再补审计”。测试注入失败与删除文件场景；若实现无法可靠检测删除，回退该切片提交，不以放宽 fail-closed 换取通过。
- **哈希链/查询兼容**：事件字段与规范化序列化固定，任何字段变动都要同步 spec/tests；`audit --verify` 必须只读、不修复文件；损坏审计不自动截断或重写。
- **语义幂等误拦截**：仅对 `apply_patch` 成功回执拦截，`run_command` 不拦截，只读工具不建回执；规范化序列化对象键排序、数组保序；回执不跨会话。若出现误拦截，回退语义幂等检查而不是放开写操作。
- **归档脱敏漏检**：归档前统一脱敏环境变量敏感值与常见 token 形态，摘要基于脱敏结果；测试植入多种哨兵；发现泄漏即阻断该切片，不删除脱敏规则。
- **Verifier 误判**：规则固定、证据只取本次 run 审计事件，按 `seq` 核对最后一次 patch 之后的最后一次测试类 `run_command`；缺失证据判 `unverified` 而非放行；diff 捕获失败优先 `diff_unavailable`。任何放宽需同步 spec/AC-23 并重新审核。

---

## 8. REQ-19 中文“为什么”注释模块清单

关键路径必须用中文注释解释**为什么**（非复述代码、非虚假安全声明），至少覆盖以下模块与主题：

| 模块 | 必须注释的主题 |
| --- | --- |
| `coding/gateway.py` | 六阶段固定顺序的原因；拒绝不扣预算；`dispatch_id` 分配与 `(session_id, dispatch_id)` 幂等、`model_call_id` 不作幂等依据；预算预检在审批之前；恢复不重放；处理器引用只交网关 |
| `coding/ledger.py` | 为何 `executing` 即扣费（含超时/失败）；为何拒绝/取消/审批不可用/重放不扣费；恢复时从最大 `dispatch_id` 续增不得复用 |
| `coding/approval.py` | 审批按键语义与作用域为何这样划分；为何 `--full-auto` 只提升 `ask` 不改沙箱/不越敏感与白名单；为何授权不跨 resume/沙箱切换；为何只记选择不记原始输入 |
| `coding/session.py` | 为何追加不覆盖、`seq`/`dispatch_id` 单调；为何损坏即报错不修复；为何未决调用只标记取消；为何不写密钥/确认输入/traceback；基线不重采的原因 |
| `coding/providers.py` | 流式 `delta.tool_calls` 按 index 累积与参数 JSON 完整才入网关的原因；截断/非法协议为何 `invalid_decision`；为何不重试/不重定向/不回退 mock；错误不泄漏响应正文/密钥 |
| `coding/context.py` | 硬约束不截断、最近完整工具交互必须可容纳、旧交互从旧到新丢弃的取舍；`AGENTS.md` 只影响建议不改变策略 |
| `coding/diff.py` | 基线与本次改动为何必须分离、叠加标注；敏感段为何省略；内部捕获为何不审批不扣工具预算但必须记账；固定 git 参数禁用外部 diff/textconv/pager 的原因 |
| `coding/workspace.py` / `coding/policy.py` | 路径规范化/真实路径/符号链接/大小写/盘符/UNC 校验为何统一处理；敏感文件大小写不敏感与 `.env.example/.sample` 例外；所有沙箱含 `danger-full-access` 仍拒绝敏感；命令白名单为何参数侧堵死 `git rev:path` 与敏感段（因 git show/log 输出不做敏感过滤）；`--full-auto` 边界；非 OS 沙箱声明 |
| `coding/tools/patch.py` | 为何全量校验后才写、逐文件原子替换、中途失败不回滚不重试（写超时不重试）及用 `git_diff` 核对 |
| `coding/tools/command.py` | 为何 argv 直传不经 Shell；为何剔除全部 `CODEAGENT_*` 环境变量；超时为何只尝试一次并尽力终止进程树；Windows `.cmd` 垫片启动与残余解释器风险 |
| `coding/terminal.py` | 为何非 TTY/`--json` 完全不加载交互库；为何审批逻辑不依赖终端库 |
| `coding/cli.py` / `coding/demo_cli.py` | 为何参数非法为 4 而配置非法为 1；为何 `demo` 隔离保留 001 行为与 golden |

注释不得包含密钥、内部路径或“隔离/安全沙箱/无法逃逸”等与实现不符的安全承诺。

---

## 9. 待确认清单（停下等待审核，不自行拍板）

**spec 已延后、按 interim 执行但需确认无异议：**

1. **A-08**：会话不自动清理、不加密、POSIX 0700/0600（Windows 尽力而为），文档写明留存事实；清理命令/保留期限/加密延后。
2. **A-14**：嵌套仓库、submodule、worktree 不做特殊处理，跟随 `git rev-parse --show-toplevel` 自然结果。
3. **A-15**：只读仓库根 `AGENTS.md`，会话中不重读，下次会话/resume 才生效。
4. **A-18**：依赖下限（本计划第 4 节）——`httpx>=0.27`、`rich>=13.7`、`prompt_toolkit>=3.0.43`；只定下限不锁版本；测试矩阵 Windows/Linux × CPython 3.11/3.12。请确认下限选择或指定其他下限。
5. **A-19**：子进程环境继承父进程后剔除全部 `CODEAGENT_*`；超时尽力终止进程树（POSIX 进程组、Windows `taskkill /T /F` 或 Job Object）；默认 120 秒。请确认 Windows 进程树方案是否接受 `taskkill`（或要求 Job Object/ctypes 方案）。

**计划层需要确认的取舍：**

6. **32 KiB 口径**：是否同意以“含信封序列化后 ≤32 KiB”为硬约束，载荷（内容/stdout+stderr/diff）在该约束内再截断（对应第 0.1 节张力 1）。
7. **最终 diff 捕获失败与工具 `git_diff` 失败**：是否同意第 0.1 节张力 2 的统一映射（内部捕获失败终止为 `stopped/diff_unavailable`；工具失败仍按观察返回）。
8. **“成功工具调用”定义**（`blocked_after_denial` 判定）：模型执行了工具但结果为 `tool_error`、或 `run_command` 非零退出码、或 `apply_patch` 返回 `patch_write_failed` 时，是否算“成功工具调用”从而清除“最后拒绝后无成功调用”标记？计划倾向：只有执行且观察 `status=ok` 才算成功；`tool_error`/`patch_write_failed` 不清除；`run_command` 非零退出码按 `status=ok`（命令结果）清除。请确认。
9. **会话 ID 形态**：计划倾向使用随机 URL 安全字符（如 16–32 位十六进制/UUID 无连字符或短随机串），校验安全字符集且禁止路径分隔符/`..`；是否要求特定格式（如时间前缀）？另：`resume` 无 ID 时“最近一次会话”按 `created_at` 还是文件 mtime 排序？计划倾向 `created_at` 且仅限同仓库根，请确认。
10. **会话文件内容边界**：会话 `tool_call` 是否允许记录已解析的结构化 `arguments`（含 `apply_patch` 的 `old_text/new_text`、命令 argv）与 `tool_result` 的模型可见数据（spec 8.1 允许代码/命令结果与 diff）？计划倾向允许，但安全账本视图与 `--json.ledger` 只含安全字段，不含原始参数/正文。请确认。
11. **Windows `npm` `.cmd` 启动**：计划不自行拼接 `cmd /c` 字符串，而由 `shutil.which` 解析后 `Popen([resolved, *args], shell=False)` 启动并由白名单拒绝元字符；是否接受该残余命令解释器介入（文档明确非 OS 沙箱），或要求改为 Job Object/直接调用 npm JS 入口（会引入额外假设）？
12. **`--json` 的 `diff` 字段细节**：第 3.5 节的字段名（`session.files[].change` 的 `created/modified/modified_on_baseline`、`baseline.summary` 等）是否作为契约冻结；`diff.baseline.diff` 是否需要输出基线完整 diff 还是仅摘要（受 256 KiB 与敏感省略约束）？计划倾向输出受约束的基线 diff 文本 + 摘要，请确认。
13. **`resume` 的 `--model` 覆盖语义**：`resume --model live` 在缺环境变量时是否在加载会话后、调用模型前返回 1 `invalid_config`（且不损坏会话）？计划按此实现，请确认。
14. **交互 Ctrl-C 的退出码**：交互模式任务中 Ctrl-C 仅取消任务回到提示符（进程最终按 EOF 0）；提示符处 Ctrl-C 是否忽略/清行而不退出？计划按“提示符 Ctrl-C 不退出、EOF 退出 0”，请确认。
15. **`demo` 参数非法返回 4 的实现边界**：计划通过 `demo_cli` 前置校验实现，不改 001 `run` 内部逻辑；`--help` 作为新增行为返回 0（不进入 001 `parser`）。请确认不要求改动 001 冻结文件内部实现。

---

## 10. r3 变更清单

- 基线从 `coding-client-02-r2` 升为 `coding-client-02-r3`；只更新 002 四份文档，不改代码与 S1 行为。
- 第 0.3 节记录 r3 增补口径（不移植服务端形态、审计 fail-closed、32 KiB 摘要+归档、语义幂等、Verifier、切片归属）。
- 模块表新增 `coding/audit.py`，扩展 `gateway`/`ledger`/`context`/`runtime`/`session`/`output`/`errors`/`cli` 职责与依赖方向：gateway/runtime 只发审计事件，不直接写文件；audit 不依赖 runtime。
- 数据流补充会话/审计文件分离、摘要归档、网关审计与 Verifier；新增 2.3 审计写入点与顺序（`tool_executing` 先落盘、`tool_finished` 后落盘）。
- 新增 3.11 审计与哈希链、3.12 语义幂等与回执、3.13 摘要与归档、3.14 Verifier。
- 切片归属：审计事件/哈希链与语义幂等随 S2（T08/T11 扩展）；归档随 S2 上下文（T15 扩展）；Verifier 随 S3（T24 扩展）；会话/恢复配合 T30/T33 扩展；`audit` 查询命令新增为 S7 任务 T43。
- AC 映射表补充 AC-20 至 AC-23；风险与回退补充 7.3；待确认清单仍按 spec 第 12 节与第 9 节既有条目执行。