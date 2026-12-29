import io
import json
import os
import unittest
from unittest.mock import patch

from codeagent_lite import __main__ as cli, providers
from codeagent_lite.contracts import Call, Finish, Limits
from test_cli import invoke
from test_gateway import PATH, Rig, DEMO, REVIEW
from dataclasses import replace
from codeagent_lite.demo import verifier
from codeagent_lite.runtime import AgentRuntime
from unittest.mock import Mock

NAME = "CODEAGENT_LITE_MODEL_NAME"
BASE = "CODEAGENT_LITE_MODEL_BASE_URL"
KEY = "CODEAGENT_LITE_MODEL_API_KEY"
ENV = {NAME: "fixture", BASE: "https://model.example/v1/", KEY: "PRIVATE-key"}
LIVE = ["demo", "--model", "live"]
FINISH = '{"action":"finish","includes_three":false}'


def response(**fields):
    return json.dumps({"choices": [{"message": {"role": "assistant", **fields}}]}).encode()


def function(name="read_snippet", args=None):
    return {"type": "function", "id": "id", "function": {
        "name": name, "arguments": json.dumps({"path": PATH} if args is None else args)}}


READ_RESPONSE = response(tool_calls=[function()], content=None)
DONE = response(content=FINISH)


class Live(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, ENV))
        self.post = self.enterContext(patch.object(providers, "post"))

    def test_invalid_options_even_when_providers_are_off(self):
        for option, value in (("--model-timeout", "nan"), ("--search-timeout", "0"),
                              ("--search-limit", "0")):
            with self.subTest(option=option):
                self.assertEqual(invoke(["demo", option, value]), (1, "failed invalid_config\n"))
        self.post.assert_not_called()

    def test_opt_in_and_invalid_config(self):
        for env in ({}, {KEY: "PRIVATE-key"}):
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(invoke(["demo"])[0], 0)
        for key in ENV:
            with patch.dict(os.environ, {key: " "}):
                self.assertEqual(invoke(LIVE), (1, "failed invalid_config\n"))
        for url in ("http://model.example", "http://localhost.example", "http://127.0.0.2",
                    "https://", "https://user@host", "https://example:bad", "https://bad host",
                    "http://localhost:0", "https://host?a=1", "https://host/#bad", "file://x"):
            with patch.dict(os.environ, {BASE: url}):
                self.assertEqual(invoke(LIVE), (1, "failed invalid_config\n"))
        for n in ("0", "-2", "nan", "inf"):
            self.assertEqual(invoke(LIVE + ["--model-timeout", n]), (1, "failed invalid_config\n"))
        self.post.assert_not_called()

    def test_malformed_hosts(self):
        for url in ("https://%", "https://.invalid", "http://localhost:", "http://[::1]evil",
                    "https://-host", "https://host..test", "https://host/%xy"):
            with self.subTest(url=url), patch.dict(os.environ, {BASE: url}):
                self.assertEqual(invoke(LIVE), (1, "failed invalid_config\n"))
        self.post.assert_not_called()

    def test_invalid_base_paths_make_no_requests(self):
        for part in ('"', "<", ">", "[", "]", "^", "`", "{", "|", "}", "%", "%A", "%G0", "%0G"):
            url = "https://model.example/v1/" + part
            with self.subTest(url=url), patch.dict(os.environ, {BASE: url}):
                self.post.reset_mock()
                code, text = invoke(LIVE)
                self.assertEqual((code, text, self.post.call_count), (1, "failed invalid_config\n", 0))

    def test_messages_and_timeouts(self):
        for url in (ENV[BASE], "http://localhost", "http://127.0.0.1:8000/v1", "http://[::1]",
                    "https://model.example/a-Z_0.~!$&'()*+,;=:@/%7B%20%7d%2F%25"):
            self.post.reset_mock()
            self.post.side_effect = [READ_RESPONSE, DONE]
            with patch.dict(os.environ, {BASE: url}):
                code, text = invoke(LIVE)
            self.assertEqual(code, 0)
            self.assertEqual(self.post.call_count, 2)
            for i, call in enumerate(self.post.call_args_list):
                dest, key, body, timeout = call.args
                self.assertEqual((dest, key, timeout),
                                 (url.rstrip("/")+"/chat/completions", ENV[KEY], 120))
                self.assertEqual(body["model"], "fixture")
                self.assertEqual([t["function"]["name"] for t in body["tools"]], ["read_snippet"])
                view = json.loads(body["messages"][-1]["content"])
                self.assertEqual((view["remaining"], len(view["groups"])), (4-i, i))
                self.assertNotIn("PRIVATE", text)
                self.assertNotIn("return n", text)
        self.post.reset_mock()
        self.post.side_effect = [READ_RESPONSE]*2
        memory = cli.Memory("return n < 3")
        memory.read = Mock(wraps=memory.read)
        with patch.object(cli, "Limits", return_value=Limits(2)), patch.object(
                cli, "Memory", return_value=memory):
            code, text = invoke(LIVE + ["--model-timeout", "2.5"])
        self.assertEqual(code, 2)
        self.assertIn("max_turns turns=2 executions=1", text)
        memory.read.assert_called_once_with(PATH)
        self.assertEqual(self.post.call_count, 2)
        self.assertNotIn("tools", self.post.call_args.args[2])
        self.assertEqual(self.post.call_args.args[3], 2.5)

    def test_single_call_with_explanation(self):
        for explanation in ("PRIVATE: 先读取片段，再判断能否 finish。", '"PRIVATE: read first"'):
            with self.subTest(explanation=explanation):
                self.post.side_effect = [response(tool_calls=[function()], content=explanation), DONE]
                code, text = invoke(LIVE)
                self.assertEqual(code, 0)
                self.assertIn("completed verified turns=2 executions=1", text)
                self.assertNotIn("PRIVATE", text)
                self.assertNotIn("PRIVATE", self.post.call_args.args[2]["messages"][0]["content"])

    def test_call_with_structured_content_is_rejected(self):
        for content in ("  " + FINISH + "\n", {"action": "finish"}, []):
            with self.subTest(content=content):
                self.post.reset_mock()
                self.post.return_value = response(tool_calls=[function()], content=content)
                code, text = invoke(LIVE)
                self.assertEqual(code, 1)
                self.assertIn("invalid_decision turns=1 executions=0", text)
                self.post.assert_called_once()

    def test_errors_no_retry(self):
        bad = [b"PRIVATE", b"{}", response(content="PRIVATE"), response(content="[]"),
               response(content='{"action":"other","includes_three":true}'),
               response(content=FINISH.replace("false", "0")),
               response(content=FINISH.replace("false", '"true"')),
               response(tool_calls=[function(), function()]),
               response(tool_calls=[function()], content=FINISH),
               response(tool_calls=[function(args=[])]),
               response(content=FINISH.replace('false', 'true,"includes_three":false'))]
        with patch.object(cli.SimulatedModel, "decide") as sim:
            for value in [TimeoutError("PRIVATE"), OSError("PRIVATE"), *bad]:
                with self.subTest(value=value):
                    self.post.reset_mock()
                    self.post.side_effect = [value]
                    code, text = invoke(LIVE)
                    self.assertEqual(code, 1)
                    self.assertIn("model_error" if isinstance(value, Exception)
                                  else "invalid_decision", text)
                    self.assertNotIn("PRIVATE", text)
                    self.assertEqual(self.post.call_count, 1)
            sim.assert_not_called()

    def test_invalid_tool_reaches_gateway(self):
        self.post.return_value = response(tool_calls=[function(args={"approved": True})])
        code, text = invoke(LIVE)
        self.assertEqual(code, 3)
        self.assertIn("denied executed=false invalid_arguments", text)
        self.post.assert_called_once()


