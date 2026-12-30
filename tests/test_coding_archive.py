import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from codeagent_lite.coding.context import summarize_and_archive
from codeagent_lite.coding.tools import TOOL_NAMES, ToolRegistry, envelope_ok
from codeagent_lite.coding.tools.common import byte_size, json_bytes

SESSION = "sess-archive"


def _results_dir(home, session_id=SESSION):
    return (Path(home) / ".codeagent-lite" / "sessions"
            / f"{session_id}.results")


def _large_observation(extra_lines=(), padding_lines=700,
                       status="ok", code="ok"):
    lines = list(extra_lines)
    for index in range(padding_lines):
        lines.append(f"body line {index:04d} " + ("x" * 70))
    return envelope_ok({"content": "\n".join(lines) + "\n"})


class ArchiveTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CODEAGENT_")}
        env["HOME"] = str(self.home)
        env["USERPROFILE"] = str(self.home)
        self._env = patch.dict(os.environ, env, clear=True)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def assert_no_secrets(self, text, sentinels):
        for sentinel in sentinels:
            self.assertNotIn(sentinel, text)

    def test_observation_over_32kib_returns_structured_summary_with_archive_marker(self):
        lines = ["HEAD_MARKER_LINE"]
        lines.extend(f"padding {index:04d} " + ("z" * 70)
                     for index in range(360))
        lines.append("middle body with UNIQUE_ORIGINAL_BODY_SENTINEL")
        lines.extend(f"more {index:04d} " + ("z" * 70)
                     for index in range(360))
        lines.append("TAIL_MARKER_LINE")
        observation = envelope_ok({"content": "\n".join(lines) + "\n"})
        self.assertGreater(byte_size(observation), 32 * 1024)
        summary = summarize_and_archive(observation, 7, SESSION)
        self.assertIsInstance(summary, dict)
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["code"], "ok")
        data = summary["data"]
        self.assertIs(data["truncated"], True)
        self.assertIn("total_bytes", data)
        self.assertIn("total_lines", data)
        self.assertIsInstance(data["head"], list)
        self.assertIsInstance(data["tail"], list)
        self.assertIsInstance(data["error_lines"], list)
        archive = data["archive"]
        self.assertEqual(archive["dispatch_id"], 7)
        path = Path(archive["path"])
        self.assertTrue(path.is_file())
        self.assertEqual(path.name, "7.txt")
        self.assertIn("HEAD_MARKER_LINE", path.read_text(encoding="utf-8"))
        self.assertEqual(archive["bytes"], path.stat().st_size)
        self.assertLessEqual(byte_size(summary), 32 * 1024)
        # The original middle body must not be embedded in the summary.
        self.assertNotIn("UNIQUE_ORIGINAL_BODY_SENTINEL",
                         json.dumps(summary, ensure_ascii=False))

    def test_archive_file_written_redacted_under_results_with_dispatch_id_name(self):
        secret = "sk-SENTINELARCHIVESECRET123456"
        observation = _large_observation([
            f"leaked token {secret}",
            "more content",
        ])
        summary = summarize_and_archive(observation, 5, "sess-two")
        expected = (_results_dir(self.home, "sess-two") / "5.txt")
        data = summary["data"]
        self.assertEqual(Path(data["archive"]["path"]), expected)
        self.assertTrue(expected.is_file())
        content = expected.read_text(encoding="utf-8")
        self.assertIn("[REDACTED]", content)
        self.assertNotIn(secret, content)
        self.assertEqual(data["archive"]["bytes"], len(content.encode("utf-8")))
        self.assertEqual(data["total_bytes"], len(content.encode("utf-8")))
        self.assertEqual(expected.parent.name, "sess-two.results")

    def test_archive_redacts_env_var_values_and_common_token_shapes_before_write(self):
        env_secrets = {
            "CODEAGENT_LITE_MODEL_API_KEY": "ENV_KEY_SENTINEL_111",
            "MY_TOKEN": "ENV_TOKEN_SENTINEL_222",
            "MY_SECRET": "ENV_SECRET_SENTINEL_333",
            "MY_PASSWORD": "ENV_PASSWORD_SENTINEL_444",
            "NORMAL_VISIBLE": "NORMAL_VALUE_KEEP_555",
        }
        token_secrets = [
            "sk-SENTINELSKTOKEN1234567890",
            "Bearer SENTINELBEARERTOKEN987654",
            "ghp_SENTINELGHPTOKEN1234567890",
            "AKIAIOSFODNN7EXAMPLE",
        ]
        private_key_body = "MIIE_PRIVATE_KEY_SENTINEL_BODY"
        with patch.dict(os.environ, env_secrets, clear=False):
            observation = _large_observation([
                "env values: " + " ".join(env_secrets.values()),
                "normal: " + env_secrets["NORMAL_VISIBLE"],
                "tokens: " + " ".join(token_secrets),
                "-----BEGIN RSA PRIVATE KEY-----",
                private_key_body,
                "-----END RSA PRIVATE KEY-----",
            ])
            summary = summarize_and_archive(observation, 9, SESSION)
        path = Path(summary["data"]["archive"]["path"])
        archive_text = path.read_text(encoding="utf-8")
        all_secrets = (list(env_secrets.values())[:-1] + token_secrets
                       + [private_key_body])
        self.assert_no_secrets(archive_text, all_secrets)
        self.assert_no_secrets(json.dumps(summary, ensure_ascii=False),
                               all_secrets)
        self.assertIn("[REDACTED]", archive_text)
        self.assertIn("[REDACTED]", json.dumps(summary, ensure_ascii=False))
        self.assertIn(env_secrets["NORMAL_VISIBLE"], archive_text)
        self.assertNotIn("BEGIN RSA PRIVATE KEY", archive_text)

    def test_summary_has_status_counts_head_tail_error_lines_and_no_secrets(self):
        lines = [f"HEAD_MARKER_{index:02d} sk-SUMMARYSECRET123456"
                 for index in range(10)]
        error_variants = ["Error: one", "FAIL: two", "Exception: three",
                          "Traceback: four"]
        for index in range(25):
            lines.append(f"{error_variants[index % 4]} {index:02d}")
        while len(lines) < 420:
            lines.append(f"filler line {len(lines):04d} " + ("y" * 80))
        lines.extend([f"TAIL_MARKER_{index:02d}" for index in range(10)])
        observation = envelope_ok({
            "content": "\n".join(lines) + "\n",
            "status": "ok",
            "code": "ok",
        })
        self.assertGreater(byte_size(observation), 32 * 1024)
        first = summarize_and_archive(observation, 11, SESSION)
        second = summarize_and_archive(observation, 11, SESSION)
        self.assertEqual(first, second)
        data = first["data"]
        self.assertEqual(first["status"], "ok")
        self.assertEqual(first["code"], "ok")
        self.assertIs(data["truncated"], True)
        archive_path = Path(data["archive"]["path"])
        archive_bytes = archive_path.read_bytes()
        self.assertEqual(data["total_bytes"], len(archive_bytes))
        self.assertEqual(data["total_lines"],
                         len(archive_bytes.decode("utf-8").splitlines()))
        self.assertEqual(len(data["head"]), 10)
        self.assertEqual(len(data["tail"]), 10)
        self.assertTrue(any("HEAD_MARKER_00" in line for line in data["head"]))
        self.assertTrue(any("TAIL_MARKER_09" in line for line in data["tail"]))
        self.assertLessEqual(len(data["error_lines"]), 20)
        self.assertEqual(len(data["error_lines"]), 20)
        joined_errors = "\n".join(data["error_lines"]).lower()
        for word in ("error", "fail", "exception", "traceback"):
            self.assertIn(word, joined_errors)
        self.assertNotIn("SUMMARYSECRET", json.dumps(first, ensure_ascii=False))
        self.assertNotIn("SUMMARYSECRET", archive_path.read_text(encoding="utf-8"))
        self.assertIn("[REDACTED]", archive_path.read_text(encoding="utf-8"))
        self.assertLessEqual(byte_size(first), 32 * 1024)

    def test_archive_permissions_0700_0600_and_registry_still_exactly_six_tools(self):
        observation = _large_observation()
        summary = summarize_and_archive(observation, 3, SESSION)
        path = Path(summary["data"]["archive"]["path"])
        self.assertTrue(path.is_file())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        else:
            self.assertTrue(path.parent.is_dir())
        registry = ToolRegistry(root=str(self.tmp), sandbox="workspace-write")
        catalog = registry.catalog()
        self.assertEqual([entry["name"] for entry in catalog],
                         list(TOOL_NAMES))
        self.assertEqual(len(catalog), 6)
        names = {entry["name"] for entry in catalog}
        self.assertFalse(any("archive" in name or "result" in name
                             for name in names))

    def test_truncation_marker_includes_archive_location_and_dispatch_id(self):
        observation = _large_observation()
        summary = summarize_and_archive(observation, 42, "sess-marker")
        data = summary["data"]
        archive = data["archive"]
        path = Path(archive["path"])
        self.assertEqual(path,
                         _results_dir(self.home, "sess-marker") / "42.txt")
        marker = data["marker"]
        self.assertIsInstance(marker, str)
        self.assertIn(str(path), marker)
        self.assertIn("42", marker)
        serialized = json.loads(json.dumps(summary, ensure_ascii=False))
        self.assertEqual(serialized["data"]["archive"]["path"], str(path))
        self.assertIn(str(path), serialized["data"]["marker"])
        self.assertEqual(archive["dispatch_id"], 42)

    def test_observation_at_or_below_32kib_is_not_archived_and_marker_absent(self):
        base = envelope_ok({"content": ""})
        overhead = byte_size(base)
        payload_len = 32 * 1024 - overhead

        exact_obs = envelope_ok({"content": "a" * payload_len})
        self.assertEqual(byte_size(exact_obs), 32 * 1024)
        exact = summarize_and_archive(exact_obs, 1, "sess-boundary")
        self.assertEqual(exact, exact_obs)
        self.assertNotIn("archive", json.dumps(exact))
        self.assertNotIn("truncated", json.dumps(exact))
        self.assertFalse(_results_dir(self.home, "sess-boundary").exists())

        below_obs = envelope_ok({"content": "a" * (payload_len - 1)})
        self.assertEqual(byte_size(below_obs), 32 * 1024 - 1)
        below = summarize_and_archive(below_obs, 2, "sess-boundary")
        self.assertEqual(below, below_obs)
        self.assertFalse(_results_dir(self.home, "sess-boundary").exists())

        over_obs = envelope_ok({"content": "a" * (payload_len + 1)})
        self.assertEqual(byte_size(over_obs), 32 * 1024 + 1)
        over = summarize_and_archive(over_obs, 3, "sess-boundary")
        self.assertIs(over["data"]["truncated"], True)
        archive = over["data"]["archive"]
        self.assertEqual(archive["dispatch_id"], 3)
        self.assertTrue(Path(archive["path"]).is_file())
        self.assertEqual(archive["bytes"], Path(archive["path"]).stat().st_size)
        self.assertLessEqual(byte_size(over), 32 * 1024)


if __name__ == "__main__":
    unittest.main()
