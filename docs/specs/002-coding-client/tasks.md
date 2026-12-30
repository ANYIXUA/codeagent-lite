# CodeAgent 002 · 任务拆分

基线：`coding-client-02-r3`（来源：`docs/specs/002-coding-client/spec.md`）
计划来源：`docs/specs/002-coding-client/plan.md`
范围：只拆任务，不写实现代码，不修改 spec/plan。
任务总数：43（T01–T43）。r3 不重编号 T01–T42；S1 任务 T01–T07 保持不变；扩展 T08、T11、T15、T24、T30、T33，并新增 S7 任务 T43。

## 执行口径

- 严格按 S1–S7 切片顺序推进；每片至少一个任务。任务完成后默认测试全绿，再执行一次 `git commit`（message 含任务编号），**不 push**。
- 每个任务先写失败测试并确认失败原因是目标行为缺失，再写最小实现；不得删除拒绝分支、放宽断言或跳过失败。
- 默认测试命令使用 `python -B -m unittest discover -s tests -p "test_*.py" -v`：离线、无密钥、零费用、不构建、不安装、不联网。001 `demo` 仍可用 `python -B -S -m codeagent_lite demo` 验证零第三方加载。
- 真实模型、真实命令/终端人工步骤与安装验收只放 `integration/`，默认测试不发现。
- 关键路径中文注释只写“为什么”，不得写与实现不符的安全承诺（REQ-19）；每个任务点名需要注释的路径。
- 本轮新增约束已写入对应任务：`git show` 只放行 `--stat/--name-only/--no-patch`（T25/T28）；基线只存状态清单、摘要与按文件内容哈希，`--json` 的 `diff.baseline` 不输出 diff 全文（T23/T24/T30）；`apply_patch` 所有沙箱只写工作区内，`danger-full-access` 只解除读与命令的路径边界（T09/T18/T28）；`__main__` 与 `coding` 包全程函数内惰性导入，`dispatch_id` 只由 ledger 分配（T06/T08/T11/T33）。
- plan 第 9 节待确认事项按已定口径执行：会话 ID 为时间前缀+随机串，`resume` 最近按 `created_at`；成功工具调用指观察 `status=ok`（`run_command` 非零退出码算成功，`tool_error`/`patch_write_failed` 不算）；会话文件允许记录结构化 `arguments` 与模型可见 `tool_result`，安全账本视图不含原始参数；依赖下限 `httpx>=0.27`、`rich>=13.7`、`prompt_toolkit>=3.0.43`；Windows 进程树用 `taskkill /T /F`，`npm.cmd` 按 plan 3.9 启动，S4 含 Windows 真机验证；交互提示符 Ctrl-C 不退出、EOF 退出 0；`resume --model live` 缺变量在加载会话后返回 1 且不损坏会话。

### r3 增补执行口径

- 本轮只改 002 四份文档，不写代码、不改 S1 已实现行为、不进入 S2；工具注册表仍恰好六个，`audit` 是 CLI 命令不是工具。
- 审计事件与哈希链、语义幂等随 S2（T08/T11 扩展）；超 32 KiB 摘要与归档随 S2 上下文（T15 扩展）；Verifier 随 S3（T24 扩展）；会话/审计分离与回执持久化随 T30 扩展，`resume` 未知结果/回执恢复/审计链续接随 T33 扩展；`audit` 查询命令新增为 S7 任务 T43。
- 每个扩展任务列出的新增失败测试名与 `tests.md` 的 TEST-20-* 至 TEST-23-* 完全一致；覆盖的 REQ/AC 与 AC→任务覆盖表同步；S1 任务 T01–T07 的正文不改。
- 审计字段只含安全信息；`tool_executing` 先落盘、`tool_finished` 后落盘；审计失败写/命令 fail-closed（`audit_unavailable`），只读继续并警告；Verifier 规则判定、不额外调用模型。

### 已知冲突与迁移边界

1. **旧 001 测试中编码了被 002 推翻的接口**：`tests/test_cli.py` 的 `Packaging.test_pyproject_declaration` 断言零依赖/仅旧入口，`Packaging.test_main_matches_run` 断言 `main(["review"])` 走旧语义，`Offline.test_documented_commands` 断言旧测试命令。它们与 REQ-17、REQ-16、REQ-01 直接冲突。按“spec 优先”与 spec 第 9 节“001 测试实现阶段同步”，T01、T06、T41 只迁移这三处被推翻的断言；其余 001 断言、`run/display/Confirm/parser` 直接调用测试与 `demo` golden 冻结不动。**补记（审核批准，随 T06 提交）**：另批准迁移两处旧断言——`Commands.test_demo_and_pipe` 的 `command("review")` 改为 `command("demo", "review")`、`Packaging.test_piped_yes_never_executes_mark` 的 `main(["review"])` 改为 `main(["demo", "review"])`；只改入口参数，断言的期望值与语义不变。
2. **旧安装验收编码了零依赖/仅根目录模块的 wheel**：`integration/install_cli.py` 与 `integration/test_install_cli.py` 需在 T39 迁移到 002 的 `coding` 包布局与依赖下限；仍保留“默认测试不发现安装验收”。
3. **AC-07 字面 argv 与 plan 3.7 元字符拒绝的张力**：T25/T26 按更具体的 AC-07 验证：`;`、`|`、`$()` 作为白名单允许参数模式中的**单个参数值**时必须原样进入 argv、不触发 Shell；独立管道/重定向/命令替换结构、NUL/控制字符与 Windows 批处理元字符仍拒绝。若审核要求严格按 plan 3.7 全拒，只调整 T25/T26 该组用例，不放宽其他白名单。

---

## S1 · CLI 骨架 + help + 配置 + `exec`/`mock` 空任务（含 `demo` 迁移）

### T01 依赖声明与打包入口骨架（S1）

1. **目标与所属切片**：声明 002 允许的运行时依赖下限、`codeagent`/`codeagent-lite` 双入口与 `coding` 子包布局。
2. **覆盖的 REQ/AC**：REQ-17、REQ-16；AC-17、AC-16（入口声明部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/__init__.py`、`tests/test_coding_packaging.py`；修改 `pyproject.toml`、`tests/test_cli.py`（仅迁移 `Packaging.test_pyproject_declaration` 中被 002 推翻的依赖/入口断言）。
4. **TDD 顺序**：先写 `tests/test_coding_packaging.py::test_dependencies_lower_bounds_and_console_scripts`，断言 `requires-python==">=3.11"`、运行时依赖恰为 `httpx>=0.27`/`rich>=13.7`/`prompt_toolkit>=3.0.43`（只写下限、无锁版本）、`scripts` 同时含 `codeagent` 与 `codeagent-lite` 且指向 `codeagent_lite.__main__:main`、`packages` 含 `codeagent_lite.coding`；同时把旧 `test_pyproject_declaration` 改到 002 预期。预期红：`AssertionError`（依赖仍为空、缺 `codeagent`、缺 `coding` 包）。最小实现：修改 `pyproject.toml`，新增空 `codeagent_lite/coding/__init__.py`。跑绿：`python -B -m unittest discover -s tests -p "test_coding_packaging.py" -v` 与 `python -B -m unittest discover -s tests -p "test_cli.py" -v`。
5. **完成判据**：上述两条命令 `OK`，无失败/错误/跳过；`pyproject.toml` 无上限或精确锁版本；001 其余测试不回归。

- **依赖/并行**：无前置；本任务是 T02–T07 的前置，不与它们并行；T02 与 T03 在本任务完成后可并行。
- **提交**：`git commit -m "T01 声明 002 依赖与打包入口骨架"`，不 push。
- **中文注释路径（REQ-19）**：无关键路径，本任务不新增“为什么”注释。

### T02 命令行解析、帮助与用法错误（S1）

1. **目标与所属切片**：建立新命令面解析、顶层/子命令 `-h/--help`、非法参数统一返回 4 且无副作用。
2. **覆盖的 REQ/AC**：REQ-01、REQ-18；AC-01。
3. **涉及文件**：新建 `codeagent_lite/coding/cli.py`、`codeagent_lite/coding/errors.py`、`tests/test_coding_cli.py`。
4. **TDD 顺序**：先写 `tests/test_coding_cli.py::test_help_top_and_subcommands_exit_zero_without_side_effects`、`::test_invalid_usage_and_values_return_4_without_traceback`、`::test_non_tty_interactive_and_resume_return_tty_required`、`::test_help_never_reads_repo_config_or_creates_session`。覆盖未知命令/选项、缺值、非法枚举、`--model-timeout 0`、`--search-limit 0`、`--full-auto` 用于一次性、`resume` 带新任务、`--json` 用于非 `exec`、无 TTY 的 `codeagent`/`resume`。预期红：模块不存在或 `ImportError` 之外的行为断言失败（有效红须是返回码/帮助/副作用断言失败）。最小实现：`coding/errors.py` 稳定码常量；`coding/cli.py` 的 `parse`/`main_entry` 实现命令表、帮助、参数互斥与校验，非法参数在任何仓库/配置/会话副作用前返回 4，帮助返回 0；不引入 `--yes`/`--auto-approve` 等选项。跑绿：`python -B -m unittest discover -s tests -p "test_coding_cli.py" -v`。
5. **完成判据**：上述命令 `OK`；stderr 无 traceback；临时 HOME 下帮助/非法参数均不创建 `~/.codeagent-lite`。

- **依赖/并行**：依赖 T01；可与 T03 并行。
- **提交**：`git commit -m "T02 实现 002 命令面解析与帮助退出码"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/cli.py` 说明为何命令行参数非法为 4、配置/环境非法为 1，以及为何参数错误必须在任何副作用前返回。

### T03 模型配置校验与默认预算（S1）

1. **目标与所属切片**：读取并校验 `CODEAGENT_LITE_MODEL_*`、`live`/`mock`、超时、URL 与固定默认预算 30/60/256 KiB。
2. **覆盖的 REQ/AC**：REQ-09、REQ-04；AC-09（配置部分）、AC-04（默认预算部分）、AC-01。
3. **涉及文件**：新建 `codeagent_lite/coding/config.py`、`tests/test_coding_config.py`。
4. **TDD 顺序**：先写 `tests/test_coding_config.py::test_live_missing_each_var_returns_1_names_only_without_values`、`::test_mock_does_not_read_environment`、`::test_url_must_be_https_or_http_loopback`、`::test_invalid_timeout_and_default_limits_are_fixed`、`::test_cli_live_missing_env_creates_no_session_or_model_call`。断言缺 `API_KEY`/`NAME`/`BASE_URL` 任一返回 `invalid_config`（1），错误只列缺失变量名、不列值；`mock` 无环境可运行；远程 HTTP 拒绝、loopback HTTP 允许；默认 `max_turns=30`/`max_tool_calls=60`/`max_context_bytes=256*1024` 且无 CLI/配置调整入口。预期红：配置模块缺失或分类/脱敏断言失败。最小实现：`CodingLimits` 与 `load_model_config`，复用 `codeagent_lite.providers.check_timeout` 的正数校验思路与 001 URL 校验思路，但不修改根 `providers.py`。跑绿：`python -B -m unittest discover -s tests -p "test_coding_config.py" -v`。
5. **完成判据**：命令 `OK`；缺失变量测试中 stderr/异常消息不含变量值；`mock` 路径不读取环境变量。

- **依赖/并行**：依赖 T01；可与 T02 并行。
- **提交**：`git commit -m "T03 实现 002 模型配置校验与固定预算"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/config.py` 说明为何缺配置只报变量名、为何 mock 不读环境、为何默认预算不可由 CLI 调整。

### T04 Git 仓库根定位与 `not_git_repo`（S1）

1. **目标与所属切片**：用 `git rev-parse --show-toplevel` 发现仓库根，子目录/嵌套仓库/submodule/worktree 跟随 git 自然结果，仓库外返回 4。
2. **覆盖的 REQ/AC**：REQ-02；AC-02（仓库根与零调用部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/workspace.py`、`tests/test_coding_workspace.py`；修改 `codeagent_lite/coding/cli.py`（接入非 demo 命令的仓库探测）。
4. **TDD 顺序**：先写 `tests/test_coding_workspace.py::test_discover_uses_git_toplevel_from_subdir_and_nested_repo`、`::test_discover_follows_git_natural_result_for_worktree`、`::test_outside_repo_returns_4_not_git_repo_without_model_or_tool_calls`。预期红：模块缺失或仓库外仍继续执行/错误码不符。最小实现：`RepoRoot.discover(cwd)` 运行 git 只读命令；失败/非仓库映射 `not_git_repo`（4）；`cli` 在配置校验后、会话/模型前执行仓库探测。跑绿：`python -B -m unittest discover -s tests -p "test_coding_workspace.py" -v`。
5. **完成判据**：命令 `OK`；仓库外 CLI 返回 4、stderr 无 traceback、模型/工具计数 0；子目录得到的根等于 `git rev-parse --show-toplevel`。

- **依赖/并行**：依赖 T02（同改 `cli.py`）；T05 可与其并行（不同文件）。
- **提交**：`git commit -m "T04 实现 Git 仓库根定位与 not_git_repo"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/workspace.py` 说明为何以 git 自然结果为准、为何不做嵌套仓库特殊处理。

### T05 `demo` 隔离适配与 001 golden 冻结（S1）

