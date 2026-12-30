# CodeAgent Lite

[简体中文](README.zh-CN.md)

Does `return n < 3` include 3? Follow a simulated model as it reads a virtual snippet,
then see the runtime check its answer against the sample and the evidence.
This single-process example never runs code from the snippet or edits project files.

## Run offline

Use standard CPython 3.11 or 3.12 on Windows or Linux. From this directory,
with no installation, keys or network access, run

```text
python -B -S -m codeagent_lite demo
python -B -S -m unittest discover -s tests -p "test_*.py" -v
```

The demo takes no input. Expect the following output and exit 0.
The test suite must discover tests and finish with OK and no skips.

```text
1 turn=1 call=1 read_snippet allow executing executed=true ok
2 turn=1 call=1 read_snippet allow succeeded executed=true ok
completed verified turns=2 executions=1
includes_three=false
```

Run `python -B -S -m codeagent_lite review` in an interactive terminal.
After the read, type exactly `yes` to approve a mark in memory for this run.
The gateway rechecks the request, writes once and the model finishes on turn 3.
Other answers, EOF and piped input leave it unmarked. Marks and the event ledger
disappear when the process exits. Count only `executing` events as attempts.

## Install the CLI

In an active virtual environment with pip, run this from the project root.

```text
python -m pip install .
```

The default build downloads setuptools (68 or later). For an offline build,
preinstall setuptools (70.1 or later) and use `python -m pip install --no-build-isolation .`.
There are no third-party runtime dependencies. With the environment active,
run `codeagent-lite demo` from any directory.

To build and test a distributable wheel separately, use `python integration/install_cli.py`
with pip 22.3 or later. Add `--no-build-isolation` for the preinstalled tools above.
The check installs offline into a temporary environment. The first successful run creates
`dist/codeagent_lite-0.1.0-py3-none-any.whl`. Later successful runs replace that file atomically.
If a check fails or is blocked, any existing wheel stays intact and no new wheel is saved.
The check rejects unexpected filenames and compares the packaged description and license
with `README.md` and `LICENSE`. Once the wheel is saved, a logging error cannot undo it.
If stdout fails at that point, the script tries to report success on stderr.

## Understanding stops

Each model call costs one of four turns. The last turn only permits a conclusion.
Each input has a 4096-byte UTF-8 JSON budget. Old groups may be dropped, but
constraints and the newest complete exchange must fit.

| Exit | Meaning and response |
| --- | --- |
| 0 | Verified sample result |
| 1 | Invalid configuration, protocol or service failure. Check settings and response format. |
| 2 | Unverified answer, turn limit or budget stop. Check evidence and input size. `constraint_budget_exceeded` means the constraints did not fit, `context_budget_exceeded` covers other required data. |
| 3 | Policy, approval or search limit blocked a call. Check the ledger and terminal. |

## Optional external requests

Keys alone enable nothing. Live checks may incur charges. Default tests and CI
exclude both probes. Requests have no automatic retry, redirect or offline fallback.

- `python -B -S -m integration.live_model` sends one fictional projection to an OpenAI-compatible Chat Completions endpoint. Set `CODEAGENT_LITE_MODEL_NAME`, `CODEAGENT_LITE_MODEL_BASE_URL` (HTTPS, or HTTP only for localhost, 127.0.0.1 or [::1]) and `CODEAGENT_LITE_MODEL_API_KEY`. For a full run append `--model live` to either command, optionally with `--model-timeout 120` in seconds. Each turn sends the visible task, constraints, catalog and observations.
- `python -B -S -m integration.live_bocha` sends one public sample query to [Bocha](https://docs.bocha.cn/api/web-search) with `CODEAGENT_LITE_BOCHA_API_KEY`. A second attempt is denied locally. The ledger counts local attempts including failures, not provider fees. CLI configuration requires `--search bocha --search-limit 1` (positive limit) and accepts `--search-timeout 10` in seconds. Neither demo nor review authorizes search. Authorized fixtures use offline samples by default. Search observations can reach a live model when both services are enabled on an authorized task.

These are sample-specific checks. No live service result or production isolation is claimed.
