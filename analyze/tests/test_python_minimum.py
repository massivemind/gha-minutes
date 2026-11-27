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
        self.assertIn("runs-on: ubuntu-22.04", workflow)
        self.assertIn("python-version: '3.7'", workflow)
        self.assertIn("runs-on: ubuntu-latest", workflow)
        self.assertIn("python-version: '3.x'", workflow)
        setup_python = re.compile(
            r"uses: actions/setup-python@[0-9a-f]{40}(?:\s|$)"
        )
        self.assertEqual(len(setup_python.findall(workflow)), 2)
        self.assertEqual(workflow.count("timeout-minutes: 5"), 2)
        self.assertEqual(
            workflow.count("python3 -m unittest discover -s analyze/tests"), 2
        )


if __name__ == "__main__":
    unittest.main()