1. **目标与所属切片**：保留 `codeagent demo [demo|review]` 的 001 正常输出/退出码，新增参数非法返回 4 与 `demo -h`，并冻结 golden。
2. **覆盖的 REQ/AC**：REQ-16、REQ-11（`demo review` 精确 `yes`）；AC-16、AC-01（demo help/参数部分）、AC-11（旧提示部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/demo_cli.py`、`tests/test_coding_demo_compat.py`、`tests/golden/demo.stdout`、`tests/golden/demo.stderr`、`tests/golden/review_pipe.stdout`、`tests/golden/review_pipe.stderr`、`tests/golden/demo_live_missing.stdout`、`tests/golden/demo_live_missing.stderr`。
4. **TDD 顺序**：先从当前 001 `codeagent_lite.__main__.run` 行为生成并冻结上述 golden（`demo` 退出 0、管道 `review` 退出 3、`demo --model live` 缺变量退出 1）；再写 `tests/test_coding_demo_compat.py::test_demo_and_review_pipe_match_001_golden_byte_for_byte`、`::test_demo_invalid_args_return_4_and_live_missing_env_returns_1`、`::test_demo_help_returns_0_without_entering_001_run`、`::test_demo_has_no_git_session_subprocess_or_network_side_effects`。预期红：`demo_cli` 缺失或非法参数仍走 001 返回 1/产生副作用。最小实现：`demo_cli.run_demo` 只做前置参数校验与分发；合法路径调用 001 `run`/`display`/`Confirm`，非法参数在进入 `run` 前返回 4，`-h/--help` 返回 0；不导入 002 运行时或第三方库。跑绿：`python -B -m unittest discover -s tests -p "test_coding_demo_compat.py" -v`。
5. **完成判据**：golden 逐字节比较通过；`demo`/`review` 不读 Git 仓库、不建会话、不启动子进程、不联网；旧选项 `--model live`/`--search bocha`/`--search-limit`/`--search-timeout` 语义保留，`--search-limit 0` 返回 4，`demo --model live` 缺变量返回 1。

- **依赖/并行**：依赖 T01、T02；可与 T04 并行（不同文件）。
- **提交**：`git commit -m "T05 隔离迁移 demo 子命令并冻结 001 golden"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/demo_cli.py` 说明为何 demo 必须隔离保留 001 行为、为何非法参数在进入旧 `run` 前返回 4、为何不加载 002 运行时。

### T06 惰性入口接线与旧入口一致（S1）

1. **目标与所属切片**：`main()` 委托 `coding.cli.main_entry`，`codeagent-lite`/`python -m codeagent_lite` 与新入口语义一致；`__main__` 与 `coding` 全程函数内惰性导入。
2. **覆盖的 REQ/AC**：REQ-16、REQ-01；AC-16、AC-01。
3. **涉及文件**：修改 `codeagent_lite/__main__.py`、`codeagent_lite/coding/cli.py`、`tests/test_cli.py`（仅迁移 `Packaging.test_main_matches_run` 中旧命令面断言，保留 `run`/`display`/`Confirm`/`parser` 直接测试）；新建 `tests/test_coding_entry.py`。
4. **TDD 顺序**：先写 `tests/test_coding_entry.py::test_main_uses_function_level_lazy_imports_without_cycle`、`::test_demo_path_does_not_import_third_party_or_coding_runtime`、`::test_legacy_entrypoints_share_new_command_semantics`、`::test_old_run_symbols_and_demo_golden_still_pass`。预期红：旧 `main` 不识别 `--help`/新参数，或顶层导入 `coding` 导致循环/污染 demo 模块集。最小实现：`main()` 保留流重配后，在函数体内 `from .coding.cli import main_entry` 并调用；`coding/cli.py` 仅在 demo 分支函数内导入 `demo_cli`；保留 `run/display/Confirm/Parser/parser/live_model/bocha` 全部旧符号与行为。跑绿：`python -B -m unittest discover -s tests -p "test_coding_entry.py" -v`、`... -p "test_coding_demo_compat.py" -v`、`... -p "test_cli.py" -v`。
5. **完成判据**：三命令 `OK`；`import codeagent_lite.__main__` 后 `sys.modules` 无 `codeagent_lite.coding`；`demo` 路径无 `httpx`/`rich`/`prompt_toolkit` 与 `coding.runtime/gateway/session/workspace`；`python -B -S -m codeagent_lite demo` 仍退出 0 且输出匹配 golden。

- **依赖/并行**：依赖 T04、T05；T07 依赖本任务。
- **提交**：`git commit -m "T06 接通惰性入口并保持旧入口一致"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/__main__.py` 说明为何在函数内导入 `coding.cli`（避免循环导入并保持 demo 零第三方加载）。

### T07 `exec --model mock --json` 骨架与输出退出码（S1）

1. **目标与所属切片**：最小运行时可完成 mock 单轮最终答复，`exec` 输出单个 JSON 对象/人读输出与退出码骨架。
2. **覆盖的 REQ/AC**：REQ-12、REQ-15（输出骨架）；AC-12（JSON 单对象与字段骨架部分）、AC-09（mock 无环境部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/providers.py`、`codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/output.py`、`tests/test_coding_exec_skeleton.py`；修改 `codeagent_lite/coding/cli.py`。
4. **TDD 顺序**：先写 `tests/test_coding_exec_skeleton.py::test_exec_json_mock_single_object_has_required_fields`、`::test_exec_json_has_no_ansi_or_extra_output`、`::test_exec_human_full_auto_marker_and_exit_code`、`::test_exec_mock_requires_no_env_and_no_network`。断言 stdout 恰为一个 UTF-8 JSON 对象加单个换行，含 `version`/`session_id`/`status`/`reason`/`exit_code`/`full_auto`（bool）/`final_message`/`diff`/`ledger`，`ledger` 仅安全字段，`diff` 含空的 `session`/`baseline` 结构；人读 `--full-auto` 含醒目 `full_auto=true`；退出码按 5.3。预期红：模块/字段/JSON 单对象断言失败。最小实现：`MockModel` 默认返回一条最终答复；`runtime` 单轮执行；`output.render_json`/`render_human`；`cli` 分派 `exec`；`mock` 不读环境、不导入第三方库。跑绿：`python -B -m unittest discover -s tests -p "test_coding_exec_skeleton.py" -v`。
5. **完成判据**：命令 `OK`；S1 完整默认测试 `python -B -m unittest discover -s tests -p "test_*.py" -v` 全绿且无跳过；`demo` golden 仍通过；临时 Git 仓库中 `exec --model mock --json "..."` 退出 0、stdout 无 ANSI/日志/提示。

- **依赖/并行**：依赖 T03、T06；T05 的 golden 需保持通过。
- **提交**：`git commit -m "T07 实现 exec mock JSON 骨架与输出退出码"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/output.py` 说明为何 JSON 只输出单对象、账本视图只放安全字段；`codeagent_lite/coding/runtime.py` 说明 `completed` 只表示模型最终答复且必要 diff 已捕获的语义。

---

## S2 · 只读三工具 + `git_diff` + 网关管线 + 账本

### T08 账本、预算计数与 `dispatch_id` 分配（S2）

1. **目标与所属切片**：实现 002 账本与预算计数；`dispatch_id` 只由 ledger 分配、单调递增，安全视图不含原始参数。
2. **覆盖的 REQ/AC**：REQ-03、REQ-04；AC-03（账本/幂等基础）、AC-04（扣费/不扣费部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/ledger.py`、`tests/test_coding_ledger.py`。
4. **TDD 顺序**：先写 `tests/test_coding_ledger.py::test_allocate_dispatch_id_is_monotonic_and_only_in_ledger`、`::test_executing_charges_once_even_on_timeout_or_failure`、`::test_denied_canceled_unavailable_replay_do_not_charge`、`::test_safe_view_excludes_raw_arguments_and_bodies`、`::test_restore_continues_after_max_dispatch_id`。预期红：模块缺失或计数/分配/脱敏断言失败。最小实现：`Ledger` 维护计数器、事件与安全视图；`allocate_dispatch()` 只在本模块递增；`executing` 即扣工具调用预算，拒绝/取消/审批不可用/幂等重放不扣；`restore(events)` 从最大 `dispatch_id` 续增。跑绿：`python -B -m unittest discover -s tests -p "test_coding_ledger.py" -v`。
5. **完成判据**：命令 `OK`；安全视图字段不含 `arguments`/文件正文/确认输入/异常原文；预算计数字段与上限一致。

- **依赖/并行**：依赖 S1 完成（T07）；可与 T09、T10 并行（不同文件）。
- **提交**：`git commit -m "T08 实现账本预算计数与 dispatch_id 分配"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/ledger.py` 说明为何 `executing` 即扣费（含超时/失败）、为何拒绝/取消/不可用/重放不扣费、为何恢复从最大 `dispatch_id` 续增不得复用、为何 `dispatch_id` 只归 ledger。

**r3 增补（REQ-20、REQ-21；AC-20、AC-21；S2）**

- **范围增补**：实现 `coding/audit.py` 的事件构造、规范化序列化、哈希链、append-only 写入与尾校验、链校验函数；`coding/ledger.py` 增加语义幂等键 `session_id:tool:sha256(canonical_json(arguments))` 与副作用回执表（`apply_patch` 成功回执含 `files_changed` 与变更后文件哈希；`run_command` 只记不拦截；只读工具不建回执），支持 `restore` 恢复回执。`audit` 不依赖 runtime/gateway/session，gateway/runtime 只发审计事件、不直接写文件。
- **涉及文件增补**：新建 `codeagent_lite/coding/audit.py`、`tests/test_coding_audit.py`；修改 `codeagent_lite/coding/ledger.py`、`tests/test_coding_ledger.py`。
- **新增失败测试**：`tests/test_coding_audit.py::test_audit_record_fields_canonical_serialization_and_hash_chain`（TEST-20-02）、`::test_audit_verify_function_detects_tampered_middle_line_and_reports_seq`（TEST-20-03）、`::test_audit_records_only_safe_fields_no_secrets_raw_args_content_or_exception`（TEST-20-12）；`tests/test_coding_ledger.py::test_semantic_key_is_session_tool_and_canonical_args_sha256`（TEST-21-01）。预期红：模块缺失，或哈希链/篡改定位/安全字段/语义键断言失败。
- **最小实现增补**：规范化 JSON（对象键排序、数组保序、无多余空白、UTF-8、`ensure_ascii=False`）；`event_hash = sha256_hex(prev_hash + canonical_json(record_without_prev_hash_and_event_hash))`，首条 `prev_hash` 为 64 个 `0`，`seq` 严格递增；审计字段白名单拒绝/剔除密钥、原始参数、文件正文、确认输入、异常原文；语义键对象键排序、数组保序；回执记录语义键、`dispatch_id`、`files_changed`、文件 SHA-256。
- **完成判据增补**：新增测试全绿；篡改中间行能定位首个断裂 `seq`；审计记录无敏感哨兵；语义键对对象键顺序不敏感、对数组顺序敏感；回执表恢复从会话事件续接。
- **中文注释路径增补**：`codeagent_lite/coding/audit.py` 说明为何 append-only、为何哈希链包含 `prev_hash` 与规范化序列化、为何只写安全字段、为何尾校验失败要 fail-closed；`coding/ledger.py` 说明为何语义键与 `dispatch_id` 并存、为何只对 `apply_patch` 成功建回执。

### T09 路径、敏感文件、二进制与三档沙箱策略（S2）

1. **目标与所属切片**：集中实现路径规范化/真实路径/符号链接/大小写/盘符/UNC 校验、敏感文件清单、二进制判定与三档 × 六工具权限矩阵。
2. **覆盖的 REQ/AC**：REQ-10、REQ-05；AC-10（矩阵/路径/敏感部分）、AC-05（路径/敏感/二进制部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/workspace.py`；新建 `codeagent_lite/coding/policy.py`、`tests/test_coding_policy.py`。
4. **TDD 顺序**：先写 `tests/test_coding_policy.py::test_permission_matrix_six_tools_three_sandboxes`、`::test_path_rejects_nul_absolute_dotdot_symlink_escape_and_windows_forms`、`::test_sensitive_files_case_insensitive_all_sandboxes_with_env_examples_allowed`、`::test_danger_full_access_lifts_read_path_boundary_but_not_sensitive`、`::test_apply_patch_target_must_stay_in_workspace_in_all_sandboxes`、`::test_binary_detection_nul_or_invalid_utf8`。覆盖 `.env`/`.env.local` 拒绝，`.env.example`/`.env.sample` 放行，`.git`/`id_rsa*`/`.ssh/` 等；`danger-full-access` 下 `apply_patch` 写工作区外仍 `out_of_scope`。预期红：模块/矩阵/路径断言失败。最小实现：`workspace.validate_path`/`is_sensitive`/`is_binary`/`RepoRoot` 真实路径判定；`policy.permission` 与路径/敏感预检；`danger-full-access` 仅解除读与命令的根路径边界。跑绿：`python -B -m unittest discover -s tests -p "test_coding_policy.py" -v`。
5. **完成判据**：命令 `OK`；大小写变体、符号链接逃逸、`..`、绝对路径、盘符/UNC 均被拒；敏感文件在所有档位拒绝；策略边界注释不含“隔离/安全沙箱/无法逃逸”等不实承诺。

- **依赖/并行**：依赖 T07；可与 T08、T10 并行。
- **提交**：`git commit -m "T09 实现路径敏感校验与三档沙箱策略"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/workspace.py`、`codeagent_lite/coding/policy.py` 说明为何统一做真实路径/大小写/符号链接校验、为何敏感规则大小写不敏感且例外放行、为何所有沙箱含 `danger-full-access` 仍拒绝敏感文件、为何 `apply_patch` 所有档位只写工作区内、为何不是 OS 沙箱。

### T10 六工具 Schema、目录、注册表与统一观察信封（S2）

1. **目标与所属切片**：定义恰好六个工具的目录/Schema、处理器私有注册表与含信封 32 KiB 截断的统一观察信封。
2. **覆盖的 REQ/AC**：REQ-03、REQ-05；AC-03（注册表/处理器不可见部分）、AC-05（观察上限部分）、AC-18（工具表清单部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/tools/__init__.py`、`codeagent_lite/coding/tools/common.py`、`tests/test_coding_tools_registry.py`。
4. **TDD 顺序**：先写 `tests/test_coding_tools_registry.py::test_catalog_is_exactly_six_tools_no_web_search`、`::test_schema_rejects_extra_fields_types_and_ranges`、`::test_envelope_truncates_to_32kib_including_envelope`、`::test_handlers_are_private_to_gateway_and_runtime_gets_catalog_only`。断言六个工具名恰为 `list_files`/`read_file`/`search_text`/`apply_patch`/`run_command`/`git_diff`；无 `web_search`；Schema 严格拒绝额外字段/类型/范围；信封成功 `status=ok,code=ok`，失败 `status=error,code=<稳定码>`。预期红：模块缺失或目录多/少工具/观察超限。最小实现：工具定义与严格参数校验；`ToolRegistry` 只在内部保存处理器表，公开仅目录与网关取处理器方法；`envelope` 按序列化总字节 ≤32 KiB 截断并标记。本任务只接入测试计数处理器；只读工具处理器在 T12–T14 接入。跑绿：`python -B -m unittest discover -s tests -p "test_coding_tools_registry.py" -v`。
5. **完成判据**：命令 `OK`；目录无搜索工具；序列化观察（含信封）≤32 KiB；运行时/模型拿不到处理器引用。

- **依赖/并行**：依赖 T07；可与 T08、T09 并行。
- **提交**：`git commit -m "T10 定义六工具 Schema 注册表与观察信封"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/tools/__init__.py` 说明为何处理器引用只交网关、为何注册表恰为六工具且不含搜索；`coding/tools/common.py` 说明为何 32 KiB 上限包含信封。

### T11 网关六阶段管线、幂等与预算预检（S2）

1. **目标与所属切片**：实现权限→Schema→幂等→预算预检→审批→执行扣费的固定顺序、`dispatch_id` 幂等与 `model_call_id` 仅关联。
2. **覆盖的 REQ/AC**：REQ-03、REQ-04；AC-03（核心）、AC-04（预检/扣费部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/gateway.py`、`tests/test_coding_gateway.py`；修改 `codeagent_lite/coding/ledger.py`。
4. **TDD 顺序**：先写 `tests/test_coding_gateway.py::test_pipeline_order_with_counting_handlers`、`::test_denied_stage_calls_no_handler_and_charges_no_budget`、`::test_dispatch_id_only_from_ledger_and_model_call_id_not_idempotent`、`::test_same_session_dispatch_replay_returns_terminal_without_approval_execute_or_charge`、`::test_budget_precheck_before_approval`、`::test_pending_approval_blocks_second_dispatch_and_charges_nothing`、`::test_tool_error_is_observation_and_write_timeout_calls_handler_once_no_retry`。预期红：模块缺失或阶段顺序/计数/幂等断言失败。最小实现：`CodingGateway.dispatch(request, dispatch_id=None)` 内部只调用 `ledger.allocate_dispatch()` 取得新 ID；模型 `call_id` 存为 `model_call_id`；幂等表按 `(session_id, dispatch_id)` 记录终态观察；预算预检在审批前；处理器只存网关私有表；审批端口先以注入桩测试，真实审批在 S3 接入。跑绿：`python -B -m unittest discover -s tests -p "test_coding_gateway.py" -v`。
5. **完成判据**：命令 `OK`；被拒阶段处理器 0 次、预算不变；同一 `call_0` 两轮得到不同 `dispatch_id` 且都执行；同 `(session_id,dispatch_id)` 重放不再审批/执行/扣费；写超时处理器只调用 1 次；`tool_error` 作为观察返回。

- **依赖/并行**：依赖 T08、T09、T10。
- **提交**：`git commit -m "T11 实现网关六阶段管线幂等与预算预检"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/gateway.py` 覆盖六阶段顺序、拒绝不扣预算、`dispatch_id` 由 ledger 分配与 `(session_id,dispatch_id)` 幂等、`model_call_id` 不作幂等依据、预算预检在审批前、恢复不重放、处理器引用只交网关。

**r3 增补（REQ-20、REQ-21；AC-20、AC-21；S2）**