class Transport(unittest.TestCase):
    def test_one_post_never_follows_redirect(self):
        for status in (200, 302, 307, 401, 500):
            with patch("http.client.HTTPSConnection") as connect:
                connection = connect.return_value
                reply = connection.getresponse.return_value
                reply.status = status
                reply.read.return_value = b"ok"
                args = ("https://model.example/v1/test", "fixture", {"field": "value"}, 3)
                if status == 200:
                    self.assertEqual(providers.post(*args), b"ok")
                else:
                    with self.assertRaises(OSError):
                        providers.post(*args)
                connect.assert_called_once_with("model.example", None, timeout=3)
                connection.request.assert_called_once()
                method, path, body, headers = connection.request.call_args.args
                self.assertEqual((method, path, json.loads(body)), ("POST", "/v1/test", args[2]))
                self.assertEqual(headers["Authorization"], "Bearer fixture")
                connection.close.assert_called_once()


BOCHA = "CODEAGENT_LITE_BOCHA_API_KEY"
SEARCH = Call("web_search", {"query": "PRIVATE-query"})
AUTHORIZED = replace(DEMO, search=True)
PAGE = {"name": "PRIVATE-title", "url": "https://example.org", "summary": "PRIVATE-body"}
RESPONSE = json.dumps({"code": 200, "data": {"webPages": {"value": [PAGE]}}}).encode()


