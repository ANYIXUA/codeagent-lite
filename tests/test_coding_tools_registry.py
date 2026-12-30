import json
import unittest

from codeagent_lite.coding.tools import (
    TOOL_NAMES,
    ToolError,
    ToolRegistry,
    validate_arguments,
)
from codeagent_lite.coding.tools.common import (
    OBSERVATION_LIMIT,
    envelope_error,
    envelope_ok,
    fit_observation,
    json_bytes,
)

EXPECTED = ["list_files", "read_file", "search_text", "apply_patch",
            "run_command", "git_diff"]


class CatalogAndPrivacy(unittest.TestCase):
    def test_catalog_is_exactly_six_tools_no_web_search_and_handlers_private(self):
        self.assertEqual(list(TOOL_NAMES), EXPECTED)
        registry = ToolRegistry(root=".", sandbox="workspace-write")
        catalog = registry.catalog()
        names = [entry["name"] for entry in catalog]
        self.assertEqual(names, EXPECTED)
        self.assertNotIn("web_search", names)
        self.assertEqual(len(names), 6)
        for entry in catalog:
            self.assertIn("description", entry)
            self.assertIsInstance(entry["parameters"], dict)
            for value in entry.values():
                self.assertFalse(callable(value))
        # 处理器引用只在私有表里，公开接口不暴露。
        self.assertFalse(hasattr(registry, "handlers"))
        self.assertFalse(hasattr(registry, "get_handler"))
        self.assertTrue(all(not callable(value) for value in vars(registry).values()
                            if not str(getattr(registry, "_", "")).startswith("__")))
        # catalog 返回副本，外部修改不影响注册表。
        catalog[0]["name"] = "tampered"
        self.assertEqual(registry.catalog()[0]["name"], "list_files")

    def test_handlers_are_private_to_gateway_and_runtime_gets_catalog_only(self):
        calls = []

        def handler(arguments):
            calls.append(arguments)
            return envelope_ok({"ok": True})

        registry = ToolRegistry(root=".", sandbox="workspace-write",
                                handlers={"read_file": handler})
        self.assertEqual([entry["name"] for entry in registry.catalog()], EXPECTED)
        # 运行时/模型只拿到目录（纯数据）；处理器只能由网关按名取用。
        catalog = registry.catalog()
        serialized = json.dumps(catalog, ensure_ascii=False)
        self.assertNotIn("handler", serialized)
        gateway_handler = registry.handler_for_gateway("read_file")
        self.assertTrue(callable(gateway_handler))
        self.assertEqual(gateway_handler({"path": "a"}), envelope_ok({"ok": True}))
        self.assertEqual(calls, [{"path": "a"}])
        self.assertIsNone(registry.handler_for_gateway("web_search"))
        self.assertTrue(issubclass(ToolError, Exception))