- **范围增补**：网关按阶段发 `gateway_decision`（每阶段 `stage`/`result`/`code`）、`approval`、`budget_charge`、`tool_executing`、`tool_finished`、`side_effect_receipt` 审计事件；`tool_executing` 落盘成功后才调用处理器，`tool_finished` 执行后落盘；审计写入失败或审计文件被删除/尾校验失败时写/命令 fail-closed 返回 `audit_unavailable`（不执行、不扣预算），只读工具可继续并在输出警告；幂等阶段先查 `(session_id, dispatch_id)` 再查语义键，`apply_patch` 同语义键命中返回已有回执观察、不重复审批/执行/扣费；`run_command` 只记回执不拦截；只读工具不建回执；运行时实现 Run/Step 状态机（`created/running/waiting_approval/completed/stopped/blocked/failed/interrupted`，step 为每个模型回合），所有状态迁移发 `state_transition` 审计事件。
- **涉及文件增补**：修改 `codeagent_lite/coding/gateway.py`、`codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/errors.py`、`tests/test_coding_gateway.py`；新建 `tests/test_coding_audit_runtime.py`、`tests/test_coding_semantic_idempotency.py`。
- **新增失败测试**：`tests/test_coding_audit_runtime.py::test_audit_write_failure_fail_closed_denies_write_and_command_audit_unavailable`（TEST-20-04）、`::test_audit_failure_allows_readonly_with_warning_in_output`（TEST-20-05）、`::test_deleted_audit_file_then_write_or_command_refused_audit_unavailable`（TEST-20-06）、`::test_tool_executing_persisted_before_handler_and_finished_after_with_safe_fields`（TEST-20-07）、`::test_run_step_state_machine_transitions_all_logged_as_audit_events`（TEST-20-09）；`tests/test_coding_semantic_idempotency.py::test_duplicate_apply_patch_returns_receipt_without_reapproval_reexecute_or_charge_and_file_changed_once`（TEST-21-02）、`::test_same_patch_with_reordered_object_keys_hits_same_semantic_receipt`（TEST-21-03）、`::test_duplicate_patch_with_new_dispatch_id_still_hits_semantic_receipt`（TEST-21-04）、`::test_run_command_records_receipt_but_never_short_circuits_rerun`（TEST-21-05）、`::test_readonly_tools_create_no_side_effect_receipt`（TEST-21-06）、`::test_failed_apply_patch_records_no_receipt_and_can_retry`（TEST-21-07）、`::test_side_effect_receipt_audit_event_contains_only_safe_fields`（TEST-21-09）。预期红：审计事件缺失/顺序错误/fail-closed 未拒绝/重复 patch 再次执行或扣费/状态迁移未审计。
- **最小实现增补**：网关注入 audit 端口（测试可注入失败 sink，生产不设后门）；执行前先写 `tool_executing`，处理器返回后写 `tool_finished`（耗时、`exit_code`、`timed_out`、`command_kind`、`files_changed`、`diff_hash`、观察字节数、归档标志）；审计降级时对 `apply_patch`/`run_command` 返回 `audit_unavailable`，只读工具继续并输出 `audit_unavailable` 警告；语义键命中在审批/预算前返回回执观察并写 `side_effect_receipt`（`replayed=true`）；运行时维护 Run/Step 状态迁移并逐次写 `state_transition`。
- **完成判据增补**：新增测试全绿；审计失败/文件被删时写/命令处理器调用 0 次且预算不增，只读工具执行且输出含警告；`tool_executing` 的 `seq` 早于处理器执行、`tool_finished` 晚于执行；重复 `apply_patch` 处理器只执行一次、文件只改一次、不重复审批/扣费；`run_command` 重复调用均执行并各记回执；Run/Step 迁移全部有审计事件。
- **中文注释路径增补**：`coding/gateway.py` 说明为何 `executing` 先落盘、`finished` 后落盘，为何审计失败写/命令 fail-closed 而只读可继续，为何语义键命中在审批/预算前返回回执；`coding/runtime.py` 说明 Run/Step 状态机与 `state_transition` 的原因。

### T12 `list_files` 与 `read_file`（S2）

1. **目标与所属切片**：实现两个只读文件工具的确定性排序、范围/大小/行数截断、二进制/敏感/`.git` 跳过与错误码。
2. **覆盖的 REQ/AC**：REQ-05、REQ-10；AC-05（列目录/读文件部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/tools/read.py`、`tests/test_coding_read_tools.py`；修改 `codeagent_lite/coding/tools/__init__.py`。
4. **TDD 顺序**：先写 `tests/test_coding_read_tools.py::test_list_files_sorted_hidden_git_excluded_depth_limit_truncated`、`::test_list_files_skips_sensitive_and_does_not_follow_symlink`、`::test_read_file_default_32kib_and_1000_lines_first_wins`、`::test_read_file_range_and_original_newlines_preserved`、`::test_read_file_binary_large_invalid_range_errors`、`::test_read_file_large_file_requires_explicit_small_range`、`::test_read_tools_observation_serialized_not_over_32kib`、`::test_read_tools_invalid_path_or_sensitive_rejected_before_handler`。预期红：模块/工具处理器缺失或边界断言失败。最小实现：`list_files`/`read_file` 处理器接入注册表；目录按字典序、目录名以 `/` 结尾、隐藏文件包含、`.git`/敏感跳过；读文件默认先到 32 KiB 或 1000 行截断并标记，含信封继续截断至 ≤32 KiB；错误映射 `path_not_found`/`not_a_directory`/`file_not_found`/`not_a_file`/`binary_file`/`file_too_large`/`invalid_range` 等。跑绿：`python -B -m unittest discover -s tests -p "test_coding_read_tools.py" -v`。
5. **完成判据**：命令 `OK`；输出排序/截断标记确定；越界/敏感/非法参数由网关拒绝且处理器 0 次。

- **依赖/并行**：依赖 T10、T11；T14、T15 可与其并行（不同文件）。
- **提交**：`git commit -m "T12 实现 list_files 与 read_file 只读工具"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/tools/read.py` 说明为何跳过敏感/`.git`/符号链接、为何按含信封 32 KiB 再截断、为何保留原始换行。

### T13 `search_text` 字面量搜索（S2）

1. **目标与所属切片**：实现大小写敏感字面量搜索、glob/路径过滤、跳过规则、5000 文件上限与 32 KiB 观察截断。
2. **覆盖的 REQ/AC**：REQ-05；AC-05（搜索部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/tools/read.py`、`codeagent_lite/coding/tools/__init__.py`；新建 `tests/test_coding_search_text.py`。
4. **TDD 顺序**：先写 `tests/test_coding_search_text.py::test_search_text_literal_case_sensitive_sorted_line_column`、`::test_search_text_path_glob_and_max_results_truncation`、`::test_search_text_skips_binary_sensitive_git_and_large_files`、`::test_search_text_scans_at_most_5000_files_and_marks_truncated`、`::test_search_text_line_text_500_chars_and_observation_cap`、`::test_search_text_invalid_query_glob_escape_errors`。预期红：处理器缺失或排序/跳过/截断断言失败。最小实现：`search_text` 字面量 UTF-8 子串（不做正则）、按 `path,line,column` 排序、每行 `text` 最多 500 字符、扫描最多 5000 文件、跳过二进制/敏感/`.git`/大于 1 MiB 文件；观察含信封 ≤32 KiB。跑绿：`python -B -m unittest discover -s tests -p "test_coding_search_text.py" -v`。
5. **完成判据**：命令 `OK`；无正则回溯路径；截断标记与错误码稳定。

- **依赖/并行**：依赖 T12（同改 `read.py`）。
- **提交**：`git commit -m "T13 实现 search_text 字面量搜索工具"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/tools/read.py` 说明为何不做正则、为何跳过敏感/二进制/大文件及观察上限原因。

### T14 `git_diff` 只读工具（S2）

1. **目标与所属切片**：实现默认工作区相对 `HEAD` diff、`staged=true`、未跟踪内容 diff、无 HEAD 空树、敏感省略、二进制摘要与固定 git 参数。
2. **覆盖的 REQ/AC**：REQ-08；AC-08。
3. **涉及文件**：新建 `codeagent_lite/coding/diff.py`、`tests/test_coding_git_diff.py`；修改 `codeagent_lite/coding/tools/__init__.py`。
4. **TDD 顺序**：先写 `tests/test_coding_git_diff.py::test_default_diff_contains_staged_unstaged_and_untracked_content`、`::test_staged_only_excludes_untracked_and_path_filter`、`::test_empty_repo_uses_empty_tree`、`::test_sensitive_segments_omitted_and_counted`、`::test_binary_file_is_summary_not_body`、`::test_external_diff_textconv_and_pager_disabled`、`::test_diff_observation_cap_32kib_with_envelope`、`::test_not_repo_git_unavailable_timeout_stable_errors`。预期红：模块/处理器缺失或 diff 内容/参数断言失败。最小实现：固定 `git --no-pager diff --no-color --no-ext-diff --no-textconv` 参数；未跟踪文件生成内容 diff；按文件段解析并省略敏感段、计数 `omitted_sensitive`；二进制只给摘要；`diff` 与含信封序列化 ≤32 KiB；不修改索引/工作区。跑绿：`python -B -m unittest discover -s tests -p "test_coding_git_diff.py" -v`。
5. **完成判据**：命令 `OK`；临时仓库 staged/unstaged/untracked/二进制/敏感/无 HEAD 场景全部符合 AC-08；外部 diff/textconv 配置不被调用；观察 ≤32 KiB。

- **依赖/并行**：依赖 T10、T11；可与 T12、T15 并行。
- **提交**：`git commit -m "T14 实现 git_diff 只读工具"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/diff.py` 说明为何固定 git 参数禁用外部 diff/textconv/pager、为何敏感段整段省略并计数、为何二进制只出摘要、为何不修改索引和工作区。

### T15 上下文装配、字节预算与旧交互丢弃（S2）

1. **目标与所属切片**：实现系统约束/任务/仓库根/沙箱/工具目录/历史/预算的上下文装配；硬约束不截断，最近完整工具交互必须放得下。
2. **覆盖的 REQ/AC**：REQ-04；AC-04（上下文部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/context.py`、`tests/test_coding_context.py`。
4. **TDD 顺序**：先写 `tests/test_coding_context.py::test_hard_constraints_never_truncated_and_present`、`::test_oldest_groups_dropped_but_latest_complete_tool_interaction_kept`、`::test_stops_when_hard_constraints_or_latest_interaction_do_not_fit`、`::test_utf8_byte_measurement_and_stable_serialization`、`::test_last_turn_catalog_is_empty`。预期红：模块缺失或截断/丢弃/停止断言失败。最小实现：`ContextAssembler.build(state)` 返回投影或 `ContextStop`；按 UTF-8 字节与稳定序列化计量；任务、沙箱、系统约束不截断；以完整工具交互组从旧到新丢弃；最近完整交互装不下立即停止；最后一回合工具目录为空。`load_agents_md` 留到 T34。跑绿：`python -B -m unittest discover -s tests -p "test_coding_context.py" -v`。
5. **完成判据**：命令 `OK`；少一字节场景返回停止而非截断硬约束；最新完整工具交互不拆半组。

- **依赖/并行**：依赖 T10；可与 T12、T14 并行。
- **提交**：`git commit -m "T15 实现上下文装配与字节预算停止"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/context.py` 说明为何硬约束不截断、为何最近一次完整工具交互必须可容纳、为何旧交互从旧到新丢弃、`AGENTS.md` 只影响建议不改变策略。

**r3 增补（REQ-22；AC-22；S2）**

- **范围增补**：实现超 32 KiB 工具观察的结构化摘要与脱敏归档：摘要含 `status`/`code`、总字节数、总行数、前 10 行、后 10 行、错误行（大小写不敏感匹配 `error`/`fail`/`exception`/`traceback`，最多 20 行）、`truncated=true`、`archive:{dispatch_id,path,bytes}`，摘要含信封序列化 ≤32 KiB；归档前脱敏环境变量敏感值（变量名含 `KEY`/`TOKEN`/`SECRET`/`PASSWORD` 或前缀 `CODEAGENT_`）与常见 token 形态（`sk-...`、`Bearer ...`、`ghp_...`、`AKIA...`、`-----BEGIN ... PRIVATE KEY-----` 块等）为 `[REDACTED]`，写入 `~/.codeagent-lite/sessions/<session-id>.results/<dispatch_id>.txt`（POSIX 0700/0600）；≤32 KiB 不归档；截断标记注明归档位置与 `dispatch_id`；不新增第七个工具。
- **涉及文件增补**：修改 `codeagent_lite/coding/context.py`、`codeagent_lite/coding/tools/common.py`、`tests/test_coding_context.py`；新建 `tests/test_coding_archive.py`。
- **新增失败测试**：`tests/test_coding_archive.py::test_observation_over_32kib_returns_structured_summary_with_archive_marker`（TEST-22-01）、`::test_archive_file_written_redacted_under_results_with_dispatch_id_name`（TEST-22-02）、`::test_archive_redacts_env_var_values_and_common_token_shapes_before_write`（TEST-22-03）、`::test_summary_has_status_counts_head_tail_error_lines_and_no_secrets`（TEST-22-04）、`::test_archive_permissions_0700_0600_and_registry_still_exactly_six_tools`（TEST-22-05）、`::test_truncation_marker_includes_archive_location_and_dispatch_id`（TEST-22-09）、`::test_observation_at_or_below_32kib_is_not_archived_and_marker_absent`（TEST-22-10）。预期红：仍返回截断原文/未归档/脱敏缺失/标记缺路径或 `dispatch_id`/工具数变化。
- **最小实现增补**：`context.summarize_and_archive(observation, dispatch_id, session_id)` 按 UTF-8 序列化判断阈值；先脱敏再归档并基于脱敏内容生成摘要；归档文件与目录权限；摘要保留原 `status`/`code` 与截断标记；工具层信封与上下文层共用该处理，保证进入上下文与写入会话的观察 ≤32 KiB。
- **完成判据增补**：新增测试全绿；>32 KiB 观察含结构化摘要与归档标记、归档文件存在且脱敏；≤32 KiB 不产生归档；工具目录仍恰为六个；摘要/归档无敏感哨兵。
- **中文注释路径增补**：`coding/context.py` 说明为何超 32 KiB 用摘要而非原文、为何归档前必须脱敏、为何归档位置与 `dispatch_id` 写入标记、为何不新增工具。

### T16 运行时多工具循环、拒绝隔离与内部异常（S2）

1. **目标与所属切片**：运行时按模型顺序串行派发同轮多工具、收集全部观察、处理 `tool_error`/内部异常/回合与工具预算停止。
2. **覆盖的 REQ/AC**：REQ-03、REQ-04；AC-03（多调用/拒绝隔离/tool_error 部分）、AC-04（回合/工具/上下文停止部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/providers.py`、`codeagent_lite/coding/context.py`；新建 `tests/test_coding_runtime_loop.py`。
4. **TDD 顺序**：先写 `tests/test_coding_runtime_loop.py::test_multi_tool_turn_dispatches_serially_and_returns_observations_in_order`、`::test_rejected_call_does_not_block_other_calls_in_same_turn`、`::test_tool_error_observation_returns_to_model_without_failing_task`、`::test_internal_unexpected_exception_fails_with_internal_error_1`、`::test_max_turns_last_turn_empty_catalog_and_tool_request_stops_2`、`::test_max_tool_calls_precheck_stops_2_without_approval`、`::test_context_stop_before_model_and_tool_calls`。预期红：运行时仍单轮/单工具或异常分类错误。最小实现：`MockModel` 支持脚本化多 `ToolRequest`/最终答复；`runtime` 每回合消耗一次模型调用，按顺序调用网关，收集观察回填，任一拒绝不阻断同轮其他调用，`tool_error` 作为观察返回，内部未预期异常映射 `failed/internal_error`（1），预算/上下文停止返回 2。跑绿：`python -B -m unittest discover -s tests -p "test_coding_runtime_loop.py" -v`。
5. **完成判据**：命令 `OK`；多调用顺序与观察顺序一致；`tool_error` 不使任务 `failed`；内部异常退出 1；预算停止前不调用后续模型/工具。

