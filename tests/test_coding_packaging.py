import tomllib
import unittest
from pathlib import Path


class Packaging(unittest.TestCase):
    def test_dependencies_lower_bounds_and_console_scripts(self):
        path = Path("pyproject.toml")
        self.assertTrue(path.is_file(), "pyproject.toml does not exist")
        with path.open("rb") as stream:
            config = tomllib.load(stream)
        project = config["project"]
        self.assertEqual(project["requires-python"], ">=3.11")
        self.assertEqual(
            sorted(project["dependencies"]),
            ["httpx>=0.27", "prompt_toolkit>=3.0.43", "rich>=13.7"],
        )
        for dependency in project["dependencies"]:
            self.assertRegex(dependency, r"^[a-z_]+>=[0-9]+(\.[0-9]+)*$",
                             f"dependency must be a lower bound only: {dependency}")
        self.assertEqual(project["scripts"], {
            "codeagent": "codeagent_lite.__main__:main",
            "codeagent-lite": "codeagent_lite.__main__:main",
        })
        self.assertIn("codeagent_lite.coding",
                      config["tool"]["setuptools"]["packages"])
        self.assertIn("codeagent_lite.coding.tools",
                      config["tool"]["setuptools"]["packages"])


if __name__ == "__main__":
    unittest.main()
