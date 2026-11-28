import contextlib
import io
import os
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

    def test_saved_dataset_and_report_ignore_permissive_umask(self):
        data = {
            "owner": "example", "days": 1, "repositories": [], "runs": [], "jobs": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save_dir = root / "saved"
            output = root / "report.md"
            output.write_text("old\n", encoding="utf-8")
            output.chmod(0o666)
            old_umask = os.umask(0)
            try:
                cli._save(save_dir, data)
                self.assertEqual(
                    cli.main(["--from-dir", str(save_dir), "--output", str(output)]), 0
                )
            finally:
                os.umask(old_umask)
            self.assertEqual(save_dir.stat().st_mode & 0o777, 0o700)
            self.assertEqual((save_dir / "dataset.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)

    def test_existing_save_directory_mode_is_preserved_and_reported(self):
        data = {
            "owner": "example", "days": 1, "repositories": [], "runs": [], "jobs": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            save_dir = Path(directory) / "existing"
            save_dir.mkdir(mode=0o777)
            save_dir.chmod(0o777)
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                cli._save(save_dir, data)
            self.assertEqual(save_dir.stat().st_mode & 0o777, 0o777)
            self.assertEqual((save_dir / "dataset.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual(
                stderr.getvalue(),
                f"Using existing save directory without changing its mode: {save_dir}\n",
            )


if __name__ == "__main__":
    unittest.main()