- **依赖/并行**：依赖 T11、T15。
- **提交**：`git commit -m "T16 实现运行时多工具循环与预算停止"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/runtime.py` 说明为何同轮串行逐个过网关、为何任一拒绝不阻断其他调用、为何 `tool_error` 不是终态而内部异常才 `failed`、为何上下文不足在模型/工具前停止。

### T17 CLI 只读 mock 端到端与仓库绑定（S2）

1. **目标与所属切片**：在临时 Git 仓库/子目录用 mock 脚本跑通只读工具任务，验证仓库根注入、只读工具无审批、无 git 提交/远端变化。
2. **覆盖的 REQ/AC**：REQ-02、REQ-03、REQ-05、REQ-08；AC-02、AC-03（端到端部分）、AC-05/08（端到端部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/cli.py`、`codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/output.py`、`codeagent_lite/coding/providers.py`；新建 `tests/test_coding_readonly_e2e.py`。
4. **TDD 顺序**：先写 `tests/test_coding_readonly_e2e.py::test_exec_mock_readonly_json_from_subdir_uses_toplevel_root`、`::test_model_input_contains_root_sandbox_and_six_tool_catalog`、`::test_readonly_task_can_list_read_search_git_diff_without_approval`、`::test_git_log_and_remotes_unchanged_after_mock_task`、`::test_outside_repo_returns_4_before_model_or_tools`。测试通过 patch `coding.cli.build_model` 注入脚本化 `MockModel`（生产 CLI 不增加隐藏选项）。预期红：CLI 未接通运行时/根注入缺失/工具未执行。最小实现：`cli` 非 demo 路径装配配置、仓库根、内存 ledger/gateway/registry/runtime；只读四工具接入；模型输入含仓库根/沙箱/六工具目录；`exec --json` 输出结果。跑绿：`python -B -m unittest discover -s tests -p "test_coding_readonly_e2e.py" -v`。
5. **完成判据**：命令 `OK`；模型输入根为 `git rev-parse --show-toplevel`；`git log` 与远端配置前后不变；仓库外返回 4 且模型/工具调用为 0。

- **依赖/并行**：依赖 T12、T13、T14、T16。
- **提交**：`git commit -m "T17 接通只读 mock 端到端与仓库根绑定"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/cli.py` 说明为何新命令在模型/工具前校验仓库与配置；`coding/runtime.py` 说明只读任务为何不触发审批。

---

## S3 · `apply_patch` + 审批 + 基线 diff 展示

### T18 `apply_patch` 结构校验、虚拟副本与成功写入（S3）

1. **目标与所属切片**：实现结构化 `edits` 更新/新建、顺序虚拟副本应用、全量校验后逐文件原子替换；所有沙箱只写工作区内。
2. **覆盖的 REQ/AC**：REQ-06、REQ-10；AC-06（成功/冲突/零写入/路径敏感部分）、AC-10（写边界部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/tools/patch.py`、`tests/test_coding_patch.py`；修改 `codeagent_lite/coding/tools/__init__.py`。
4. **TDD 顺序**：先写 `tests/test_coding_patch.py::test_patch_updates_and_creates_files_with_correct_content_and_newlines`、`::test_patch_old_text_zero_or_multiple_matches_conflict`、`::test_patch_create_existing_or_missing_parent_conflict_or_invalid`、`::test_patch_multi_edit_uses_previous_virtual_result_and_one_failure_zero_writes`、`::test_patch_rejects_mixed_extra_fields_bounds_delete_rename_chmod_binary`、`::test_patch_rejects_absolute_dotdot_symlink_sensitive_and_git`、`::test_patch_rejects_outside_workspace_even_in_danger_full_access`、`::test_patch_success_visible_in_git_diff`。预期红：模块/处理器缺失或校验/零写入断言失败。最小实现：严格结构校验（1–100 项、文本合计 ≤256 KiB、`old_text` 非空）；内存副本顺序应用；全部校验通过后逐文件原子替换（同目录临时文件+`os.replace`）；路径经 T09 校验且 `danger-full-access` 仍只允许工作区内；不支持删除/重命名/改权限/二进制。跑绿：`python -B -m unittest discover -s tests -p "test_coding_patch.py" -v`。
5. **完成判据**：命令 `OK`；任一项失败零写入；`danger-full-access` 写工作区外仍 `out_of_scope`；敏感文件所有档位拒绝；成功改动可由 `git_diff` 观察。

- **依赖/并行**：依赖 T17、T09、T11；可与 T20 并行（不同文件）。
- **提交**：`git commit -m "T18 实现 apply_patch 校验与成功写入"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/tools/patch.py` 说明为何先全量校验再写、为何按数组顺序在虚拟副本上应用、为何逐文件原子替换、为何 `danger-full-access` 仍不能写工作区外、为何不支持删除/重命名/改权限。

### T19 `apply_patch` 写入失败、超时与不重试语义（S3）

1. **目标与所属切片**：注入 I/O 失败/超时，确保返回 `patch_write_failed`/`timeout`，不自动重试、不回滚，部分生效可用 `git_diff` 核对。
2. **覆盖的 REQ/AC**：REQ-06、REQ-03；AC-06（失败/超时部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/tools/patch.py`；新建 `tests/test_coding_patch_failure.py`。
4. **TDD 顺序**：先写 `tests/test_coding_patch_failure.py::test_io_failure_returns_patch_write_failed_without_retry_or_rollback`、`::test_partial_write_after_failure_visible_via_git_diff`、`::test_patch_timeout_attempts_once_and_returns_timeout`。通过替换模块内原子替换函数注入失败/超时并计数。预期红：异常原文泄漏、自动重试或回滚断言失败。最小实现：写入阶段捕获 I/O 异常映射 `patch_write_failed`，超时映射 `timeout`；只尝试一次，不回滚/不重试；观察安全数据提示用 `git_diff` 核对；不写异常原文。跑绿：`python -B -m unittest discover -s tests -p "test_coding_patch_failure.py" -v`。
5. **完成判据**：命令 `OK`；写入尝试计数为 1；失败后部分生效可由 `git_diff` 观察到；观察不含异常原文。

- **依赖/并行**：依赖 T18。
- **提交**：`git commit -m "T19 实现 apply_patch 写失败不重试语义"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/tools/patch.py` 说明为何写操作超时/不确定不自动重试、不回滚、不切工具，为何必须用 `git_diff` 核对部分生效。

### T20 审批策略、按键语义与会话授权作用域（S3）

1. **目标与所属切片**：实现 `y/a/n/回车/其他键` 解析、审批展示字段、`apply_patch`/`run_command` 会话授权粒度与沙箱切换/恢复失效；只记录选择不记原始输入。
2. **覆盖的 REQ/AC**：REQ-11、REQ-19；AC-11（按键/作用域/失效自动部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/approval.py`、`tests/test_coding_approval.py`。
4. **TDD 顺序**：先写 `tests/test_coding_approval.py::test_key_parsing_y_once_a_session_n_enter_other_deny`、`::test_apply_patch_session_grant_covers_workspace_nonsensitive_only`、`::test_run_command_grant_covers_exact_command_and_args_only`、`::test_grant_cleared_on_sandbox_switch_resume_and_new_session`、`::test_prompt_fields_include_tool_target_impact_sandbox_and_persistence`、`::test_approval_record_stores_choice_only_not_raw_input`。预期红：模块缺失或作用域过宽/记录原始输入断言失败。最小实现：`ApprovalPolicy` 维护本会话授权；按键解析；`ApprovalRequest` 描述工具名/目标/影响范围/沙箱/是否持久化；选择映射 `once/session/deny/unavailable/eof/canceled`，事件只存选择与 scope。跑绿：`python -B -m unittest discover -s tests -p "test_coding_approval.py" -v`。
5. **完成判据**：命令 `OK`；不同 command/args 重新询问；工作区外/敏感 `apply_patch` 不被会话授权覆盖；切换沙箱/resume/新会话后授权清空；无原始按键记录。

- **依赖/并行**：依赖 T17；可与 T18 并行（不同文件）。
- **提交**：`git commit -m "T20 实现审批按键语义与会话授权作用域"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/approval.py` 说明为何按键语义如此、为何 `apply_patch`/`run_command` 作用域不同、为何授权不跨 resume/沙箱切换/新会话、为何只记选择不记原始输入、为何 `--full-auto` 只提升 `ask`。

### T21 审批端口、EOF、不可用与 `blocked` 判定（S3）

1. **目标与所属切片**：把审批接入运行时/网关/CLI：内存流按键、等待不派发第二个请求、EOF `stopped/approval_eof`、一次性非 TTY 拒绝观察 vs `exec` 3、`blocked_after_denial` 成功定义。
2. **覆盖的 REQ/AC**：REQ-11、REQ-12、REQ-03、REQ-04；AC-11（EOF/不可用/blocked 部分）、AC-12（exec 不可用部分）、AC-03（等待串行部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/approval.py`、`codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/gateway.py`、`codeagent_lite/coding/cli.py`、`codeagent_lite/coding/output.py`；新建 `tests/test_coding_approval_runtime.py`。
4. **TDD 顺序**：先写 `tests/test_coding_approval_runtime.py::test_y_executes_once_and_prompt_has_required_fields`、`::test_a_grant_avoids_second_prompt_in_scope_and_reprompts_outside_scope`、`::test_n_enter_invalid_key_return_denial_observation_and_continue`、`::test_eof_during_approval_stops_with_approval_eof_2_without_execute`、`::test_oneshot_non_tty_unavailable_is_denial_observation_not_direct_blocked`、`::test_exec_non_tty_unavailable_returns_blocked_3`、`::test_blocked_after_denial_only_when_no_status_ok_before_final_reply`、`::test_run_command_nonzero_ok_clears_denial_but_tool_error_and_patch_write_failed_do_not`、`::test_waiting_does_not_dispatch_second_call_or_charge_budget`。预期红：审批端口未接入或 blocked 判定错误。最小实现：`ApprovalPort` 接受内存输入流；网关 pending 期间拒绝第二派发；拒绝/无效键作为观察继续同轮其他调用；EOF 拒绝并终止任务 `stopped/approval_eof`（2）；一次性非 TTY 返回拒绝观察，`exec` 非 TTY 直接 `blocked/approval_unavailable`（3）；运行时只把观察 `status=ok` 计为成功工具调用（`run_command` 非零退出码仍 `status=ok` 算成功，`tool_error`/`patch_write_failed` 不算）。跑绿：`python -B -m unittest discover -s tests -p "test_coding_approval_runtime.py" -v`。
5. **完成判据**：命令 `OK`；等待审批不扣预算/不消耗回合/不派发第二个调用；交互会话拒绝后继续；`demo review` 精确 `yes` golden 仍通过。

- **依赖/并行**：依赖 T18、T20。
- **提交**：`git commit -m "T21 接通审批端口与 blocked 判定"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/approval.py`、`coding/runtime.py`、`coding/gateway.py` 说明为何等待期间不得派发第二请求、为何 EOF 终止、为何仅两种情况 `blocked`、为何成功工具调用只认观察 `status=ok` 且非零命令退出码仍算成功。

### T22 `--full-auto` 边界、输出标记与只读保护（S3）

1. **目标与所属切片**：实现仅 `exec` 可用的 `--full-auto`：只在策略允许范围内把 `ask` 提升 `allow`，不改沙箱、不越 `read-only`/敏感/工作区外，不持久化；输出/JSON 显著标记。
2. **覆盖的 REQ/AC**：REQ-12、REQ-10；AC-12（写/只读/标记部分）、AC-10（只读不可覆盖部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/policy.py`、`codeagent_lite/coding/gateway.py`、`codeagent_lite/coding/approval.py`、`codeagent_lite/coding/cli.py`、`codeagent_lite/coding/output.py`；新建 `tests/test_coding_full_auto.py`。
4. **TDD 顺序**：先写 `tests/test_coding_full_auto.py::test_full_auto_promotes_ask_only_within_policy_for_workspace_write_patch`、`::test_full_auto_does_not_change_sandbox_or_override_readonly`、`::test_full_auto_does_not_bypass_sensitive_or_workspace_escape`、`::test_full_auto_not_persisted_and_not_for_oneshot`、`::test_full_auto_marker_in_human_and_json_true`、`::test_full_auto_danger_full_access_keeps_apply_patch_workspace_only`。预期红：`--full-auto` 仍询问、越过只读/敏感或 JSON/human 标记缺失。最小实现：策略只把 `ask` 提升为 `allow`；`read-only` 仍 `deny`；敏感/工作区外 `apply_patch` 仍拒绝；`full_auto` 仅本次 `exec` 运行有效；人读输出含醒目 `full_auto=true`，JSON 布尔 `true`；一次性命令使用返回 4（解析层已覆盖）。命令白名单命令端到端在 T28 验收。跑绿：`python -B -m unittest discover -s tests -p "test_coding_full_auto.py" -v`。
5. **完成判据**：命令 `OK`；`exec --full-auto --sandbox read-only` 仍拒绝写；`--full-auto --sandbox danger-full-access` 标记为 true 且 `apply_patch` 仍只写工作区内；非 `exec` 使用返回 4。

- **依赖/并行**：依赖 T21。
- **提交**：`git commit -m "T22 实现 full-auto 边界与显著输出标记"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/policy.py`、`coding/approval.py` 说明为何 `--full-auto` 只提升 `ask`、不改变沙箱、不越只读/敏感/白名单、不持久化到会话/恢复；为何 `danger-full-access` 仍只解除读与命令路径边界。

### T23 基线采集：状态清单、摘要与按文件内容哈希（S3）

1. **目标与所属切片**：会话开始采集基线状态清单、基线 diff 摘要与按文件内容哈希；不保存完整基线 diff，用哈希做本次会话改动归属。
2. **覆盖的 REQ/AC**：REQ-15、REQ-13（基线数据部分）；AC-15（基线/归属部分）、AC-13（基线字段部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/diff.py`、`tests/test_coding_baseline.py`。
4. **TDD 顺序**：先写 `tests/test_coding_baseline.py::test_baseline_stores_status_summary_and_per_file_content_hashes_only`、`::test_baseline_has_no_full_diff_text_and_omits_sensitive`、`::test_baseline_summary_has_counts_truncated_omitted_sensitive_digest`、`::test_attribution_created_modified_and_modified_on_baseline`、`::test_baseline_dirty_unchanged_file_not_counted_as_session_change`、`::test_sensitive_omitted_and_binary_summary_in_both_sections`。断言基线结构只有状态清单、摘要、`hashes`（路径→内容 SHA-256），无完整基线 diff 字符串；敏感文件不进清单/哈希；新建未跟踪、基线干净后修改、基线已有改动继续修改分别归入 `created`/`modified`/`modified_on_baseline`，基线已有但会话未继续改的文件不算本次改动。预期红：仍保存完整 diff 或归属错误。最小实现：`capture_baseline(root, mode)` 只返回安全摘要/清单/哈希；`attribute_session_changes(baseline, current)` 计算归属并标注“叠加在基线改动上”。跑绿：`python -B -m unittest discover -s tests -p "test_coding_baseline.py" -v`。
5. **完成判据**：命令 `OK`；基线无完整 diff 全文；内容哈希稳定且不依赖 mtime；敏感文件两段均省略；归属符合 AC-15。

- **依赖/并行**：依赖 T17；可与 T18/T20 并行（不同文件）。
- **提交**：`git commit -m "T23 实现基线摘要哈希与改动归属"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/diff.py` 说明为何基线与本次改动必须分离、为何只存状态清单/摘要/内容哈希而不存完整基线 diff、为何敏感段省略、为何同一文件叠加要显式标注。

### T24 最终 diff 捕获、两段展示与 `diff_unavailable`（S3）

1. **目标与所属切片**：任务结束内部只读捕获最终 diff（不审批/不扣工具预算但记账本），分两段展示；捕获失败 `stopped/diff_unavailable`（2）；`--json` 的 `diff.baseline` 不输出全文。
2. **覆盖的 REQ/AC**：REQ-15、REQ-04；AC-15（最终展示/失败/记账部分）、AC-04（内部 diff 不扣预算部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/diff.py`、`codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/output.py`、`codeagent_lite/coding/cli.py`；新建 `tests/test_coding_final_diff.py`。
4. **TDD 顺序**：先写 `tests/test_coding_final_diff.py::test_internal_capture_is_readonly_no_approval_no_tool_charge_but_ledger_event`、`::test_capture_failure_stops_diff_unavailable_2_not_completed`、`::test_final_diff_256kib_truncated_and_sensitive_omitted`、`::test_human_stdout_has_final_message_and_two_diff_sections`、`::test_json_diff_baseline_has_status_summary_hashes_without_full_diff`、`::test_completed_requires_final_reply_and_captured_diff_even_without_writes`。预期红：捕获失败仍 `completed`、内部捕获扣费/审批、JSON baseline 仍含全文。最小实现：`capture_final` 只读采集并记账本事件（无 `dispatch_id`、不扣预算）；输出分“本次会话改动”/“会话开始前已存在的改动”；基线只展示清单/摘要/哈希；最终 diff 256 KiB 截断；失败返回 `stopped/diff_unavailable`。跑绿：`python -B -m unittest discover -s tests -p "test_coding_final_diff.py" -v`。
5. **完成判据**：命令 `OK`；`exec --json` 的 `diff.baseline` 无完整 diff 文本；内部捕获不触发审批/不增加工具预算但账本有内部事件；无写入也捕获最终 diff；捕获失败退出 2 且不报 `completed`。

