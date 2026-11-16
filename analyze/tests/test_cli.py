import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from analyze import cli
from analyze.github import RateLimitExhausted


class CliTests(unittest.TestCase):
    def test_exhausted_rate_limit_exits_with_clear_message(self):
        with mock.patch.object(cli, "resolve_token", return_value="not-a-real-token"), \
             mock.patch.object(cli, "collect", side_effect=RateLimitExhausted(120)):
            with self.assertRaisesRegex(SystemExit, "rate limit remained exhausted.*reset"):
                cli.main(["example"])

    def test_skipped_repository_prints_one_line_and_report_lists_it(self):
        data = {
            "owner": "example", "days": 1, "repositories": [], "runs": [], "jobs": [],
            "skipped_repositories": [{"full_name": "example/blocked", "http_status": 404}],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.md"
            stderr = io.StringIO()
            with mock.patch.object(cli, "resolve_token", return_value="not-a-real-token"), \
                 mock.patch.object(cli, "collect", return_value=data), \
                 contextlib.redirect_stderr(stderr):
                self.assertEqual(cli.main(["example", "--output", str(output)]), 0)
            self.assertEqual(stderr.getvalue(), "Skipped example/blocked (HTTP 404).\n")
            self.assertIn("example/blocked", output.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
