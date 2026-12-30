# CodeAgent Lite

[English](README.md)

`return n < 3` 包含整数 3 吗？模拟模型读取虚拟片段后给出判断，运行时再对照样例和实际读取记录核验。
整个过程在单进程内完成，不执行片段代码，也不修改项目文件。

## 离线运行

在 Windows 或 Linux 上使用标准 CPython 3.11 或 3.12。从当前目录运行下列命令，无需安装依赖、密钥或联网。

```text
python -B -S -m codeagent_lite demo
python -B -S -m unittest discover -s tests -p "test_*.py" -v
```

演示无需输入，预期退出码为 0，输出如下。测试须发现实际用例，以 OK 结束且没有跳过。

```text
1 turn=1 call=1 read_snippet allow executing executed=true ok
2 turn=1 call=1 read_snippet allow succeeded executed=true ok
completed verified turns=2 executions=1
includes_three=false
```

在交互终端运行 `python -B -S -m codeagent_lite review`。读取后精确输入 `yes` 才能批准本次内存标记。
网关复核通过后写入一次，模型在第 3 轮收尾。其他答复、EOF 或管道输入都不会写入。
退出进程后标记和账本一起消失。只数 `executing` 事件即可核对执行次数。

## 安装命令行工具

激活带有 pip 的虚拟环境，在项目根目录运行以下命令。

```text
python -m pip install .
```

默认构建需要联网获取 setuptools（68 或更高版本）。如需离线构建，可预装 setuptools（70.1 或更高版本），再运行 `python -m pip install --no-build-isolation .`。
运行时没有第三方依赖。保持虚拟环境激活，即可在任意目录运行 `codeagent-lite demo`。

如需单独构建并验收可分发的 Wheel，请用 pip 22.3 或更高版本运行 `python integration/install_cli.py`。已预装上述构建工具时可加 `--no-build-isolation`。
脚本会在临时环境离线安装。首次验收通过后生成 `dist/codeagent_lite-0.1.0-py3-none-any.whl`，再次通过后原子覆盖同名文件。
验收失败或阻塞时保留原文件，原先不存在则不生成。
脚本拒绝文件名不符的产物，并对照 `README.md` 和 `LICENSE` 核验包内说明及许可证。原子替换完成后，日志故障不改变成功结果。此时若标准输出失效，脚本会尝试改用标准错误报告成功。

## 如何排查停止原因

默认最多调用模型 4 轮，末轮只能给出结论。每轮输入按完整 JSON 的 UTF-8 字节计量，上限 4096 字节。
可以丢弃旧交互，但硬约束和最近一次完整交互必须保留。

| 退出码 | 含义与排查 |
| --- | --- |
| 0 | 样例结论已核验 |
| 1 | 配置、协议或服务错误，检查配置和响应格式 |
| 2 | 证据不足、轮次或字节超限。检查读取与标记记录。硬约束放不下时报 `constraint_budget_exceeded`，其他必要内容放不下时报 `context_budget_exceeded` |
| 3 | 策略、确认或搜索上限阻断，检查账本与终端状态 |

## 可选外部请求

仅有密钥不会启用联网。以下两项可能产生费用，默认测试和 CI 均不运行。请求不会自动重试、重定向或回退到离线结果。

- `python -B -S -m integration.live_model` 向 OpenAI 兼容的 Chat Completions 接口发送一次虚构投影。设置 `CODEAGENT_LITE_MODEL_NAME`、`CODEAGENT_LITE_MODEL_BASE_URL`（HTTPS，仅 localhost、127.0.0.1 或 [::1] 可用 HTTP）和 `CODEAGENT_LITE_MODEL_API_KEY`。在任一演示命令后加 `--model live` 可运行完整循环，`--model-timeout 120` 指定超时秒数。每轮发送可见任务、约束、工具目录和观察。
- `python -B -S -m integration.live_bocha` 用 `CODEAGENT_LITE_BOCHA_API_KEY` 向[博查](https://docs.bocha.cn/api/web-search)发送一次公开样例查询，第二次在本地被拒。账本记录含失败在内的本地尝试次数，不推算费用。CLI 配置需使用 `--search bocha --search-limit 1`（上限为正整数），可用 `--search-timeout 10` 指定超时秒数。demo 和 review 均不授权搜索。授权夹具默认使用离线样例，授权任务双端启用时搜索观察可能随投影发送给模型。

核验仅针对内置样例，未验证真实服务或生产隔离能力。