- **依赖/并行**：依赖 T22、T23。
- **提交**：`git commit -m "T24 实现最终 diff 捕获与两段展示"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/diff.py`、`coding/output.py` 说明为何内部捕获不审批/不扣工具预算但必须记账、为何基线不输出全文、为何捕获失败不得报 `completed`、为何敏感段两段均省略。

**r3 增补（REQ-23、REQ-20；AC-23；S3）**

- **范围增补**：最终 diff 捕获成功后写 `diff_captured`（`trigger=final_capture`、`status`、`files_changed`、`diff_hash`、`truncated`、`omitted_sensitive`）；在 `run_finished` 前执行规则式 Verifier：最终答复匹配固定完成声称（`测试通过`、`测试全部通过`、`已修复`、`tests pass`、`all tests pass`，大小写不敏感）时，以本次 run 最后一次成功 `apply_patch` 的审计 `seq` 为界（无成功 patch 时以 `run_started` 为界），核对边界之后最后一次测试类 `run_command`（7.4 中 `python -m unittest`/`python -m pytest`/`pytest`/`npm test`/`cargo test`/`go test`；`git` 只读子命令不算）`exit_code=0` 且 `timed_out=false`，且最终 diff 已捕获；无声称 `verifier_result=no_claim`、`completed` 语义不变；有声称但缺证据/最后一次测试失败 → `stopped/unverified`（2）并输出缺失证据；证据齐全 → `verified` 正常 `completed`；`diff_captured` 失败仍优先 `stopped/diff_unavailable`；Verifier 不额外调用模型；每次运行写 `verifier_result` 审计事件，`exec --json` 增加 `verifier` 对象。
- **涉及文件增补**：修改 `codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/output.py`、`codeagent_lite/coding/cli.py`、`codeagent_lite/coding/diff.py`、`tests/test_coding_final_diff.py`；新建 `tests/test_coding_verifier.py`。
- **新增失败测试**：`tests/test_coding_verifier.py::test_no_completion_claim_completed_semantics_unchanged`（TEST-23-01）、`::test_claim_with_patch_then_passing_test_and_captured_diff_completes`（TEST-23-02）、`::test_claim_without_run_command_stops_unverified_2_and_lists_missing_evidence`（TEST-23-03）、`::test_claim_with_last_test_failed_stops_unverified_2`（TEST-23-04）、`::test_claim_with_passing_test_before_last_patch_stops_unverified_2`（TEST-23-05）、`::test_claim_with_git_status_exit_zero_is_not_test_evidence`（TEST-23-06）、`::test_claim_patterns_chinese_english_case_insensitive_detected`（TEST-23-07）、`::test_verifier_result_audit_event_recorded_for_no_claim_verified_unverified`（TEST-23-08）、`::test_diff_capture_failure_precedes_verifier_and_stops_diff_unavailable_2`（TEST-23-09）、`::test_verifier_is_rule_based_no_extra_model_call`（TEST-23-10）、`::test_claim_without_patch_requires_passing_test_after_run_start`（TEST-23-11）。预期红：有声称仍直接 `completed`/证据顺序未按 `seq`/非测试命令被当证据/缺 `verifier_result`/额外调用模型。
- **最小实现增补**：运行时按审计事件顺序计算证据边界与最后一次测试结果；判定结果映射终态与退出码（`unverified` 为 `stopped`、2）；输出缺失证据稳定码与可读说明；`verifier_result` 写审计；保持 `diff_unavailable` 优先；不调用模型、不依赖模型自评。
- **完成判据增补**：新增测试全绿；无声称 `completed` 不变；有证据 `completed`；无证据/最后一次失败/顺序错/非测试命令均 `stopped/unverified`（2）且输出列明缺失证据；`verifier_result` 在三种结果下均有安全审计事件；模型调用次数不增加。
- **中文注释路径增补**：`coding/runtime.py` 说明 Verifier 为何规则判定不靠模型自评、为何以最后一次成功 patch 的审计 `seq` 为界、为何只认测试类 `run_command`、为何缺证据判 `unverified`；`coding/output.py` 说明缺失证据输出与 JSON `verifier` 字段。

---

## S4 · `run_command` + 白名单 + 沙箱三档

### T25 命令白名单匹配器与参数侧敏感/`git show` 约束（S4）

1. **目标与所属切片**：实现 7.4 可执行文件+子命令/参数模式白名单、路径参数/敏感段检查、`git rev:path` 堵死与 `git show` 只放行 `--stat/--name-only/--no-patch`。
2. **覆盖的 REQ/AC**：REQ-07、REQ-10、REQ-18；AC-07（白名单正反例部分）、AC-10（命令白名单部分）、AC-18（子进程/命令清单部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/policy.py`、`tests/test_coding_command_policy.py`。
4. **TDD 顺序**：先写 `tests/test_coding_command_policy.py::test_allowed_whitelist_commands_and_argument_patterns`、`::test_rejects_unlisted_commands_npm_run_other_python_m_and_shell_forms`、`::test_rejects_absolute_executable_and_cwd_outside_scope`、`::test_rejects_sensitive_or_outside_path_arguments_case_insensitive`、`::test_git_rev_path_and_sensitive_segments_rejected`、`::test_git_show_requires_stat_name_only_or_no_patch_and_rejects_head_env_patch_leak`、`::test_shell_metachar_single_arg_value_passed_not_interpreted_and_pipeline_structures_rejected`。覆盖 `git show HEAD`（默认输出 patch，必须拒绝）、`git show HEAD:.env`、`git show --stat HEAD:.env`、`git show --ext-diff/--textconv/--output` 拒绝；`git show --stat HEAD`、`--name-only`、`--no-patch` 允许；`git log -p` 拒绝；`npm run`、`python -m` 其他模块、`python -c`、`cmd /c`、绝对可执行路径、`-exec`/`--manifest-path` 越界等拒绝。预期红：匹配器缺失或 `git show HEAD`/`HEAD:.env` 被放行。最小实现：默认拒绝的 argv 匹配器；`command` 不得含路径分隔符/盘符并经 `shutil.which` 解析；参数逐 token 校验；git 参数含 `:` 或敏感段一律拒绝；`git show` 必须带 `--stat`/`--name-only`/`--no-patch` 之一。跑绿：`python -B -m unittest discover -s tests -p "test_coding_command_policy.py" -v`。
5. **完成判据**：命令 `OK`；`git show HEAD` 与 `git show HEAD:.env` 均 `command_not_allowed`；7.4 正例通过、反例拒绝；无项目配置扩展白名单。

- **依赖/并行**：依赖 T24（S3 完成）；可与 T26 之前无并行（T26 依赖本任务）。
- **提交**：`git commit -m "T25 实现命令白名单与 git show 防 patch 泄漏"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/policy.py` 说明为何只匹配可执行名不够、为何参数侧堵死 `git rev:path`/敏感段、为何 `git show` 必须带抑制 patch 的选项（`git show/log` 输出不做敏感过滤）、Windows `.cmd` 残余解释器风险与非 OS 沙箱声明。

### T26 `run_command` 基础执行：argv、cwd、环境清理与截断（S4）

1. **目标与所属切片**：实现无 Shell 的 argv 直传、cwd/路径参数校验、剔除全部 `CODEAGENT_*`、无 stdin、非零退出码正常结果、末尾 32 KiB 截断。
2. **覆盖的 REQ/AC**：REQ-07、REQ-04、REQ-10；AC-07（执行/环境/截断/非零退出码部分）、AC-04（执行扣费部分）、AC-10（命令路径部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/tools/command.py`、`tests/test_coding_run_command.py`；修改 `codeagent_lite/coding/tools/__init__.py`。
4. **TDD 顺序**：先写 `tests/test_coding_run_command.py::test_argv_without_shell_passes_metachar_single_arg_literally`、`::test_nonzero_exit_code_is_status_ok_command_result`、`::test_cwd_defaults_to_repo_root_and_rejects_escape_or_sensitive`、`::test_child_env_has_no_codeagent_vars_case_insensitive`、`::test_no_stdin_available`、`::test_stdout_stderr_tail_32kib_truncation_flags_and_envelope_cap`、`::test_unwhitelisted_command_rejected_before_handler`、`::test_allowed_python_unittest_and_git_readonly_commands_run`。用临时仓库与白名单内 `python -m unittest`/`git status` 等真实命令；临时 PATH 桩验证 `npm test`/`cargo test`/`go test` 的 argv/cwd 传递。预期红：处理器缺失、Shell 解释、环境残留或观察超 32 KiB。最小实现：处理器再次校验白名单；`Popen([resolved,*args], shell=False, stdin=DEVNULL, ...)`；环境过滤 `name.upper().startswith("CODEAGENT_")`；stdout/stderr 独立读取并保留末尾窗口，按字段标记截断，含信封 ≤32 KiB；非零退出码 `status=ok` + `exit_code`；启动失败 `spawn_failed`。跑绿：`python -B -m unittest discover -s tests -p "test_coding_run_command.py" -v`。
5. **完成判据**：命令 `OK`；`; | $()` 作为单个安全参数值原样传递且无 Shell 解释；非零退出码为正常结果；子进程环境无任何 `CODEAGENT_*`；观察含信封 ≤32 KiB 且截断标记正确。

- **依赖/并行**：依赖 T25、T22。
- **提交**：`git commit -m "T26 实现 run_command 基础执行与环境清理"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/tools/command.py` 说明为何 argv 直传不经 Shell、为何剔除全部 `CODEAGENT_*` 环境变量（含模型与博查密钥）、为何不提供 stdin、为何保留末尾窗口并按字段截断、为何非零退出码不是工具失败。

### T27 超时、进程树终止与平台启动适配（S4）

1. **目标与所属切片**：实现超时单次调用、POSIX 进程组与 Windows `taskkill /T /F` 终止进程树、`spawn_failed`、`npm.cmd` 按 plan 3.9 启动适配。
2. **覆盖的 REQ/AC**：REQ-07、REQ-04、REQ-19；AC-07（超时/进程树/平台部分）、AC-04（超时扣费部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/tools/command.py`；新建 `tests/test_coding_run_command_timeout.py`。
4. **TDD 顺序**：先写 `tests/test_coding_run_command_timeout.py::test_timeout_kills_process_tree_and_returns_timeout_once`、`::test_timeout_charges_budget_once_and_does_not_retry`、`::test_spawn_failure_returns_spawn_failed`、`::test_windows_taskkill_command_uses_slash_t_slash_f_slash_pid`、`::test_npm_cmd_shim_resolved_from_path_without_shell_string_concat`。在临时仓库用白名单内 `python -m unittest` 测试模块创建子进程并睡眠，断言超时返回、子进程树终止、调用次数 1；用平台辅助函数断言 Windows 构造 `taskkill /T /F /PID <pid>`；在临时 PATH 放桩可执行文件验证 `.cmd`/脚本按 argv 启动且不拼接 `cmd /c` 字符串。预期红：超时仍阻塞、子进程残留、重试或 Windows 命令构造错误。最小实现：POSIX `start_new_session=True`，超时先 `SIGTERM` 再 `SIGKILL` 进程组；Windows `taskkill /T /F /PID`；`shutil.which` 解析 `npm`→`npm.cmd`，`Popen([resolved,*args], shell=False)`，拒绝 PATH 之外伪造垫片；超时返回 `timeout` 观察、不重试。跑绿：`python -B -m unittest discover -s tests -p "test_coding_run_command_timeout.py" -v`。
5. **完成判据**：命令 `OK`；超时只调用一次且扣费一次；当前平台进程树终止验证通过；Windows 命令构造测试通过；`npm.cmd` 不出现 `cmd /c` 字符串拼接。

- **依赖/并行**：依赖 T26。
- **提交**：`git commit -m "T27 实现命令超时进程树终止与平台启动适配"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/tools/command.py` 说明为何超时只尝试一次并尽力终止进程树、为何 Windows 用 `taskkill /T /F`、为何 `npm.cmd` 按 plan 3.9 启动及残余命令解释器介入不是 OS 沙箱。

### T28 三档沙箱、`--full-auto` 命令端到端与输出验收（S4）

1. **目标与所属切片**：端到端验收三档 × 六工具矩阵、`workspace-write` 根内限制、`danger-full-access` 仅解除读与命令路径边界、`--full-auto` 命令与显著标记、`exec` 非终端拒绝。
2. **覆盖的 REQ/AC**：REQ-10、REQ-12、REQ-07、REQ-18；AC-10（完整）、AC-12（完整）、AC-07（端到端部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/policy.py`、`codeagent_lite/coding/tools/command.py`、`codeagent_lite/coding/cli.py`、`codeagent_lite/coding/output.py`、`codeagent_lite/coding/runtime.py`；新建 `tests/test_coding_sandbox_command.py`。
4. **TDD 顺序**：先写 `tests/test_coding_sandbox_command.py::test_three_by_six_matrix_end_to_end`、`::test_readonly_denies_write_and_command_even_with_approval_or_full_auto`、`::test_workspace_write_blocks_outside_paths_and_symlink_escape`、`::test_danger_full_access_allows_outside_read_and_command_but_rejects_sensitive_and_unlisted`、`::test_apply_patch_remains_workspace_only_in_danger_full_access`、`::test_full_auto_workspace_write_runs_whitelisted_command_and_marks_human_and_json`、`::test_exec_without_full_auto_non_tty_write_or_command_returns_3_approval_unavailable`、`::test_git_show_patch_leak_rejected_end_to_end`。预期红：矩阵/危险档边界/`--full-auto` 命令/标记或 `git show` 泄漏断言失败。最小实现：把白名单与路径/敏感预检接入网关与 `run_command`；`danger-full-access` 只放宽读与命令路径根边界，不解除敏感/白名单/审批/账本，也不允许 `apply_patch` 写工作区外；`--full-auto` 只提升 `ask`；`exec` 无 `--full-auto` 的非终端写/命令返回 `blocked/approval_unavailable`（3）。跑绿：`python -B -m unittest discover -s tests -p "test_coding_sandbox_command.py" -v`。
5. **完成判据**：命令 `OK`；三档矩阵全部符合；`danger-full-access` 可读/命令仓库外路径但仍拒 `.env` 等敏感与非白名单命令；`apply_patch` 在危险档仍只写工作区内；`--full-auto` 人读与 JSON 均标记 `full_auto=true`；`exec` 无 full-auto 写/命令退出 3。

