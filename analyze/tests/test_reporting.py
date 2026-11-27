import json
import pathlib
import unittest

from analyze.core import analyze_data, render_report


FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "sample" / "dataset.json"


class ReportingTests(unittest.TestCase):
    def test_report_labels_raw_minutes_not_paid_or_multiplied(self):
        metrics = analyze_data(json.loads(FIXTURE.read_text(encoding="utf-8")))
        report = render_report(metrics)
        self.assertIn("Raw rounded hosted runner time", report)
        self.assertIn("sum(ceil(job seconds / 60))", report)
        self.assertIn("Windows ×2 and macOS ×10", report)
        self.assertIn("paid overage are not calculated", report)
        self.assertNotIn("Estimated billed time", report)
        self.assertNotIn("Billed minutes", report)

    def test_unknown_runner_provenance_is_never_hosted_or_free(self):
        timing = {
            "runner_name": "runner", "started_at": "2026-01-01T00:00:00Z",
            "completed_at": "2026-01-01T00:01:01Z", "steps": [],
        }
        repositories = [
            {"full_name": "example/private", "visibility": "private"},
            {"full_name": "example/public", "visibility": "public"},
        ]
        runs = [
            {"repository_full_name": repo["full_name"], "id": index, "event": "push",
             "created_at": "2026-01-01T00:00:00Z"}
            for index, repo in enumerate(repositories, 1)
        ]
        jobs = [
            {**timing, "repository_full_name": "example/private", "run_id": 1, "id": 11,
             "attempt": 1, "name": "private-unknown", "runner_group_name": "Private runners"},
            {**timing, "repository_full_name": "example/public", "run_id": 2, "id": 21,
             "attempt": 1, "name": "public-unknown", "runner_group_name": "Large runners"},
            {**timing, "repository_full_name": "example/public", "run_id": 2, "id": 22,
             "attempt": 1, "name": "public-larger", "runner_group_name": "Large runners",
             "runner_provenance": "larger-hosted"},
        ]
        metrics = analyze_data({
            "owner": "example", "days": 1, "repositories": repositories,
            "runs": runs, "jobs": jobs,
        })
        raw_total = metrics.get("raw_hosted_minutes", metrics.get("billed_minutes"))
        self.assertEqual(raw_total, 0)
        self.assertEqual(metrics["public_repo_minutes"], 0)
        self.assertEqual(metrics.get("unknown_runner_minutes", 0), 4)
        self.assertEqual(metrics.get("larger_hosted_minutes", 0), 2)
        self.assertEqual(len(metrics.get("unknown_runners", [])), 2)
        report = render_report(metrics)
        self.assertIn("excluded from all hosted/free totals", report)
        self.assertIn("private-unknown", report)
        self.assertIn("public-unknown", report)


if __name__ == "__main__":
    unittest.main()
