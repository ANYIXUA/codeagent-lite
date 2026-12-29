import http.client
import json
import math
import re
from urllib.parse import urlsplit

from .contracts import Call, Finish, InvalidDecision, Observation, Page


def post(url, key, body, timeout):
    target = urlsplit(url)
    cls = http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
    conn = cls(target.hostname, target.port, timeout=timeout)
    try:
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        conn.request("POST", target.path, json.dumps(body).encode(), headers)
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("request_failed")
        return response.read()
    finally:
        conn.close()


def check_timeout(seconds):
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("invalid_config")


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _parse(raw):
    choices = json.loads(raw, object_pairs_hook=_unique)["choices"]
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError
    msg = choices[0]["message"]
    if msg.get("role") != "assistant":
        raise ValueError
    calls = msg.get("tool_calls", [])
    content = msg.get("content")
    if calls is not None and not isinstance(calls, list):
        raise ValueError
    if calls:
        if len(calls) != 1 or calls[0]["type"] != "function":
            raise ValueError
        if content is not None:
            try:
                extra = json.loads(content, object_pairs_hook=_unique)
            except json.JSONDecodeError:
                extra = None  # Plain commentary is not a second decision.
            if isinstance(extra, (dict, list)):
                raise ValueError
        function = calls[0]["function"]
        args = json.loads(function["arguments"], object_pairs_hook=_unique)
        if not isinstance(args, dict):
            raise ValueError
        return Call(function["name"], args)
    obj = json.loads(content, object_pairs_hook=_unique)
    if (not isinstance(obj, dict) or set(obj) != {"action", "includes_three"}
            or obj["action"] != "finish" or type(obj["includes_three"]) is not bool):
        raise ValueError
    return Finish(obj["includes_three"])


class LiveModel:
    def __init__(self, name, base, key, timeout=120):
        check_timeout(timeout)
        url = urlsplit(base)
        local = url.hostname in ("localhost", "127.0.0.1", "::1")
        if (not name.strip() or not key.strip() or not url.hostname or url.port == 0
                or url.username is not None or not base.isascii()
                or any(ord(c) <= 32 or c in "?#\\\x7f" for c in base)
                or not (url.scheme == "https" or (local and url.scheme == "http"))):
            raise ValueError("invalid_config")
        # urlsplit accepts malformed host suffixes and empty ports.
        host = url.hostname
        authority = f"[{host}]" if ":" in host else host
        if url.port is not None:
            authority += f":{url.port}"
        if (url.netloc.lower() != authority
                or not re.fullmatch(r"(?:[A-Za-z0-9._~!$&'()*+,;=:@/-]|%[0-9A-Fa-f]{2})*", url.path)
                or (":" not in host and any(
                    not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in host.removesuffix(".").split(".")))):
            raise ValueError("invalid_config")
        self.name = name
        self.url = base.rstrip("/") + "/chat/completions"
        self.key = key
        self.timeout = timeout

    def decide(self, input):
        catalog = json.loads(input)["catalog"]
        body = {"model": self.name, "messages": [{"role": "user", "content": input}]}
        if catalog:
            body["tools"] = [
                {"type": "function", "function": {
                    "name": name, "description": description,
                    "parameters": {"type": "object", "properties": {field: {"type": "string"}},
                                   "required": [field], "additionalProperties": False}
                }} for name, field, description in catalog
            ]
        raw = post(self.url, self.key, body, self.timeout)
        try:
            return _parse(raw)
        except (TypeError, KeyError, ValueError, AttributeError, RecursionError):
            raise InvalidDecision from None


class OfflineSearch:
    source = "offline"
    limit = 0

    def search(self, query):
        return Observation("ok", (Page("Example", "https://example.org", "Offline sample"),))


class Bocha:
    source = "bocha"

    def __init__(self, key, limit, timeout=10):
        check_timeout(timeout)
        if not key.strip() or type(limit) is not int or limit < 1:
            raise ValueError("invalid_config")
        self.key = key
        self.limit = limit
        self.timeout = timeout

    def search(self, query):
        raw = post("https://api.bocha.cn/v1/web-search", self.key,
                   {"query": query, "summary": True}, self.timeout)
        response = json.loads(raw)
        if response["code"] != 200:
            raise ValueError("tool_error")
        items = response["data"]["webPages"]["value"]
        if not isinstance(items, list):
            raise ValueError("tool_error")
        pages = []
        for item in items:
            name, url = item["name"], item["url"]
            if not all(isinstance(s, str) and s.strip() for s in (name, url)):
                raise ValueError("tool_error")
            for summary in (item.get("summary"), item.get("snippet")):
                if summary is not None and not isinstance(summary, str):
                    raise ValueError("tool_error")
                if summary and summary.strip():
                    break
            else:
                raise ValueError("tool_error")
            for field in (name, url, summary):
                field.encode("utf-8")
            pages.append(Page(name, url, summary))
        return Observation("ok", tuple(pages))