- **依赖/并行**：依赖 T27、T22、T25。
- **提交**：`git commit -m "T28 完成三档沙箱与 full-auto 命令端到端验收"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/policy.py`、`coding/tools/command.py`、`coding/cli.py` 说明为何 `danger-full-access` 只解除读与命令路径边界、为何敏感/白名单/审批仍生效、为何 `apply_patch` 所有档位只写工作区内、为何不是 OS 沙箱。

### T29 Windows 真机验证任务（S4）

1. **目标与所属切片**：在 Windows 真机显式运行集成验证脚本，覆盖 `npm.cmd` 垫片、`taskkill /T /F` 进程树终止与临时仓库 `workspace-write --full-auto` 命令流程。
2. **覆盖的 REQ/AC**：REQ-07、REQ-10；AC-07（Windows 真机部分）、AC-10（平台部分）。
3. **涉及文件**：新建 `integration/verify_windows_runtime.py`、`integration/test_windows_runtime.py`（均不放在 `tests/`，默认测试不发现）。
4. **TDD 顺序**：先写 `integration/test_windows_runtime.py::test_verification_script_reports_pass_on_windows`，断言 `verify_windows_runtime.run()` 返回结构化结果且退出 0；预期红：模块不存在（`ModuleNotFoundError`）。最小实现：`verify_windows_runtime.py` 检查 `os.name=="nt"`，在临时目录创建 `npm.cmd`/临时 Git 仓库，验证 `npm test` 通过 `shutil.which` 解析为 `.cmd` 且按 argv 启动、启动会派生孙进程的测试命令后超时由 `taskkill /T /F` 终止树、`exec --model mock --full-auto --sandbox workspace-write` 命令流程；只创建临时资源并清理。若真机发现 T27 平台分支缺陷，只做最小修正并补默认跨平台单测。跑绿：在 Windows 运行 `python -B -m unittest integration.test_windows_runtime -v`（预期 `OK`），并运行 `python -B integration/verify_windows_runtime.py`（预期退出 0 且打印 PASS 摘要）。
5. **完成判据**：Windows 真机两条命令成功；脚本不进入默认 `tests/` 发现；无跳过用例；临时目录清理干净。

- **依赖/并行**：依赖 T27、T28。
- **提交**：`git commit -m "T29 增加 Windows 真机命令验证任务"`，不 push。
- **中文注释路径（REQ-19）**：若修改 `coding/tools/command.py`，保留/补充中文“为什么”注释；验证脚本说明为何 Windows 分支不能只在 Linux 单测推断。

---

## S5 · 会话持久化 + `resume` + `AGENTS.md`

### T30 会话 JSONL 写入、ID、权限与脱敏（S5）

1. **目标与所属切片**：实现 `~/.codeagent-lite/sessions/<session-id>.jsonl` 创建/追加、时间前缀+随机会话 ID、首行基线摘要/哈希、事件 schema、0700/0600 与敏感信息排除。
2. **覆盖的 REQ/AC**：REQ-13、REQ-15、REQ-19；AC-13（写入/schema/权限/脱敏部分）、AC-15（会话脱敏部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/session.py`、`tests/test_coding_session.py`；修改 `codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/cli.py`、`codeagent_lite/coding/output.py`。
4. **TDD 顺序**：先写 `tests/test_coding_session.py::test_session_id_is_time_prefix_plus_random_safe_suffix_and_rejects_path_chars`、`::test_session_file_header_has_baseline_status_summary_hashes_without_full_diff`、`::test_events_append_only_seq_monotonic_with_structured_arguments_and_tool_result`、`::test_session_records_dispatch_id_model_call_id_but_ledger_view_has_no_raw_arguments`、`::test_session_never_contains_api_key_raw_confirmation_input_or_traceback`、`::test_permissions_0700_0600_on_posix_best_effort_windows`、`::test_runtime_writes_user_assistant_tool_call_tool_result_approval_status_diff_events`。预期红：会话文件未生成/schema 缺字段/敏感信息泄漏/权限不符。最小实现：`SessionStore.create`/`append`/`resolve_id`；会话 ID 以 UTC 时间前缀+随机安全串；临时 HOME 下创建目录/文件；首行 `type=session` 含版本、ID、仓库根、创建时间、模型、沙箱、`baseline_status`、`baseline_diff_summary`、`baseline_hashes`（无完整基线 diff）；后续事件追加不覆盖，`seq` 从 1 递增；`tool_call` 记录 `dispatch_id`/`model_call_id`/结构化 `arguments`，`tool_result` 记录模型可见安全数据，`approval` 只记 `choice`/`scope`；不写 Key/原始确认输入/traceback/请求响应原文；安全账本视图排除原始参数。跑绿：`python -B -m unittest discover -s tests -p "test_coding_session.py" -v`。
5. **完成判据**：命令 `OK`；临时 HOME 生成合法 JSONL；首行含基线清单/摘要/哈希且无完整基线 diff；文件无 API Key/原始确认输入/traceback；POSIX 权限 0700/0600（Windows 尽力而为不失败）。

- **依赖/并行**：依赖 T28（S4 完成）。
- **提交**：`git commit -m "T30 实现会话 JSONL 写入与脱敏"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/session.py` 说明为何追加不覆盖、`seq`/`dispatch_id` 单调、为何不写密钥/原始确认输入/traceback、为何基线只存摘要与哈希不存全文、为何 POSIX 0700/0600 且不自动清理/加密。

**r3 增补（REQ-20、REQ-21；AC-20、AC-21；S5）**

- **范围增补**：会话 JSONL 与审计 JSONL 分离：会话写 `~/.codeagent-lite/sessions/<id>.jsonl`，审计写 `~/.codeagent-lite/audit/<id>.jsonl`，以 `session_id`+`dispatch_id` 关联，互不写入对方内容；两者权限均为 POSIX 0700/0600（Windows 尽力而为）；会话事件持久化副作用回执（语义键、`files_changed`、变更后文件哈希、`dispatch_id`，不含原始参数/文件正文）供 `resume` 恢复；审计文件不写密钥、原始参数、文件正文、确认输入、异常原文；事件类型覆盖 REQ-20 必需分类。
- **涉及文件增补**：修改 `codeagent_lite/coding/session.py`、`tests/test_coding_session.py`；修改 `codeagent_lite/coding/audit.py`（审计文件权限/路径与会话关联）。
- **新增失败测试**：`tests/test_coding_session.py::test_audit_file_separate_from_session_append_only_and_events_cover_required_categories`（TEST-20-01）、`::test_session_persists_receipts_for_resume_without_raw_arguments`（TEST-21-10）。预期红：会话/审计混写、审计缺必需事件分类、回执未持久化或含原始参数、权限不符。
- **最小实现增补**：会话与审计分别创建/追加；会话记录回执事件安全字段；审计事件字段白名单；POSIX 权限设置；不自动清理/加密。
- **完成判据增补**：新增测试全绿；两个文件独立存在且按 `session_id`+`dispatch_id` 可关联；审计事件分类齐全；回执可恢复且会话文件无原始参数/密钥。
- **中文注释路径增补**：`coding/session.py` 说明为何会话与审计分离、为何回执只存哈希与安全字段、为何权限 0700/0600。

### T31 会话加载、损坏检测与四类定位错误（S5）

1. **目标与所属切片**：实现严格逐行解析与 `session_not_found`/`session_corrupt`/`session_repo_mismatch`/非法 ID 返回 4，损坏不截断、不继续追加。
2. **覆盖的 REQ/AC**：REQ-13；AC-13（错误码/损坏部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/session.py`、`codeagent_lite/coding/cli.py`；新建 `tests/test_coding_session_load.py`。
4. **TDD 顺序**：先写 `tests/test_coding_session_load.py::test_non_json_unknown_type_missing_field_bad_seq_are_session_corrupt`、`::test_corrupt_session_is_not_truncated_or_appended`、`::test_invalid_id_missing_session_and_repo_mismatch_return_4_stable_codes`。断言非法 ID（含路径分隔符/`..`）返回 4（`invalid_option_value`），不存在 `session_not_found`，损坏 `session_corrupt`，仓库不匹配 `session_repo_mismatch`；损坏文件字节前后不变。预期红：静默修复/继续追加/错误码不符。最小实现：`SessionStore.load` 逐行严格校验 JSON、`type`、必需字段、类型、`seq` 递增；任何异常映射稳定码且不修改文件；`latest(repo_root)` 按 `created_at` 选同仓库最近。跑绿：`python -B -m unittest discover -s tests -p "test_coding_session_load.py" -v`。
5. **完成判据**：命令 `OK`；损坏会话不追加、不截断；四类定位错误均返回 4 且无 traceback；最近会话按 `created_at` 而非 mtime。

- **依赖/并行**：依赖 T30。
- **提交**：`git commit -m "T31 实现会话加载损坏检测与定位错误"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/session.py` 说明为何损坏即报错不静默修复/不继续追加、为何未决调用只标记取消不自动重放、为何最近会话按 `created_at` 且限同仓库。

### T32 `resume` 定位、加载后配置校验与覆盖（S5）

1. **目标与所属切片**：实现 `resume [SESSION_ID]` 定位（无 ID 按 `created_at` 同仓库最近）、同仓库根校验、`--sandbox`/`--model` 覆盖、`resume --model live` 缺变量在加载会话后返回 1 且不损坏会话。
2. **覆盖的 REQ/AC**：REQ-13、REQ-02、REQ-09；AC-13（resume 定位/覆盖部分）、AC-02（仓库绑定部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/cli.py`、`codeagent_lite/coding/session.py`、`codeagent_lite/coding/config.py`；新建 `tests/test_coding_resume.py`。
4. **TDD 顺序**：先写 `tests/test_coding_resume.py::test_resume_without_id_selects_latest_created_at_for_same_repo`、`::test_resume_rejects_foreign_repo_and_missing_or_invalid_id`、`::test_resume_can_override_sandbox_and_model`、`::test_resume_live_missing_env_returns_1_after_loading_without_corrupting_session`、`::test_resume_with_new_task_or_non_tty_returns_4`、`::test_resume_does_not_recollect_baseline`。断言 `resume --model live` 缺变量时先成功加载会话，再返回 1 `invalid_config`，文件字节不变；非 TTY 返回 4 `tty_required`；带新任务返回 4；覆盖沙箱/模型写入新状态。预期红：配置校验早于加载导致会话不可区分/文件被改/选错最近会话。最小实现：`resume` 参数解析与定位；先加载并校验会话，再按覆盖后的模型配置校验；不改写历史事件；新状态追加；同仓库根校验。跑绿：`python -B -m unittest discover -s tests -p "test_coding_resume.py" -v`。
5. **完成判据**：命令 `OK`；最近会话按 `created_at`；跨仓库返回 4 `session_repo_mismatch`；`resume --model live` 缺变量返回 1 且会话文件哈希不变；`resume` 不重采基线。

- **依赖/并行**：依赖 T31。
- **提交**：`git commit -m "T32 实现 resume 定位覆盖与加载后配置校验"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/cli.py`、`coding/session.py` 说明为何 resume 先加载再校验 live 配置且不损坏会话、为何必须同仓库根、为何沿用会话头基线不重采。

### T33 `resume` 恢复历史、账本、`dispatch_id` 与不重放（S5）

1. **目标与所属切片**：恢复历史/基线/账本；`dispatch_id` 从最大事件续增；未决调用标记取消不重放；本会话授权不恢复；恢复后进入交互循环继续同会话。
2. **覆盖的 REQ/AC**：REQ-13、REQ-11、REQ-03；AC-13（恢复语义部分）、AC-11（resume 授权失效部分）、AC-03（恢复不重放部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/cli.py`、`codeagent_lite/coding/session.py`、`codeagent_lite/coding/ledger.py`、`codeagent_lite/coding/approval.py`；新建 `tests/test_coding_resume_restore.py`。
4. **TDD 顺序**：先写 `tests/test_coding_resume_restore.py::test_resume_restores_history_baseline_and_ledger_without_replaying_tools`、`::test_dispatch_id_continues_after_max_event_and_is_not_reused`、`::test_pending_tool_call_without_terminal_result_marked_canceled_not_executed`、`::test_session_grants_do_not_survive_resume_and_sandbox_switch_clears`、`::test_resume_enters_interactive_loop_and_next_task_uses_same_session`、`::test_resume_does_not_rerun_baseline_capture_and_ledger_view_is_safe`。用计数处理器断言恢复期间执行次数为 0；待审批调用无终态结果标记取消；新任务 dispatch_id 大于历史最大值；授权检查不命中。预期红：历史工具被重放、dispatch_id 复用、授权残留或未进入交互循环。最小实现：`SessionStore.load` 返回历史/基线/最大 `dispatch_id`/未决调用；运行时重建上下文与账本，标记未决调用取消；`Ledger.restore` 续增 ID；审批授权清空；交互循环继续同一会话（内存输入流测试）。跑绿：`python -B -m unittest discover -s tests -p "test_coding_resume_restore.py" -v`。
5. **完成判据**：命令 `OK`；恢复历史工具执行次数 0；新 `dispatch_id` 不复用；待审批调用取消不自动执行；授权不恢复；交互 EOF 退出 0；安全账本视图无原始参数。

- **依赖/并行**：依赖 T32。
- **提交**：`git commit -m "T33 实现 resume 恢复语义与不重放"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/session.py`、`coding/ledger.py`、`coding/runtime.py`、`coding/approval.py` 说明为何恢复不重放历史工具、为何未决调用只标记取消、为何 `dispatch_id` 从最大事件续增不得复用、为何授权不跨 resume/沙箱切换。

**r3 增补（REQ-20、REQ-21；AC-20、AC-21；S5）**

- **范围增补**：`resume` 读取审计文件并续接哈希链（`prev_hash` 取上一条 `event_hash`，`seq` 续增），写 `resumed` 事件；对审计中“有 `tool_executing` 无 `tool_finished`”的 `dispatch_id` 标记结果未知（`resumed.unknown_dispatch_ids` 与会话/账本安全标记），不自动重放、不调用处理器；恢复副作用回执表，同会话同语义键 `apply_patch` 命中已有回执不执行，语义键含 `session_id` 不跨会话；审计文件缺失/损坏按 fail-closed 处理写/命令（`audit_unavailable`）并不自动修复。
- **涉及文件增补**：修改 `codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/session.py`、`codeagent_lite/coding/ledger.py`、`codeagent_lite/coding/audit.py`、`tests/test_coding_resume_restore.py`。
- **新增失败测试**：`tests/test_coding_resume_restore.py::test_crash_between_executing_and_finished_marks_unknown_on_resume_without_replay`（TEST-20-08）、`::test_receipt_table_restored_on_resume_same_session_only`（TEST-21-08）。预期红：恢复后重放未知调用/未标记未知/回执未恢复或跨会话误命中/审计链断裂。
- **最小实现增补**：`SessionStore.load` 返回历史/基线/最大 `dispatch_id`/未决调用/回执；`AuditWriter` 以已有尾哈希续写；`resumed` 事件列 `unknown_dispatch_ids`；未决 executing 调用只标记未知不执行；回执按 `session_id` 隔离恢复。
- **完成判据增补**：新增测试全绿；恢复期间处理器调用 0 次；未知 `dispatch_id` 被标记且不重放；同会话回执命中、不同会话不命中；审计链续接可通过 `--verify`。
- **中文注释路径增补**：`coding/runtime.py`、`coding/audit.py`、`coding/session.py` 说明为何未知结果只标记不重放、为何审计链续接、为何回执不跨会话。