class Search(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {BOCHA: "PRIVATE-key"}))
        self.post = self.enterContext(patch.object(providers, "post", return_value=RESPONSE))

    def test_search_config(self):
        args = ["demo", "--search", "bocha"]
        for extra in ([], ["--search-limit", "0"], ["--search-limit", "1.5"],
                      ["--search-limit", "-1"], ["--search-limit", "1", "--search-timeout", "nan"]):
            with self.subTest(extra=extra):
                self.assertEqual(invoke(args + extra), (1, "failed invalid_config\n"))
        with patch.dict(os.environ, {BOCHA: ""}):
            self.assertEqual(invoke(args+["--search-limit", "1"]), (1, "failed invalid_config\n"))
        for task in ("demo", "review"):
            with patch.object(cli.SimulatedModel, "decide", return_value=SEARCH):
                code, text = invoke([task, *args[1:], "--search-limit", "2"])
                self.assertEqual(code, 3)
                self.assertIn("policy_denied", text)
                self.assertIn("bocha", text)
                self.assertIn("0/2", text)
                self.assertNotIn("PRIVATE", text)
        self.post.assert_not_called()

    def test_offline_not_evidence(self):
        rig = Rig(AUTHORIZED)
        self.assertIn("web_search", [t[0] for t in rig.gateway.catalog()])
        model = Mock()
        model.decide.side_effect = [SEARCH, Finish(False)]
        result = AgentRuntime(model, rig.gateway, None, verifier(False)).run(AUTHORIZED, Limits())
        self.assertEqual((result.reason, result.conclusion), ("unverified", None))
        data = json.loads(model.decide.call_args.args[0])["groups"][0]["result"]["data"]
        self.assertEqual(set(data[0]), {"title", "url", "summary"})
        self.assertEqual([(e.source, e.charge) for e in result.events], [("offline", 0)]*2)
        rig.handlers["web_search"].assert_called_once_with("PRIVATE-query")
        self.post.assert_not_called()

    def test_rejected_cost_zero(self):
        for task, args, turn, reason in (
            (DEMO, SEARCH.args, 1, "policy_denied"),
            (REVIEW, SEARCH.args, 1, "policy_denied"),
            (AUTHORIZED, {"query": ""}, 1, "invalid_arguments"),
            (AUTHORIZED, {"query": "  "}, 1, "invalid_arguments"),
            (AUTHORIZED, {"query": 1}, 1, "invalid_arguments"),
            (AUTHORIZED, {"query": "q", "approved": True}, 1, "invalid_arguments"),
            (AUTHORIZED, SEARCH.args, 4, "max_turns"),
        ):
            with self.subTest(args=args, turn=turn, task=task):
                provider = providers.Bocha("fixture", 1)
                self.assertIsNotNone(provider)
                rig = Rig(task, search=provider)
                self.assertEqual("web_search" in [t[0] for t in rig.gateway.catalog()], task.search)
                self.assertEqual(rig.gateway.dispatch(Call("web_search", args), turn).code, reason)
                self.assertFalse(any(rig.counts()))
                event, = rig.gateway.view()
                self.assertEqual((event.stage, event.charge, event.used), ("denied", 0, 0))
        self.post.assert_not_called()

    def test_debit_before_attempt_even_on_error(self):
        for raw in (RESPONSE, TimeoutError("PRIVATE"), OSError("PRIVATE"), b"PRIVATE",
                    b'{"code":500}', b'{"code":200,"data":{"webPages":{"value":[{}]}}}'):
            with self.subTest(raw=raw):
                self.post.reset_mock()
                self.post.side_effect = [raw]
                provider = providers.Bocha("PRIVATE-key", 1)
                self.assertIsNotNone(provider)
                rig = Rig(AUTHORIZED, search=provider)
                gw = rig.gateway
                result = gw.dispatch(SEARCH, 1)
                if raw == RESPONSE:
                    self.assertEqual(result.code, "ok")
                    self.assertEqual(result.data[0].title, "PRIVATE-title")
                else:
                    self.assertEqual(result.code, "tool_error")
                self.assertEqual(gw.dispatch(SEARCH, 2).code, "search_budget_exceeded")
                rig.handlers["web_search"].assert_called_once()
                self.post.assert_called_once_with("https://api.bocha.cn/v1/web-search", "PRIVATE-key",
                                                  {"query": "PRIVATE-query", "summary": True}, 10)
                self.assertEqual([(e.charge, e.used, e.limit) for e in gw.view()],
                                 [(1,1,1), (0,1,1), (0,1,1)])
                self.assertNotIn("PRIVATE", repr(gw.view()))

    def test_summary_preferred_then_snippet(self):
        short = {"name": PAGE["name"], "url": PAGE["url"], "snippet": "brief"}
        pages = [dict(PAGE, snippet="shorter"), short, dict(short, summary=None),
                 dict(short, summary="  ")]
        self.post.return_value = json.dumps({"code": 200, "data": {"webPages": {"value": pages}}})
        rig = Rig(AUTHORIZED, search=providers.Bocha("fixture", 1))
        result = rig.gateway.dispatch(SEARCH, 1)
        self.assertEqual(result.code, "ok")
        self.assertEqual([p.summary for p in result.data], ["PRIVATE-body", "brief", "brief", "brief"])
        self.assertEqual(rig.gateway.dispatch(SEARCH, 2).code, "search_budget_exceeded")
        self.post.assert_called_once()

    def test_malformed_summary_or_missing_text_is_failed_and_charged(self):
        for fields in ({}, {"snippet": None}, {"snippet": ""}, {"snippet": "  "},
                       {"snippet": 42}, {"snippet": chr(0xd800)}, {"summary": 0, "snippet": "brief"}):
            with self.subTest(fields=fields):
                page = {"name": PAGE["name"], "url": PAGE["url"], **fields}
                self.post.return_value = json.dumps({"code": 200, "data": {"webPages": {"value": [page]}}})
                rig = Rig(AUTHORIZED, search=providers.Bocha("fixture", 1))
                self.assertEqual(rig.gateway.dispatch(SEARCH, 1).code, "tool_error")
                event = rig.gateway.view()[-1]
                self.assertEqual((event.stage, event.used), ("failed", 1))

    def test_non_utf8_result_is_failed_and_charged(self):
        page = dict(PAGE, summary=chr(0xd800))
        self.post.return_value = json.dumps({"code": 200, "data": {"webPages": {"value": [page]}}}).encode()
        rig = Rig(AUTHORIZED, search=providers.Bocha("fixture", 1))
        result = rig.gateway.dispatch(SEARCH, 1)
        self.assertEqual(result.code, "tool_error")
        self.assertEqual((rig.gateway.view()[-1].stage, rig.gateway.view()[-1].used), ("failed", 1))

    def test_configured_timeout_and_output(self):
        provider = providers.Bocha("PRIVATE-key", 2, 1.5)
        self.assertIsNotNone(provider)
        rig = Rig(AUTHORIZED, search=provider)
        model = Mock()
        model.decide.side_effect = [SEARCH, Finish(False)]
        result = AgentRuntime(model, rig.gateway, None, verifier(False)).run(AUTHORIZED, Limits())
        out = io.StringIO()
        self.assertEqual(cli.display(result, out), 2)
        self.assertEqual(self.post.call_args.args[-1], 1.5)
        self.assertIn("1/2", out.getvalue())
        self.assertNotIn("PRIVATE", out.getvalue())
