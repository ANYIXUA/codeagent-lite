"""002 模型配置校验与固定默认预算。

配置读取只返回稳定码与缺失变量名，绝不把变量值、URL 或密钥拼进错误信息；
mock 模式完全不读取环境变量，保证离线默认测试不依赖任何密钥。
"""

from dataclasses import dataclass, field
import math
import re
from urllib.parse import urlsplit

DEFAULT_MODEL_TIMEOUT = 120

API_KEY_VAR = "CODEAGENT_LITE_MODEL_API_KEY"
MODEL_NAME_VAR = "CODEAGENT_LITE_MODEL_NAME"
BASE_URL_VAR = "CODEAGENT_LITE_MODEL_BASE_URL"
REQUIRED_VARS = (API_KEY_VAR, MODEL_NAME_VAR, BASE_URL_VAR)


class ConfigError(Exception):
    """环境变量或配置非法（退出码 1）。

    只携带稳定码和缺失变量名；缺失变量名用于告诉用户补哪几个环境变量，
    但不包含任何值，避免把密钥或配置内容回显到 stderr。
    """

    def __init__(self, missing=()):
        super().__init__("invalid_config")
        self.code = "invalid_config"
        self.missing = tuple(missing)


@dataclass(frozen=True)
class CodingLimits:
    """默认预算固定为 30 回合 / 60 次工具调用 / 256 KiB 上下文。

    002 不提供 CLI 或配置调整入口，防止调用方通过参数放大预算绕过停止条件；
    只有内部构造（测试注入）可以传入更小的值。
    """

    max_turns: int = 30
    max_tool_calls: int = 60
    max_context_bytes: int = 256 * 1024


@dataclass(frozen=True)
class ModelConfig:
    model: str
    name: str = ""
    base_url: str = ""
    api_key: str = field(default="", repr=False)
    timeout: float = DEFAULT_MODEL_TIMEOUT


def _valid_base_url(base):
    """沿用 001 的 URL 校验思路：远程必须 HTTPS，仅显式 loopback 允许 HTTP。"""
    if not isinstance(base, str) or not base or not base.isascii():
        return False
    if any(ord(c) <= 32 or c in "?#\\\x7f" for c in base):
        return False
    try:
        url = urlsplit(base)
        port = url.port
    except ValueError:
        return False
    host = url.hostname
    if not host:
        return False
    local = host in ("localhost", "127.0.0.1", "::1")
    if not (url.scheme == "https" or (local and url.scheme == "http")):
        return False
    if url.username is not None or url.password is not None or port == 0:
        return False
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    if url.netloc.lower() != authority:
        return False
    if not re.fullmatch(r"(?:[A-Za-z0-9._~!$&'()*+,;=:@/-]|%[0-9A-Fa-f]{2})*", url.path):
        return False
    if ":" not in host and any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.removesuffix(".").split(".")):
        return False
    return True


def _check_timeout(timeout):
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ConfigError()
    if not math.isfinite(timeout) or timeout <= 0:
        raise ConfigError()


def load_model_config(env, model, timeout):
    """校验模型模式、超时与 live 环境变量。

    mock 模式在读取任何环境变量之前直接返回，因此离线测试与默认 mock 运行
    不会接触密钥变量；live 模式缺变量时只报变量名。
    """
    _check_timeout(timeout)
    if model == "mock":
        return ModelConfig(model="mock", timeout=timeout)
    if model != "live":
        raise ConfigError()

    missing = []
    values = {}
    for name in REQUIRED_VARS:
        value = env.get(name, "")
        if not isinstance(value, str) or not value.strip():
            missing.append(name)
        else:
            values[name] = value
    if missing:
        raise ConfigError(missing)
    if not _valid_base_url(values[BASE_URL_VAR]):
        raise ConfigError()
    return ModelConfig(
        model="live",
        name=values[MODEL_NAME_VAR],
        base_url=values[BASE_URL_VAR],
        api_key=values[API_KEY_VAR],
        timeout=timeout,
    )
