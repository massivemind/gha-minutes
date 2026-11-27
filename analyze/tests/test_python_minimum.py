import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).parents[2]


class PythonMinimumTests(unittest.TestCase):
    def test_declared_python_3_7_minimum_is_the_ci_runtime(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        workflow = (ROOT / ".github" / "workflows" / "test.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("Python 3.7 or newer", readme)
        self.assertIn("python-version: '3.7'", workflow)
        self.assertRegex(
            workflow,
            re.compile(r"uses: actions/setup-python@[0-9a-f]{40}(?:\s|$)"),
        )
        self.assertIn("python3 -m unittest discover -s analyze/tests", workflow)


if __name__ == "__main__":
    unittest.main()