### T34 `AGENTS.md` 加载与上下文隔离（S5）

1. **目标与所属切片**：新会话与 `resume` 自动读取仓库根 `AGENTS.md`（普通 UTF-8、≤32 KiB 截断、缺失/非法忽略并安全诊断），只进上下文不改变策略；会话中不重读。
2. **覆盖的 REQ/AC**：REQ-14；AC-14。
3. **涉及文件**：修改 `codeagent_lite/coding/context.py`、`codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/cli.py`、`codeagent_lite/coding/session.py`；新建 `tests/test_coding_agents_md.py`。
4. **TDD 顺序**：先写 `tests/test_coding_agents_md.py::test_root_agents_md_loaded_marked_and_included_in_model_input`、`::test_subdirectory_agents_md_not_loaded_and_missing_ok`、`::test_agents_md_over_32kib_truncated_marked`、`::test_invalid_utf8_or_unreadable_ignored_with_safe_diagnostic`、`::test_agents_md_cannot_override_sandbox_sensitive_or_command_policy`、`::test_agents_md_not_reread_within_session_but_reread_on_resume`、`::test_agents_md_symlink_outside_repo_not_followed`。预期红：未加载/加载子目录/无截断/每回合重读/越权策略被覆盖。最小实现：`load_agents_md(root)` 只读仓库根普通文件（不跟随越界符号链接），≤32 KiB 截断标记；非法 UTF-8/不可读返回安全诊断不失败；上下文以“项目指令（不可覆盖系统/策略）”分隔；会话开始读取一次并记录，会话中不重读，`resume` 重新读取；策略判定不读取该内容。跑绿：`python -B -m unittest discover -s tests -p "test_coding_agents_md.py" -v`。
5. **完成判据**：命令 `OK`；标记进入 mock 模型输入；子目录不加载；超 32 KiB 截断；越权指令仍被策略拒绝；会话中修改不重读而 resume 重读。

- **依赖/并行**：依赖 T33。
- **提交**：`git commit -m "T34 实现 AGENTS.md 加载与策略隔离"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/context.py` 说明为何只读根 `AGENTS.md`、为何截断 32 KiB、为何会话中不重读、为何它只影响模型建议不改变策略。

---

## S6 · 真实模型流式接入 + 交互终端

### T35 流式 SSE 解析与多工具调用按 index 累积（S6）

1. **目标与所属切片**：实现纯函数流式解析：`delta.tool_calls[].index` 累积 `id`/`name`/`arguments`，完整 JSON 对象后才形成 `ToolRequest`；非法协议/截断为 `invalid_decision`。
2. **覆盖的 REQ/AC**：REQ-09；AC-09（流式解析部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/providers.py`；新建 `tests/test_coding_stream_parser.py`。
4. **TDD 顺序**：先写 `tests/test_coding_stream_parser.py::test_sse_parser_accumulates_multiple_tool_calls_by_index_with_split_arguments`、`::test_tool_arguments_fully_parsed_json_object_before_tool_request`、`::test_missing_index_name_truncated_json_bad_protocol_invalid_decision`、`::test_done_or_valid_finish_required_and_content_tool_conflict_rejected`、`::test_no_tool_calls_requires_nonempty_final_content`、`::test_duplicate_json_keys_and_non_object_arguments_invalid_decision`。预期红：解析函数缺失或分片/截断/冲突断言失败。最小实现：`parse_stream(events)` 按 `data:` 行解析 SSE、`[DONE]` 结束；按 index 建槽，`id`/`name` 取首个非空值、后续改名/缺失报错，`arguments` 拼接；回合末每个槽完整解析为无重复键 JSON 对象；多个槽按 index 升序形成 `ToolRequest`；无工具调用要求非空最终答复；任何截断/非法结构抛 `invalid_decision`，不把部分参数交给网关。跑绿：`python -B -m unittest discover -s tests -p "test_coding_stream_parser.py" -v`。
5. **完成判据**：命令 `OK`；多工具分片正确累积；截断 JSON 不产生 `ToolRequest`；所有非法协议分类为 `invalid_decision`。

- **依赖/并行**：依赖 T34（S5 完成）。
- **提交**：`git commit -m "T35 实现流式 SSE 解析与多工具累积"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/providers.py` 说明为何按 index 累积、为何参数 JSON 完整才入网关、为何截断/非法协议是 `invalid_decision`、为何不把部分参数交给运行时。

### T36 LiveModel 流式 HTTP 接入、失败分类与密钥脱敏（S6）

1. **目标与所属切片**：用 `httpx` 实现 OpenAI 兼容流式 Chat Completions（`stream:true`、六工具目录），注入 `MockTransport` 离线测试；超时/HTTP/截断分类、不重试/不重定向/不回退 mock、密钥不泄漏。
2. **覆盖的 REQ/AC**：REQ-09、REQ-15、REQ-04；AC-09（自动假传输部分）、AC-15（密钥脱敏部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/providers.py`、`codeagent_lite/coding/config.py`、`codeagent_lite/coding/cli.py`、`codeagent_lite/coding/output.py`；新建 `tests/test_coding_live_provider.py`。
4. **TDD 顺序**：先写 `tests/test_coding_live_provider.py::test_live_request_has_stream_true_six_tools_and_messages`、`::test_mock_transport_streams_multiple_tool_calls_by_index_to_gateway_after_complete_json`、`::test_timeout_http_error_truncated_stream_classified_without_retry_redirect_or_mock_fallback`、`::test_api_key_never_in_output_session_log_or_error`、`::test_url_validation_https_remote_or_http_loopback_only`、`::test_call_0_reused_across_turns_is_new_dispatch`、`::test_live_missing_env_returns_1_names_only_no_session`。用 `httpx.MockTransport` 构造 SSE 分片/500/302/截断流/超时；断言传输调用 1 次、不跟随重定向、不回退 mock、错误不含响应正文或 Key。预期红：`coding.providers.LiveModel` 缺失或非流式/重试/泄漏断言失败。最小实现：`coding.providers.LiveModel`（002 流式，区别于根 `codeagent_lite.providers.LiveModel`）使用 `httpx.Client(follow_redirects=False, transport=...)` 与 `stream=True`；请求带 `stream:true` 与六工具 `tools`；调用 T35 解析；超时/连接/非 200/流中断→`model_error`，协议/JSON/截断→`invalid_decision`；不自动重试/重定向/切换/回退；URL 校验沿用 HTTPS 或 loopback HTTP 规则；`call_id` 只作 `model_call_id`。跑绿：`python -B -m unittest discover -s tests -p "test_coding_live_provider.py" -v`。
5. **完成判据**：命令 `OK`；假传输下 `stream=true`、六工具、多 tool_calls 按 index 累积且完整 JSON 后才进网关；超时/HTTP/截断分别 `model_error`/`invalid_decision`；无重试/重定向/mock 回退；密钥不出现在输出/会话/错误/日志。

- **依赖/并行**：依赖 T35、T34。
- **提交**：`git commit -m "T36 实现 LiveModel 流式接入与失败分类"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/providers.py` 说明为何不自动重试/重定向/回退 mock、为何错误不泄漏响应正文/密钥、为何流式参数完整才交给网关。

### T37 交互终端、审批提示、Ctrl-C/EOF 与输出分流（S6）

1. **目标与所属切片**：实现 TTY 交互提示（`rich`/`prompt_toolkit` 仅 TTY 非 JSON 惰性导入）、审批 y/a/n 展示、提示符 Ctrl-C 不退出/EOF 退出 0、任务中 Ctrl-C 取消回提示符、一次性/`exec` 中断 130、stdout/stderr 分流。
2. **覆盖的 REQ/AC**：REQ-15、REQ-11、REQ-01、REQ-19；AC-15（Ctrl-C/输出/脱敏部分）、AC-11（真实终端自动模拟部分）、AC-01（交互提示部分）。
3. **涉及文件**：新建 `codeagent_lite/coding/terminal.py`、`tests/test_coding_terminal.py`；修改 `codeagent_lite/coding/approval.py`、`codeagent_lite/coding/runtime.py`、`codeagent_lite/coding/output.py`、`codeagent_lite/coding/cli.py`。
4. **TDD 顺序**：先写 `tests/test_coding_terminal.py::test_prompt_ctrl_c_does_not_exit_and_eof_exits_0`、`::test_task_ctrl_c_cancels_current_task_returns_to_prompt_and_session_continues`、`::test_oneshot_and_exec_interrupt_return_130_interrupted_without_further_tools`、`::test_interactive_approval_prompt_shows_y_a_n_target_scope_sandbox_and_persistence`、`::test_non_tty_exec_and_json_do_not_import_rich_or_prompt_toolkit`、`::test_human_output_routes_final_and_diff_to_stdout_progress_approval_diagnostics_to_stderr`、`::test_terminal_import_failure_degrades_to_plain_text_without_changing_status`、`::test_sigint_during_approval_cancels_without_execute`。用内存输入流注入 KeyboardInterrupt/EOFError；用导入钩子断言非 TTY/JSON 路径不加载第三方。预期红：Ctrl-C 退出会话、EOF 非 0、提示缺字段、非 TTY 导入第三方或输出分流错误。最小实现：`terminal.py` 只在交互 TTY 分支函数内导入 `rich`/`prompt_toolkit`，降级纯文本；`InteractiveInput` 支持内存流注入；提示符 Ctrl-C 忽略/清行不退出，EOF 退出 0；任务中 Ctrl-C 取消当前任务、标记取消、不执行后续工具、回提示符；一次性/`exec` 中断终态 `interrupted`（130）；最终答复/diff 写 stdout，进度/审批/诊断写 stderr；`--json` 仅单 JSON 对象。跑绿：`python -B -m unittest discover -s tests -p "test_coding_terminal.py" -v`。
5. **完成判据**：命令 `OK`；非 TTY/JSON 导入钩子断言无 `rich`/`prompt_toolkit`；交互模拟 Ctrl-C/EOF 行为符合；一次性/`exec` 中断 130；人工真实终端按下方步骤核对（不替代自动测试）：临时 Git 仓库运行 `python -m codeagent_lite` 出现提示，提示符 Ctrl-C 不退出、EOF 退出 0；任务中 Ctrl-C 回提示符；新命令审批显示 y/a/n；`demo review` 仍显示旧提示并只认精确 `yes`。

- **依赖/并行**：依赖 T36、T33。
- **提交**：`git commit -m "T37 实现交互终端审批提示与 Ctrl-C/EOF 行为"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/terminal.py` 说明为何非 TTY/`--json` 完全不加载交互库、为何审批逻辑不依赖终端库、为何终端导入失败只降级展示不改状态；`coding/runtime.py` 说明交互取消与一次性中断的差异。

---

## S7 · 评测集（10–20 个迷你仓库任务）+ 打包分发（pipx）

### T38 迷你仓库离线评测集（S7）

1. **目标与所属切片**：在 `integration/` 提供 10–20 个临时迷你 Git 仓库任务与离线脚本化 mock runner，覆盖主要场景并校验退出码/状态/账本/diff 分档。
2. **覆盖的 REQ/AC**：REQ-18、REQ-03、REQ-04、REQ-06、REQ-07、REQ-11、REQ-12、REQ-13、REQ-14、REQ-15；AC-18（离线清单支撑）及各功能回归。
3. **涉及文件**：新建 `integration/eval_suite.py`、`integration/test_eval_suite.py`（默认测试不发现）。
4. **TDD 顺序**：先写 `integration/test_eval_suite.py::test_suite_has_10_to_20_cases_and_all_pass_offline`，导入 `integration.eval_suite.CASES`/`run_all`；预期红：模块不存在（`ModuleNotFoundError`）。最小实现：`eval_suite.py` 用临时目录程序化创建 12–16 个迷你仓库任务，至少覆盖只读排查、修复失败测试、多文件补丁、拒绝危险操作、拒绝审批、resume、预算/上下文停止、敏感文件、`--full-auto`、`--json`、基线归属、AGENTS.md；默认脚本化 mock、离线无密钥；逐例断言退出码/状态/账本安全视图/diff 分段。跑绿：`python -B integration/eval_suite.py`（预期退出 0 并打印每例 PASS 与总数）与 `python -B -m unittest integration.test_eval_suite -v`（预期 `OK`）。
5. **完成判据**：两条命令成功；用例数在 10–20；不联网/无密钥/零费用；不修改真实仓库；默认 `tests/` 发现不到该套件。

- **依赖/并行**：依赖 T37（S1–S6 全部功能）；可与 T39、T40、T42 并行（不同文件）。
- **提交**：`git commit -m "T38 增加离线迷你仓库评测集"`，不 push。
- **中文注释路径（REQ-19）**：评测脚本说明每个场景验证的“为什么”边界；不改变生产代码注释要求。

### T39 安装验收扩展：`codeagent`/旧入口、依赖下限与离线 wheel（S7）

1. **目标与所属切片**：扩展 `integration/install_cli.py` 与 `integration/test_install_cli.py`，在临时虚拟环境安装 wheel 并验证 `codeagent`/`codeagent-lite` 入口、`requires-python`、依赖集合与下限、`coding` 包内容；保留 pipx/离线分发说明所需验收。
2. **覆盖的 REQ/AC**：REQ-17、REQ-16、REQ-18；AC-17、AC-16（安装后入口）、AC-18（依赖清单）。
3. **涉及文件**：修改 `integration/install_cli.py`、`integration/test_install_cli.py`。
4. **TDD 顺序**：先改 `integration/test_install_cli.py::test_wheel_accepts_coding_package_and_lower_bound_dependencies`、`::test_install_creates_codeagent_and_legacy_scripts_and_runs_mock_json`、`::test_rejects_extra_or_locked_dependencies`；预期红：旧 `validate_wheel` 拒绝 `codeagent_lite/coding/` 或 `Requires-Dist`，旧 `install` 只查旧脚本。最小实现：`validate_wheel` 递归允许 `codeagent_lite/coding/` 及子包 `.py`，校验 `Requires-Dist` 恰为 `httpx>=0.27`/`rich>=13.7`/`prompt_toolkit>=3.0.43` 且无锁版本/其他依赖；`build` 递归复制 `coding` 包；`install` 检查两个脚本；`verify` 运行 `codeagent demo`、`codeagent --help`、`codeagent exec --model mock --json`（临时 Git 仓库）与旧 `codeagent-lite` 一致性；离线 `--no-deps` 安装仍能跑 mock/help/demo（不导入第三方）。跑绿：`python -B integration/install_cli.py`（预期 `RESULT PASS` 并生成/替换 wheel）、`python -B -S -m unittest -v integration.test_install_cli`（预期 `OK`）。
5. **完成判据**：两条命令成功；wheel 包含 `coding` 包；metadata 依赖集合/下限正确；临时 venv 中 `codeagent` 与 `codeagent-lite` 均可运行；默认测试不发现安装验收。

- **依赖/并行**：依赖 T37；可与 T38、T40、T42 并行。
- **提交**：`git commit -m "T39 扩展安装验收到 002 入口与依赖下限"`，不 push。
- **中文注释路径（REQ-19）**：安装脚本注释说明为何只校验允许依赖下限、为何默认测试不执行安装/构建。

### T40 静态非目标审计、子进程/依赖清单与 REQ-19 人工抽查清单（S7）

