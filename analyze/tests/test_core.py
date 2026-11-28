import json
import pathlib
import unittest

from analyze.core import analyze_data, raw_rounded_minutes, render_report


FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "sample" / "dataset.json"
PARTIAL_RERUN_FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "partial_rerun" / "dataset.json"


class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.metrics = analyze_data(cls.data)

    def test_rounding_and_never_started(self):
        self.assertEqual(raw_rounded_minutes(self.data["jobs"][0]), 2)
        cancelled = next(job for job in self.data["jobs"] if job["name"] == "cancelled-before-runner")
        self.assertEqual(cancelled["started_at"], "2026-01-14T12:00:00Z")
        self.assertEqual(raw_rounded_minutes(cancelled), 0)
        self.assertFalse(any(row["job"] == "cancelled-before-runner"
                             for row in self.metrics["workflow_jobs"]))
        self.assertEqual(raw_rounded_minutes({
            "runner_name": "local", "labels": ["self-hosted"],
            "started_at": "2026-01-01T00:00:00Z", "completed_at": "2026-01-01T00:01:01Z",
        }), 0)

    def test_active_job_makes_report_explicitly_incomplete(self):
        data = {
            "owner": "example", "days": 1,
            "repositories": [{"full_name": "example/private", "visibility": "private"}],
            "runs": [{"repository_full_name": "example/private", "id": 9,
                      "event": "push", "created_at": "2026-01-01T00:00:00Z"}],
            "jobs": [{
                "repository_full_name": "example/private", "run_id": 9, "attempt": 1,
                "id": 901, "name": "still-running", "conclusion": None,
                "runner_name": "hosted", "started_at": "2026-01-01T00:00:00Z",
                "completed_at": None, "steps": [],
            }],
        }
        metrics = analyze_data(data)
        self.assertEqual(metrics["raw_hosted_minutes"], 0)
        self.assertEqual(metrics["incomplete_jobs"], [{
            "repo": "example/private", "run_id": 9, "attempt": 1,
            "job": "still-running", "started_at": "2026-01-01T00:00:00Z",
        }])
        report = render_report(metrics)
        self.assertIn("Report status: **INCOMPLETE**", report)
        self.assertIn("excluded from every duration and minute total", report)
        self.assertIn("still-running", report)

    def test_only_explicit_evidence_classifies_runner_provenance(self):
        timing = {
            "runner_name": "runner", "started_at": "2026-01-01T00:00:00Z",
            "completed_at": "2026-01-01T00:01:01Z",
        }
        self.assertEqual(raw_rounded_minutes({
            **timing, "runner_group_name": "GitHub Actions", "labels": ["ubuntu-latest"],
        }), 2)
        self.assertEqual(raw_rounded_minutes({
            **timing, "runner_group_name": "Private runners", "labels": ["linux"],
        }), 0)
        self.assertEqual(raw_rounded_minutes({
            **timing, "runner_group_name": "GitHub Actions", "labels": ["self-hosted", "linux"],
        }), 0)

        metrics = analyze_data({
            "owner": "example", "days": 1,
            "repositories": [{"full_name": "example/private", "visibility": "private"}],
            "runs": [{"repository_full_name": "example/private", "id": 1,
                      "event": "push", "created_at": "2026-01-01T00:00:00Z"}],
            "jobs": [{**timing, "repository_full_name": "example/private", "run_id": 1,
                      "id": 1, "name": "larger", "runner_group_name": "Private runners",
                      "labels": ["linux"]}],
        })
        self.assertEqual(metrics["raw_hosted_minutes"], 0)
        self.assertEqual(metrics["unknown_runner_minutes"], 2)
        self.assertIn("Unknown runner provenance", render_report(metrics))
        self.assertIn("pricing is not applied", render_report(metrics))

    def test_totals_and_free_dynamic_jobs(self):
        self.assertEqual(self.metrics["raw_hosted_minutes"], 23)
        self.assertEqual(self.metrics["free_dynamic_minutes"], 3)
        self.assertEqual(self.metrics["self_hosted_minutes"], 0)
        self.assertEqual(self.metrics["run_count"], 8)
        self.assertEqual(self.metrics["job_attempt_count"], 12)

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

    def test_two_workflows_on_one_head_are_not_superseded(self):
        metrics = analyze_data(self._supersession_data([
            self._run(1, workflow_id=10, head_sha="same", conclusion="failure", minute=1),
            self._run(2, workflow_id=20, head_sha="same", conclusion="success", minute=2),
            self._run(3, workflow_id=30, head_sha="old", conclusion="failure", minute=3),
            self._run(4, workflow_id=30, head_sha="new", conclusion="success", minute=4),
        ]))
        self.assertEqual(metrics["superseded"]["red_or_cancelled"], {"runs": 1, "minutes": 3})
        self.assertEqual(metrics["superseded"]["green"]["runs"], 0)

    def test_same_head_sha_is_not_superseded(self):
        metrics = analyze_data(self._supersession_data([
            self._run(1, workflow_id=10, head_sha="same", conclusion="failure", minute=1),
            self._run(2, workflow_id=10, head_sha="same", conclusion="success", minute=2),
        ]))
        self.assertEqual(metrics["superseded"]["red_or_cancelled"]["runs"], 0)

    def test_public_repository_minutes_are_free(self):
        repositories = [
            {"full_name": "example/public", "default_branch": "main", "visibility": "public"},
            {"full_name": "example/private", "default_branch": "main", "visibility": "private"},
        ]
        runs = [
            {**self._run(1, workflow_id=1, head_sha="public", conclusion="success", minute=1),
             "repository_full_name": "example/public", "event": "push", "run_attempt": 2},
            {**self._run(2, workflow_id=1, head_sha="private", conclusion="success", minute=2),
             "repository_full_name": "example/private", "event": "push"},
        ]
        jobs = [
            {**self._job("example/public", 1, 2, labels=["ubuntu-latest", "linux", "x64"]),
             "attempt": 1},
            {**self._job("example/public", 1, 2, labels=["ubuntu-latest", "linux", "x64"]),
             "attempt": 2, "id": 101},
            self._job("example/private", 2, 3, labels=["ubuntu-latest", "linux", "x64"]),
        ]
        metrics = analyze_data({"owner": "example", "days": 1, "repositories": repositories,
                                "runs": runs, "jobs": jobs})
        self.assertEqual(metrics["raw_hosted_minutes"], 3)
        self.assertEqual(metrics["public_repo_minutes"], 2)
        self.assertEqual(metrics["reruns"], {
            "runs": 1, "all_attempt_minutes": 0, "later_attempt_minutes": 0,
        })
        self.assertEqual(next(row for row in metrics["per_repo"]
                              if row["repo"] == "example/public")["minutes"], 0)
        report = render_report(metrics)
        self.assertIn("Free (public repository): 2 runner-minutes", report)
        self.assertIn("ubuntu-latest", report)
        self.assertIn("Windows ×2 and macOS ×10", report)
        self.assertIn("larger-runner", report)

    @staticmethod
    def _run(run_id, *, workflow_id, head_sha, conclusion, minute):
        return {
            "repository_full_name": "example/project", "id": run_id, "workflow_id": workflow_id,
            "name": f"Workflow {workflow_id}", "event": "pull_request", "conclusion": conclusion,
            "head_branch": "feature", "head_sha": head_sha, "run_attempt": 1,
            "created_at": f"2026-01-01T00:{minute:02d}:00Z",
        }

    @staticmethod
    def _job(repo, run_id, minutes, *, labels=None):
        return {
            "repository_full_name": repo, "run_id": run_id, "attempt": 1, "id": run_id * 100,
            "name": "test", "conclusion": "success", "runner_name": "hosted",
            "runner_group_name": "GitHub Actions", "labels": labels or ["ubuntu-latest"],
            "started_at": "2026-01-01T00:00:00Z",
            "completed_at": f"2026-01-01T00:{minutes:02d}:00Z", "steps": [],
        }

    @classmethod
    def _supersession_data(cls, runs):
        return {
            "owner": "example", "days": 1,
            "repositories": [{"full_name": "example/project", "default_branch": "main",
                              "visibility": "private"}],
            "runs": runs,
            "jobs": [cls._job("example/project", run["id"], run["id"]) for run in runs],
        }

    def test_sibling_minutes_after_failure(self):
        self.assertEqual(self.metrics["sibling_gross_minutes"], 2)
        self.assertEqual(self.metrics["sibling_canceller_minutes"], 1)
        self.assertEqual(self.metrics["sibling_net_upper_bound"], 1)
        self.assertEqual(self.metrics["sibling_runs"], [
            {"repo": "example/project", "run_id": 3, "attempt": 1,
             "gross_minutes": 2, "minimum_canceller_minutes": 1,
             "net_upper_bound": 1}
        ])

    def test_rerun_attempt(self):
        self.assertEqual(self.metrics["reruns"], {
            "runs": 1, "all_attempt_minutes": 3, "later_attempt_minutes": 2
        })

    def test_partial_rerun_carried_job_is_billed_once(self):
        data = json.loads(PARTIAL_RERUN_FIXTURE.read_text(encoding="utf-8"))
        metrics = analyze_data(data)
        self.assertEqual(metrics["raw_hosted_minutes"], 4)
        self.assertEqual(metrics["reruns"], {
            "runs": 1, "all_attempt_minutes": 4, "later_attempt_minutes": 2,
        })
        test = next(row for row in metrics["workflow_jobs"] if row["job"] == "test")
        self.assertEqual(test["billed"], 2)

    def test_sibling_waste_counts_only_raw_hosted_minutes(self):
        repositories = [
            {"full_name": "example/private", "visibility": "private"},
            {"full_name": "example/public", "visibility": "public"},
        ]
        runs = []
        jobs = []
        cases = (
            (1, "example/private", "push", ["ubuntu-latest"], 2),
            (2, "example/public", "push", ["ubuntu-latest"], 0),
            (3, "example/private", "dynamic", ["ubuntu-latest"], 0),
            (4, "example/private", "push", ["self-hosted"], 0),
        )
        for run_id, repo, event, labels, _expected in cases:
            runs.append({"repository_full_name": repo, "id": run_id, "event": event,
                         "created_at": "2026-01-01T00:00:00Z"})
            jobs.extend([
                {**self._job(repo, run_id, 1, labels=labels), "id": run_id * 100,
                 "name": "fails", "conclusion": "failure"},
                {**self._job(repo, run_id, 3, labels=labels), "id": run_id * 100 + 1,
                 "name": "sibling"},
            ])
        metrics = analyze_data({"owner": "example", "days": 1,
                                "repositories": repositories, "runs": runs, "jobs": jobs})
        self.assertEqual(metrics["sibling_net_upper_bound"], 1)
        self.assertEqual(metrics["sibling_runs"], [
            {"repo": "example/private", "run_id": 1, "attempt": 1,
             "gross_minutes": 2, "minimum_canceller_minutes": 1,
             "net_upper_bound": 1},
        ])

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