class SchemaValidation(unittest.TestCase):
    def test_schema_rejects_extra_fields_types_and_ranges(self):
        # 六个工具都必须拒绝额外字段。
        cases = [
            ("list_files", {"extra": 1}),
            ("read_file", {"path": "a", "extra": 1}),
            ("search_text", {"query": "a", "extra": 1}),
            ("apply_patch", {"edits": [{"path": "a", "create_text": "x"}], "extra": 1}),
            ("run_command", {"command": "python", "args": [], "extra": 1}),
            ("git_diff", {"staged": False, "extra": 1}),
        ]
        for tool, arguments in cases:
            with self.subTest(tool=tool):
                self.assertEqual(validate_arguments(tool, arguments), "invalid_arguments")
        bad = [
            ("list_files", {"path": 1}),
            ("list_files", {"depth": 0}),
            ("list_files", {"depth": 4}),
            ("list_files", {"depth": True}),
            ("list_files", {"limit": 0}),
            ("list_files", {"limit": 501}),
            ("read_file", {}),
            ("read_file", {"path": ""}),
            ("read_file", {"path": "a", "start_line": 0}),
            ("read_file", {"path": "a", "start_line": "1"}),
            ("read_file", {"path": "a", "end_line": False}),
            ("search_text", {}),
            ("search_text", {"query": 3}),
            ("search_text", {"query": "a", "max_results": 0}),
            ("search_text", {"query": "a", "max_results": 201}),
            ("search_text", {"query": "a", "glob": 5}),
            ("apply_patch", {}),
            ("apply_patch", {"edits": []}),
            ("apply_patch", {"edits": "x"}),
            ("apply_patch", {"edits": [{}]}),
            ("apply_patch", {"edits": [{"path": "a"}]}),
            ("apply_patch", {"edits": [{"path": "a", "old_text": "x"}]}),
            ("apply_patch", {"edits": [{"path": "a", "old_text": "", "new_text": "x"}]}),
            ("apply_patch", {"edits": [{"path": "a", "old_text": "x",
                                        "new_text": "y", "create_text": "z"}]}),
            ("apply_patch", {"edits": [{"path": "a", "create_text": 1}]}),
            ("apply_patch", {"edits": [{"path": "a", "create_text": "x"}]
                             + [{"path": "b", "create_text": "y"}] * 100}),
            ("apply_patch", {"edits": [{"path": "a", "create_text": "x" * (256 * 1024 + 1)}]}),
            ("run_command", {}),
            ("run_command", {"command": "python"}),
            ("run_command", {"command": "", "args": []}),
            ("run_command", {"command": "python", "args": "unittest"}),
            ("run_command", {"command": "python", "args": [1]}),
            ("run_command", {"command": "python", "args": [], "timeout_seconds": 0}),
            ("run_command", {"command": "python", "args": [], "timeout_seconds": 601}),
            ("run_command", {"command": "python", "args": [], "cwd": 1}),
            ("git_diff", {"path": 1}),
            ("git_diff", {"staged": "yes"}),
        ]
        for tool, arguments in bad:
            with self.subTest(tool=tool, arguments=str(arguments)[:40]):
                self.assertEqual(validate_arguments(tool, arguments), "invalid_arguments")
        # 合法参数通过。
        good = [
            ("list_files", {}),
            ("list_files", {"path": ".", "depth": 3, "limit": 500}),
            ("read_file", {"path": "a", "start_line": 1, "end_line": 2}),
            ("search_text", {"query": "needle", "path": ".", "glob": "*.py",
                             "max_results": 200}),
            ("apply_patch", {"edits": [{"path": "a", "old_text": "x", "new_text": "y"}]}),
            ("apply_patch", {"edits": [{"path": "a", "create_text": ""}]}),
            ("run_command", {"command": "python", "args": ["-m", "unittest"],
                             "timeout_seconds": 600}),
            ("git_diff", {"path": "a", "staged": True}),
        ]
        for tool, arguments in good:
            with self.subTest(tool=tool):
                self.assertIsNone(validate_arguments(tool, arguments))


class Envelope(unittest.TestCase):
    def test_envelope_truncates_to_32kib_including_envelope(self):
        ok = envelope_ok({"x": 1})
        self.assertEqual(ok["status"], "ok")
        self.assertEqual(ok["code"], "ok")
        err = envelope_error("out_of_scope")
        self.assertEqual(err["status"], "error")
        self.assertEqual(err["code"], "out_of_scope")
        self.assertIsInstance(err["data"], dict)

        big = envelope_ok({"content": "a" * 40000, "path": "x.txt"})
        self.assertGreater(len(json_bytes(big)), OBSERVATION_LIMIT)
        fitted = fit_observation(big)
        self.assertLessEqual(len(json_bytes(fitted)), OBSERVATION_LIMIT)
        self.assertEqual(fitted["status"], "ok")
        self.assertEqual(fitted["code"], "ok")
        self.assertIs(fitted["data"]["truncated"], True)
        self.assertEqual(fitted["data"]["path"], "x.txt")
        self.assertTrue(fitted["data"]["content"].startswith("aaa"))

        # 多字节 UTF-8 截断后仍是合法 JSON/UTF-8，不产生半截字符。
        unicode_obs = envelope_ok({"content": "中" * 20000})
        fitted = fit_observation(unicode_obs)
        encoded = json_bytes(fitted)
        self.assertLessEqual(len(encoded), OBSERVATION_LIMIT)
        decoded = json.loads(encoded.decode("utf-8"))
        self.assertTrue(decoded["data"]["content"])
        self.assertIs(decoded["data"]["truncated"], True)

        # 列表超限时按条目截断并标记 truncated。
        entries = [{"path": f"file_{i:05d}.txt", "type": "file"} for i in range(3000)]
        list_obs = envelope_ok({"entries": entries, "truncated": False})
        fitted = fit_observation(list_obs)
        self.assertLessEqual(len(json_bytes(fitted)), OBSERVATION_LIMIT)
        self.assertIs(fitted["data"]["truncated"], True)
        self.assertLess(len(fitted["data"]["entries"]), len(entries))

        # 小观察原样返回。
        small = envelope_ok({"x": "y"})
        self.assertEqual(fit_observation(small), small)


if __name__ == "__main__":
    unittest.main()