1. **目标与所属切片**：增加默认静态审计测试，证明无搜索工具/MCP/子 Agent/自动 commit-push 等非目标；提供人工抽查清单覆盖 AC-19 与文档安全声明。
2. **覆盖的 REQ/AC**：REQ-18、REQ-19、REQ-17；AC-18、AC-19（人工抽查支撑）、AC-17（依赖清单复核）。
3. **涉及文件**：新建 `tests/test_coding_non_goals.py`、`integration/review_checklist.md`。
4. **TDD 顺序**：先写 `tests/test_coding_non_goals.py::test_tool_registry_and_cli_have_no_non_goal_entries`、`::test_dependencies_and_subprocess_call_sites_are_allowlisted`、`::test_new_command_has_no_git_commit_push_or_search`、`::test_req19_comment_paths_are_listed_and_present`。断言六工具无 `web_search`；新命令表无 MCP/子 Agent/IDE/云端/多模型入口；运行时依赖子集为允许三项；子进程调用点仅在 `workspace.py`/`diff.py`/`tools/command.py`；新命令无 `git commit`/`push`/搜索服务调用。预期红：审计断言发现越界入口/调用点/依赖或注释路径缺失。最小实现：静态审计测试（读源码/`pyproject.toml`/工具目录常量，不导入第三方）；`integration/review_checklist.md` 列出 REQ-19 全部关键路径与逐项人工核对栏（网关顺序、拒绝不扣费、dispatch 幂等/恢复不重放、预检在审批前、写超时不重试、路径/符号链接、敏感文件、命令白名单、`git show` 防泄漏、审批作用域、`--full-auto`、会话恢复、流式多工具、基线脱敏、子进程环境清理、非 OS 沙箱声明）。跑绿：`python -B -m unittest discover -s tests -p "test_coding_non_goals.py" -v`。
5. **完成判据**：命令 `OK`；审计清单通过；人工按 `integration/review_checklist.md` 抽查关键路径中文“为什么”注释与实现一致，记录结论（人工验收不等同自动化）。

- **依赖/并行**：依赖 T37；可与 T38、T39、T42 并行。
- **提交**：`git commit -m "T40 增加静态非目标审计与注释抽查清单"`，不 push。
- **中文注释路径（REQ-19）**：本任务不新增生产代码；核对 `gateway/ledger/approval/session/providers/context/diff/workspace/policy/tools/patch/tools/command/terminal/cli/demo_cli` 全部注释路径。

### T41 文档同步：新命令、分发、留存与非 OS 沙箱声明（S7）

1. **目标与所属切片**：同步 README/README.zh-CN/AGENTS 中 002 命令、pipx/安装、会话留存、依赖下限与“策略边界不是 OS 沙箱”声明；迁移旧文档命令断言。
2. **覆盖的 REQ/AC**：REQ-16、REQ-17、REQ-10、REQ-13、REQ-18；AC-16（文档入口）、AC-10（人工文档声明）、AC-13（留存事实文档）、AC-17（依赖文档）、AC-18（人工清单）。
3. **涉及文件**：修改 `README.md`、`README.zh-CN.md`、`AGENTS.md`、`tests/test_cli.py`（仅迁移 `Offline.test_documented_commands` 中旧测试命令断言，保留 001 demo 行与冻结 golden）；新建 `tests/test_coding_docs.py`。
4. **TDD 顺序**：先写 `tests/test_coding_docs.py::test_readmes_document_new_commands_pipx_retention_and_non_os_sandbox`、`::test_docs_include_allowed_dependency_floors_and_test_command`、`::test_legacy_entrypoints_marked_and_demo_golden_still_documented`；预期红：文档仍写零第三方/无新命令/未写留存与非 OS 沙箱。最小实现：更新中英文 README 与 AGENTS 命令说明（保留 `python -B -S -m codeagent_lite demo` 说明，新增 002 默认测试命令与 pipx/`codeagent` 入口）；明确“策略边界，不是操作系统级沙箱/不提供隔离”；写明会话不自动清理、不加密、POSIX 0700/0600；列出允许依赖下限；迁移旧 `test_documented_commands` 到 002 命令，不改 demo golden。跑绿：`python -B -m unittest discover -s tests -p "test_coding_docs.py" -v` 与 `... -p "test_cli.py" -v`。
5. **完成判据**：命令 `OK`；文档无“隔离/安全沙箱/无法逃逸”等不实承诺；旧入口与新入口说明一致；默认测试命令可复制执行；留存事实写明。

- **依赖/并行**：依赖 T39、T40。
- **提交**：`git commit -m "T41 同步 002 文档与分发留存声明"`，不 push。
- **中文注释路径（REQ-19）**：无生产代码；文档声明须与 `policy.py`/`tools/command.py` 注释一致。

### T42 真实流式模型集成脚本（S7）

1. **目标与所属切片**：在 `integration/` 提供可选真实模型流式脚本，独立于默认测试；缺环境变量时安全返回 1 且只列缺失变量名。
2. **覆盖的 REQ/AC**：REQ-09、REQ-15；AC-09（真实服务人工/集成部分）、AC-15（脱敏部分）。
3. **涉及文件**：新建 `integration/live_streaming_model.py`、`integration/test_live_streaming_model.py`（默认测试不发现）。
4. **TDD 顺序**：先写 `integration/test_live_streaming_model.py::test_missing_env_returns_1_names_only_without_network`，导入脚本入口并清空 `CODEAGENT_LITE_MODEL_*`，断言退出 1、stderr 只含缺失变量名、无 Key 值、无网络；预期红：模块不存在（`ModuleNotFoundError`）。最小实现：脚本读取三个环境变量并复用 002 配置校验；缺变量返回 1 且只列名称；有变量时显式请求真实流式接口做一次只读工具调用/最终答复验证，不自动重试/重定向/回退 mock，输出不含 Key/请求响应正文。跑绿：`python -B -m unittest integration.test_live_streaming_model -v`（预期 `OK`，离线）；真实服务运行 `python -B integration/live_streaming_model.py`（仅人工/CI 显式有密钥时，预期退出 0 或明确 `model_error`，不得回退 mock）。
5. **完成判据**：离线测试 `OK`；默认 `tests/` 不发现；真实运行仅人工/独立脚本，不纳入默认测试与零费用保证。

- **依赖/并行**：依赖 T36、T37；可与 T38、T39、T40 并行。
- **提交**：`git commit -m "T42 增加真实流式模型集成脚本"`，不 push。
- **中文注释路径（REQ-19）**：脚本注释说明为何真实服务验证不得进入默认测试、为何失败不回退 mock/不重试/不泄漏密钥与响应正文。

### T43 审计查询命令 `codeagent audit`（S7）

1. **目标与所属切片**：实现 `codeagent audit <session-id> [--json] [--verify] [--result <dispatch_id> [--page N]]`，输出审计事件流、校验哈希链、分页取回归档结果；不要求 Git 仓库、不读模型密钥、不创建会话/审计文件、不调用模型/工具。
2. **覆盖的 REQ/AC**：REQ-20（查询/`--verify`）、REQ-22（`--result` 分页）；AC-20（查询部分）、AC-22（分页取回部分）。
3. **涉及文件**：修改 `codeagent_lite/coding/cli.py`、`codeagent_lite/coding/audit.py`、`codeagent_lite/coding/output.py`、`codeagent_lite/coding/errors.py`；新建 `tests/test_coding_audit_cli.py`。
4. **TDD 顺序**：先写 `tests/test_coding_audit_cli.py::test_audit_query_stream_json_verify_and_no_repo_or_model_key`（TEST-20-10）、`::test_audit_verify_cli_returns_1_and_points_broken_seq_on_tamper`（TEST-20-11）、`::test_audit_result_paginates_each_page_at_most_32kib_and_utf8_safe`（TEST-22-06）、`::test_audit_result_json_reports_page_total_pages_bytes_and_out_of_range`（TEST-22-07）、`::test_audit_result_missing_archive_or_dispatch_returns_stable_code`（TEST-22-08）。预期红：`audit` 子命令缺失、退出码/分页/JSON 字段/断裂 `seq` 断言失败。最小实现：`cli` 识别 `audit` 子命令与 `-h/--help`；默认输出事件流，`--json` 输出单对象；`--verify` 重算链，合法 0、断裂或损坏 1 并指出首个断裂 `seq`；`--result` 按 UTF-8 字节分页（每页内容 ≤32 KiB、不拆多字节字符），JSON 含 `page`/`total_pages`/`total_bytes`/`content`，越界页为空内容退出 0，缺失归档 4 `audit_result_not_found`；`--verify` 与 `--result` 互斥、`--page` 必须配合 `--result`、非正整数返回 4；审计文件缺失 4 `audit_not_found`；不读 Git 仓库与模型密钥。跑绿：`python -B -m unittest discover -s tests -p "test_coding_audit_cli.py" -v`。
5. **完成判据**：命令 `OK`；审计查询不要求 Git 仓库/模型密钥、不创建会话；事件流与 `--json` 单对象正确；篡改中间行 `--verify` 退出 1 并指出断裂 `seq`；分页每页 ≤32 KiB、UTF-8 安全、越界/缺失行为符合 REQ-22；`audit -h` 退出 0；无 traceback。

- **依赖/并行**：依赖 T37（S6 完成）、T08/T11/T15/T33（审计、归档、恢复）；可与 T38、T40、T42 并行（不同文件）；不改动 S1 行为。
- **提交**：`git commit -m "T43 实现审计查询命令与归档分页"`，不 push。
- **中文注释路径（REQ-19）**：`codeagent_lite/coding/audit.py`、`coding/cli.py` 说明为何 `--verify` 只读不修复、为何断裂指出 `seq`、为何分页按 UTF-8 字符边界切分、为何 `audit` 不要求 Git/模型密钥、为何不新增工具。

---

## AC → 任务覆盖表（自查）

| AC | REQ | 覆盖任务 | 覆盖说明 |
| --- | --- | --- | --- |
| AC-01 | REQ-01 | T02、T06、T37 | 帮助/非法参数/无 TTY/无副作用/入口一致/真实终端人工步骤 |
| AC-02 | REQ-02 | T04、T17、T32、T33 | 仓库根/子目录/嵌套/worktree/仓库外 4/模型输入根/git log 与远端不变/resume 仓库绑定 |
| AC-03 | REQ-03 | T10、T11、T16、T21、T33 | 六工具注册表、阶段顺序、幂等、多调用串行、等待不派发、恢复不重放 |
| AC-04 | REQ-04 | T03、T08、T11、T15、T16、T27 | 默认预算、扣费/不扣费、预检在审批前、上下文停止、回合/工具停止、超时扣费 |
| AC-05 | REQ-05 | T09、T12、T13 | 只读三工具边界、排序/截断/二进制/敏感/符号链接/32 KiB/非法参数 |
| AC-06 | REQ-06 | T18、T19 | 结构化更新/新建/冲突/零写入/路径敏感/danger 工作区限制/I/O 失败/超时单次 |
| AC-07 | REQ-07 | T25、T26、T27、T29 | 白名单正反例、字面 argv、非零退出码、`git rev:path`/`git show` 防泄漏、超时进程树、环境清理、Windows 真机 |
| AC-08 | REQ-08 | T14 | 暂存/未暂存/未跟踪/无 HEAD/敏感省略/二进制摘要/外部 diff 禁用/32 KiB/错误码 |
| AC-09 | REQ-09 | T03、T35、T36、T42 | 配置缺失/非法、mock 无环境、流式多工具假传输、失败分类、密钥脱敏、真实服务集成脚本 |
| AC-10 | REQ-10 | T09、T22、T25、T28、T41 | 三档矩阵、只读不可覆盖、路径/符号链接/敏感、danger 仅解除读与命令边界、非 OS 沙箱文档声明 |
| AC-11 | REQ-11 | T05、T20、T21、T33、T37 | `demo review` 精确 `yes`、按键/作用域/失效、EOF/不可用/blocked、resume 授权失效、真实终端人工步骤 |
| AC-12 | REQ-12 | T07、T21、T22、T28 | JSON 单对象/字段、exec 无 TTY 拒绝、`--full-auto` 写/命令/只读仍拒/一次性 4、`full_auto=true` 标记 |
| AC-13 | REQ-13 | T30、T31、T32、T33 | 会话文件 schema/权限/脱敏、损坏/定位错误、resume 定位/覆盖/恢复/不重放/授权失效 |
| AC-14 | REQ-14 | T34 | 根 `AGENTS.md` 加载/不递归/缺失/截断/非法忽略/越权仍拒/会话中不重读/resume 重读 |
| AC-15 | REQ-15 | T23、T24、T30、T36、T37 | 基线归属/两段展示/敏感省略/内部捕获不扣费与记账/`diff_unavailable`/Ctrl-C/密钥脱敏 |
| AC-16 | REQ-16 | T01、T05、T06、T39、T41 | 双入口声明、demo golden、旧入口一致、安装后旧入口、文档迁移 |
| AC-17 | REQ-17 | T01、T39 | 依赖下限/`requires-python`/允许集合/无锁版本/离线 wheel 与安装 |
| AC-18 | REQ-18 | T10、T25、T40 | 六工具无搜索、命令/依赖/子进程调用点审计、无 MCP/子 Agent/自动 commit-push |
| AC-19 | REQ-19 | T02、T05、T08、T09、T11、T14、T18、T19、T20、T22、T23、T24、T25、T26、T27、T30、T33、T34、T35、T36、T37、T40 | 各关键路径中文“为什么”注释 + 人工抽查清单 |
| AC-20 | REQ-20 | T08、T11、T30、T33、T43 | 审计文件分离/append-only、事件分类、哈希链与篡改定位、安全字段、executing/finished 顺序、fail-closed、Run/Step 状态机、resume 未知结果、审计查询流/`--verify` |
| AC-21 | REQ-21 | T08、T11、T30、T33 | 语义键规范化、重复 `apply_patch` 返回回执且只改一次、`run_command` 只记不拦截、只读无回执、失败不建回执、会话持久化与 resume 恢复不跨会话 |
| AC-22 | REQ-22 | T15、T43 | >32 KiB 摘要+脱敏归档、环境值/token 脱敏、截断标记、六工具不变、`audit --result` 分页/UTF-8 安全/越界/缺失 |
| AC-23 | REQ-23 | T24 | 无声称不变、有证据 completed、缺证据/测试失败/顺序错/非测试命令 `stopped/unverified` 2、模式识别、`verifier_result` 审计、无额外模型调用 |

自查：AC-01 至 AC-23 均至少被一个任务覆盖；S1–S7 每片至少一个任务；T01–T43 连续无缺号；每任务均含目标/切片、REQ/AC、涉及文件、TDD 顺序、完成判据、依赖与提交信息。r3 未重编号 T01–T42，S1 任务 T01–T07 未改。

---

## r3 变更清单

- 基线从 `coding-client-02-r2` 升为 `coding-client-02-r3`；任务总数 42 → 43；不重编号 T01–T42，S1 任务 T01–T07 正文不变。
- T08 扩展：`coding/audit.py` 事件构造/哈希链/append-only/尾校验/链校验 + ledger 语义幂等键与回执表（TEST-20-02、20-03、20-12、21-01）。
- T11 扩展：网关审计事件（每阶段决定/审批/扣费/executing 先落盘/finished 后落盘）、审计失败 fail-closed 与只读警告、语义幂等命中回执、Run/Step 状态机与状态迁移审计（TEST-20-04/05/06/07/09、21-02/03/04/05/06/07/09）。
- T15 扩展：超 32 KiB 工具观察结构化摘要、脱敏归档与截断标记、六工具不变（TEST-22-01/02/03/04/05/09/10）。
- T24 扩展：`diff_captured` 审计与规则式 Verifier（TEST-23-01 至 23-11）。
- T30 扩展：会话/审计文件分离、权限与关联、会话持久化回执（TEST-20-01、21-10）。
- T33 扩展：resume 审计链续接、executing 无 finished 标记未知不重放、回执恢复不跨会话（TEST-20-08、21-08）。
- 新增 T43（S7）：`codeagent audit` 事件流/`--json`/`--verify`/`--result` 分页（TEST-20-10/11、22-06/07/08）。
- AC→任务覆盖表补 AC-20 至 AC-23，并同步自查说明。
