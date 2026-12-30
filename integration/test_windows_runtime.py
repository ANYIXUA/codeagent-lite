import unittest


class WindowsRuntime(unittest.TestCase):
    def test_verification_script_reports_pass_on_windows(self):
        from integration.verify_windows_runtime import run

        result = run()
        self.assertEqual(result["exit_code"], 0, result)
        self.assertEqual(result["status"], "PASS")
        expected = ("npm_cmd", "metacharacters", "taskkill", "tree_stopped",
                    "exec_full_auto", "audit_before_spawn", "cleanup")
        self.assertEqual(set(result["checks"]), set(expected))
        for check in expected:
            self.assertIs(result["checks"][check], True, check)
