import json
import pathlib
import unittest

from analyze.core import analyze_data, billed_minutes, render_report


FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "sample" / "dataset.json"


class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.metrics = analyze_data(cls.data)

    def test_rounding_and_never_started(self):
        self.assertEqual(billed_minutes(self.data["jobs"][0]), 2)
        self.assertEqual(billed_minutes(self.data["jobs"][1]), 0)
        self.assertEqual(billed_minutes({
            "runner_name": "local", "labels": ["self-hosted"],
            "started_at": "2026-01-01T00:00:00Z", "completed_at": "2026-01-01T00:01:01Z",
        }), 0)

    def test_totals_and_free_dynamic_jobs(self):
        self.assertEqual(self.metrics["billed_minutes"], 23)
        self.assertEqual(self.metrics["free_dynamic_minutes"], 3)
        self.assertEqual(self.metrics["self_hosted_minutes"], 0)
        self.assertEqual(self.metrics["run_count"], 8)
        self.assertEqual(self.metrics["job_attempt_count"], 11)

    def test_per_repository(self):
        self.assertEqual(self.metrics["per_repo"], [
            {"repo": "example/project", "runs": 8, "minutes": 23}
        ])

    def test_per_workflow_job_median_and_p90(self):
        test = next(row for row in self.metrics["workflow_jobs"] if row["job"] == "test")
        self.assertEqual(test["count"], 8)
        self.assertGreater(test["p90"], test["median"])

    def test_per_trigger(self):
        triggers = {row["trigger"]: row for row in self.metrics["per_trigger"]}
        self.assertEqual(triggers["push to default branch"]["minutes"], 3)
        self.assertEqual(triggers["Dependabot updater (free)"]["minutes"], 0)

    def test_per_day(self):
        self.assertEqual(self.metrics["per_day"]["2026-01-08"], 6)
        self.assertEqual(self.metrics["per_day"]["2026-01-13"], 0)

    def test_green_job_growth_by_week(self):
        test = next(row for row in self.metrics["growth"] if row["job"] == "test")
        self.assertGreater(test["ratio"], 1.0)
        self.assertEqual(len(test["weeks"]), 3)

    def test_slowest_steps(self):
        suite = next(row for row in self.metrics["slow_steps"] if row["step"] == "suite")
        self.assertEqual(suite["count"], 7)
        self.assertGreater(suite["max"], 3.0)

    def test_main_tree_matching_green_pr(self):
        self.assertEqual(len(self.metrics["main_retests"]), 1)
        self.assertEqual(self.metrics["main_retests"][0]["run_id"], 2)
        self.assertEqual(self.metrics["main_retests"][0]["source_run_id"], 1)
        self.assertEqual(self.metrics["main_retests"][0]["minutes"], 3)
        self.assertEqual(self.metrics["main_retest_candidates"], [])
        self.assertEqual(self.metrics["unresolved_pr_trees"], 4)

    def test_superseded_pr_runs(self):
        self.assertEqual(self.metrics["superseded"]["red_or_cancelled"], {"runs": 1, "minutes": 6})
        self.assertEqual(self.metrics["superseded"]["green"], {"runs": 1, "minutes": 2})

    def test_sibling_minutes_after_failure(self):
        self.assertEqual(self.metrics["sibling_minutes"], 2)
        self.assertEqual(self.metrics["sibling_runs"], [
            {"repo": "example/project", "run_id": 3, "attempt": 1, "minutes": 2}
        ])

    def test_rerun_attempt(self):
        self.assertEqual(self.metrics["reruns"], {
            "runs": 1, "all_attempt_minutes": 3, "later_attempt_minutes": 2
        })

    def test_projection_at_current_durations(self):
        self.assertEqual(self.metrics["projection_total"], 21)
        self.assertEqual(self.metrics["projection"][0]["current_median"], 3)

    def test_markdown_contains_every_section(self):
        report = render_report(self.metrics)
        for heading in (
            "Per repository", "Per workflow and job", "Per trigger", "Per day",
            "Growth of green-job medians", "Slowest steps", "Repeated and avoidable work",
            "Projection at today's durations",
        ):
            self.assertIn(heading, report)


if __name__ == "__main__":
    unittest.main()
