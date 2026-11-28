import io
import datetime as dt
import unittest
import urllib.error
import urllib.request
from unittest import mock

from analyze import github
from analyze.core import analyze_data
from analyze.github import API, GitHubClient


class FakeClient(GitHubClient):
    def __init__(self):
        super().__init__("not-a-real-token")
        self.calls = []

    def _request(self, url):
        self.calls.append(url)
        if url.endswith("page=1"):
            return ({"workflow_runs": [{"id": 1}]}, {"Link": f'<{API}/items?page=2>; rel="next"'})
        return ({"workflow_runs": [{"id": 2}]}, {})


class GitHubClientTests(unittest.TestCase):
    def test_pagination_follows_all_pages(self):
        client = FakeClient()
        rows = client.paginate("/items?page=1", key="workflow_runs")
        self.assertEqual(rows, [{"id": 1}, {"id": 2}])
        self.assertEqual(client.calls, [f"{API}/items?page=1", f"{API}/items?page=2"])

    def test_pagination_rejects_cross_origin_next_link(self):
        client = FakeClient()
        client._request = lambda url: ([{"id": 1}], {"Link": '<https://example.test/page=2>; rel="next"'})
        with self.assertRaisesRegex(RuntimeError, "cross-origin"):
            client.paginate("/items?page=1")

    def test_counted_pagination_asserts_total_unique_ids_and_normalizes_headers(self):
        client = GitHubClient("not-a-real-token")
        client._request = lambda url: ({
            "total_count": 101,
            "jobs": [{"id": number} for number in range(100)],
        }, {})
        with self.assertRaisesRegex(RuntimeError, "fetched 100 of 101"):
            client.paginate_counted("/jobs", key="jobs")

        pages = iter([
            ({"total_count": 2, "jobs": [{"id": 1}]},
             {"link": f'<{API}/jobs?page=2>; rel="next"'}),
            ({"total_count": 2, "jobs": [{"id": 2}]}, {}),
        ])
        client._request = lambda url: next(pages)
        self.assertEqual(client.paginate_counted("/jobs?page=1", key="jobs"),
                         ([{"id": 1}, {"id": 2}], 2))

        client._request = lambda url: ({
            "total_count": 2, "jobs": [{"id": 7}, {"id": 7}],
        }, {})
        with self.assertRaisesRegex(RuntimeError, "1 unique ids of 2"):
            client.paginate_counted("/jobs", key="jobs")

    def test_rate_limit_uses_retry_after_without_printing_headers(self):
        delays = []
        client = GitHubClient("not-a-real-token", sleep=delays.append)
        limited = urllib.error.HTTPError(
            f"{API}/item", 429, "rate limited", {"Retry-After": "2"}, None
        )
        response = io.BytesIO(b'{"ok": true}')
        response.headers = {}
        with mock.patch.object(client._opener, "open", side_effect=[limited, response]):
            self.assertEqual(client.get("/item"), {"ok": True})
        self.assertEqual(delays, [2])

    def test_exhausted_rate_limit_is_distinct_from_access_error(self):
        delays = []
        client = GitHubClient("not-a-real-token", sleep=delays.append, now=lambda: 100)
        limited = urllib.error.HTTPError(
            f"{API}/item", 403, "rate limited",
            {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "120"}, None,
        )
        with mock.patch.object(client._opener, "open", side_effect=[limited] * 4):
            with self.assertRaisesRegex(github.RateLimitExhausted, "reset") as raised:
                client.get("/item")
        self.assertEqual(raised.exception.reset_at, 120)
        self.assertEqual(delays, [21, 21, 21])

    def test_exhausted_secondary_rate_limit_with_retry_after_is_distinct(self):
        delays = []
        client = GitHubClient("not-a-real-token", sleep=delays.append)
        limited = urllib.error.HTTPError(
            f"{API}/item", 403, "secondary rate limited", {"Retry-After": "2"}, None,
        )
        with mock.patch.object(client._opener, "open", side_effect=[limited] * 4):
            with self.assertRaises(github.RateLimitExhausted):
                client.get("/item")
        self.assertEqual(delays, [2, 2, 2])

    def test_secondary_rate_limit_body_is_distinct_without_retry_header(self):
        delays = []
        client = GitHubClient("not-a-real-token", sleep=delays.append)
        limited = [
            urllib.error.HTTPError(
                f"{API}/item", 403, "forbidden", {},
                io.BytesIO(b'{"message":"You have exceeded a secondary rate limit."}'),
            )
            for _ in range(4)
        ]
        with mock.patch.object(client._opener, "open", side_effect=limited):
            with self.assertRaises(github.RateLimitExhausted):
                client.get("/item")
        self.assertEqual(delays, [1, 1, 1])

    def test_redirects_are_same_origin_https_only_and_keep_auth_local(self):
        handler_class = getattr(github, "SameOriginHTTPSRedirect",
                                urllib.request.HTTPRedirectHandler)
        unsafe_redirect = getattr(github, "UnsafeRedirect", RuntimeError)
        handler = handler_class()
        request = urllib.request.Request(
            f"{API}/repos/example/project",
            headers={"Authorization": "Bearer fixture-value"},
        )
        redirected = handler.redirect_request(
            request, None, 302, "Found", {},
            f"{API}/repos/example/project/actions",
        )
        self.assertEqual(redirected.full_url,
                         f"{API}/repos/example/project/actions")
        self.assertEqual(redirected.get_header("Authorization"),
                         "Bearer fixture-value")
        for destination in (
            "https://example.test/collect",
            "http://api.github.com/collect",
            "https://api.github.com:8443/collect",
        ):
            with self.subTest(destination=destination):
                with self.assertRaises(unsafe_redirect):
                    handler.redirect_request(
                        request, None, 302, "Found", {}, destination
                    )

    def test_busy_day_is_split_below_workflow_run_cap(self):
        class BusyClient:
            def __init__(self):
                self.calls = []

            def counted_total(self, path, key):
                self.calls.append(path)
                if len(self.calls) == 1:
                    return 1500
                if len(self.calls) == 2:
                    return 750
                return 750

            def paginate_counted(self, path, key):
                self.calls.append(path)
                if len(self.calls) == 3:
                    return ([{"id": number} for number in range(750)], 750)
                return ([{"id": number} for number in range(750, 1500)], 750)

        client = BusyClient()
        rows = github._workflow_runs_for_window(
            client, "example/project",
            dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
            dt.datetime(2026, 1, 1, 23, 59, 59, tzinfo=dt.timezone.utc),
        )
        self.assertEqual(len(rows), 1500)
        self.assertEqual(len({row["id"] for row in rows}), 1500)
        self.assertEqual(len(client.calls), 5)
        self.assertTrue(all("created=" in call for call in client.calls))
        self.assertTrue(all("per_page=1" in call for call in client.calls[:2]))
        self.assertNotIn("per_page=100", client.calls[0])

    def test_split_ranges_must_reconcile_to_parent_total(self):
        client = mock.Mock()
        client.counted_total.side_effect = [1500, 1, 1]
        client.paginate_counted.side_effect = [([{"id": 1}], 1), ([{"id": 2}], 1)]
        with self.assertRaisesRegex(RuntimeError, "split ranges fetched 2 of 1500"):
            github._workflow_runs_for_window(
                client, "example/project",
                dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
                dt.datetime(2026, 1, 1, 23, 59, 59, tzinfo=dt.timezone.utc),
            )

    def test_incomplete_terminal_range_fails_loudly(self):
        client = mock.Mock()
        client.counted_total.return_value = 2
        client.paginate_counted.return_value = ([{"id": 1}], 2)
        with self.assertRaisesRegex(RuntimeError, "fetched 1 of 2"):
            github._workflow_runs_for_window(
                client, "example/project",
                dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
                dt.datetime(2026, 1, 1, 0, 0, 1, tzinfo=dt.timezone.utc),
            )

    @mock.patch("analyze.github._repositories")
    def test_unreadable_repository_is_skipped_and_visibility_is_saved(self, repositories):
        repositories.return_value = [
            {"full_name": "example/blocked", "default_branch": "main", "visibility": "private"},
            {"full_name": "example/open", "default_branch": "trunk", "visibility": "public"},
        ]

        class CollectionClient:
            def counted_total(self, path, key):
                if "example/blocked" in path:
                    raise github.GitHubAPIError(403)
                return 0

            def paginate_counted(self, path, key):
                return ([], 0)

        data = github.collect(CollectionClient(), "example", 1)
        self.assertEqual(data["skipped_repositories"], [
            {"full_name": "example/blocked", "http_status": 403}
        ])
        self.assertEqual(data["repositories"], [
            {"full_name": "example/open", "default_branch": "trunk", "visibility": "public"}
        ])

    @mock.patch("analyze.github._repositories")
    def test_only_access_statuses_are_skipped(self, repositories):
        repositories.return_value = [{"full_name": "example/blocked"}]
        for status in (401, 403, 404):
            with self.subTest(status=status):
                client = mock.Mock()
                client.counted_total.side_effect = github.GitHubAPIError(status)
                data = github.collect(client, "example", 1)
                self.assertEqual(data["skipped_repositories"][0]["http_status"], status)
        client = mock.Mock()
        client.counted_total.side_effect = github.GitHubAPIError(500)
        with self.assertRaises(github.GitHubAPIError):
            github.collect(client, "example", 1)

    @mock.patch("analyze.github._repositories")
    def test_rate_limit_exhaustion_is_never_skipped(self, repositories):
        repositories.return_value = [{"full_name": "example/project"}]
        client = mock.Mock()
        client.counted_total.side_effect = github.RateLimitExhausted(120)
        with self.assertRaises(github.RateLimitExhausted):
            github.collect(client, "example", 1)

    @mock.patch("analyze.github._repositories")
    def test_missing_visibility_is_saved_as_unknown(self, repositories):
        repositories.return_value = [{"full_name": "example/project", "default_branch": "main"}]
        client = mock.Mock()
        client.counted_total.return_value = 0
        client.paginate_counted.return_value = ([], 0)
        data = github.collect(client, "example", 1)
        self.assertEqual(data["repositories"][0]["visibility"], "unknown")
        data["runs"] = [{"repository_full_name": "example/project", "id": 1,
                         "event": "push", "created_at": "2026-01-01T00:00:00Z"}]
        data["jobs"] = [{"repository_full_name": "example/project", "run_id": 1,
                         "id": 1, "name": "test", "runner_name": "hosted",
                         "runner_group_name": "GitHub Actions",
                         "started_at": "2026-01-01T00:00:00Z",
                         "completed_at": "2026-01-01T00:01:00Z"}]
        self.assertEqual(analyze_data(data)["raw_hosted_minutes"], 1)

    @mock.patch("analyze.github._repositories")
    def test_rerun_attempt_uses_its_own_window_and_day(self, repositories):
        repositories.return_value = [{
            "full_name": "example/project", "default_branch": "main",
            "visibility": "private",
        }]

        class RerunClient:
            def __init__(self):
                self.run_query = ""

            def counted_total(self, path, key):
                self.run_query = path
                return 1

            def paginate_counted(self, path, key):
                if key == "jobs":
                    attempt = 2 if "/attempts/2/" in path else 1
                    day = "2026-11-02" if attempt == 2 else "2026-10-31"
                    jobs = [{
                        "id": 1000 + attempt, "name": "test", "conclusion": "success",
                        "runner_name": "hosted", "runner_group_name": "GitHub Actions",
                        "started_at": f"{day}T12:00:00Z",
                        "completed_at": f"{day}T12:01:01Z", "steps": [],
                    }]
                    return jobs, 1
                return ([{
                    "id": 42, "name": "CI", "event": "push", "conclusion": "success",
                    "run_attempt": 2, "created_at": "2026-10-31T12:00:00Z",
                    "updated_at": "2026-11-02T12:01:01Z",
                }], 1)

        client = RerunClient()
        data = github.collect(
            client, "example", 2,
            now=dt.datetime(2026, 11, 3, tzinfo=dt.timezone.utc),
        )
        self.assertIn("created=2026-10-02", client.run_query)
        self.assertNotIn("created=2020-01-01", client.run_query)
        self.assertEqual(data["runs"][0]["included_attempts"], [2])
        self.assertEqual([job["attempt"] for job in data["jobs"]], [2])
        metrics = analyze_data(data)
        self.assertEqual(metrics["per_day"], {"2026-11-02": 2})
        self.assertEqual(metrics["reruns"]["later_attempt_minutes"], 2)

    @mock.patch("analyze.github._repositories")
    def test_partial_rerun_excludes_carried_jobs_from_attempt_window(self, repositories):
        repositories.return_value = [{
            "full_name": "example/project", "default_branch": "main",
            "visibility": "private",
        }]

        def job(job_id, name, start, end, conclusion="success"):
            return {
                "id": job_id, "name": name, "conclusion": conclusion,
                "runner_name": "hosted", "runner_group_name": "GitHub Actions",
                "labels": ["ubuntu-latest"], "started_at": start,
                "completed_at": end, "steps": [],
            }

        class PartialRerunClient:
            def counted_total(self, path, key):
                return 1

            def paginate_counted(self, path, key):
                if key != "jobs":
                    return ([{
                        "id": 42, "name": "CI", "event": "push",
                        "conclusion": "success", "run_attempt": 2,
                        "created_at": "2026-10-31T12:00:00Z",
                        "run_started_at": "2026-11-02T09:00:00Z",
                        "updated_at": "2026-11-02T10:01:00Z",
                        "head_branch": "main",
                    }], 1)
                lint = job(
                    11, "lint", "2026-10-31T12:00:00Z",
                    "2026-10-31T12:02:00Z",
                )
                if "/attempts/1/" in path:
                    return ([
                        lint,
                        job(
                            12, "test", "2026-10-31T12:00:00Z",
                            "2026-10-31T12:30:00Z", "failure",
                        ),
                    ], 2)
                return ([
                    lint,
                    job(
                        22, "test", "2026-11-02T09:00:00Z",
                        "2026-11-02T10:01:00Z",
                    ),
                ], 2)

        data = github.collect(
            PartialRerunClient(), "example", 2,
            now=dt.datetime(2026, 11, 3, tzinfo=dt.timezone.utc),
        )
        self.assertEqual(data["runs"][0]["included_attempts"], [2])
        self.assertEqual(
            {job["id"]: job["attempt_started_at"] for job in data["jobs"]},
            {11: "2026-10-31T12:00:00Z", 22: "2026-11-02T09:00:00Z"},
        )
        self.assertTrue(data["jobs"][0]["carried_from_earlier_attempt"])
        self.assertFalse(data["jobs"][1]["carried_from_earlier_attempt"])
        metrics = analyze_data(data)
        self.assertEqual(metrics["raw_hosted_minutes"], 61)
        self.assertEqual(metrics["per_day"], {"2026-11-02": 61})

    @mock.patch("analyze.github._repositories")
    def test_untimed_rerun_flags_only_untimed_job_incomplete(self, repositories):
        repositories.return_value = [{
            "full_name": "example/project", "default_branch": "main",
            "visibility": "private",
        }]

        def job(job_id, name, start, end, conclusion="success", runner="hosted"):
            return {
                "id": job_id, "name": name, "conclusion": conclusion,
                "runner_name": runner,
                "runner_group_name": "GitHub Actions" if runner else None,
                "labels": ["ubuntu-latest"] if runner else [],
                "started_at": start, "completed_at": end, "steps": [],
            }

        lint = job(
            11, "lint", "2026-10-31T12:00:00Z", "2026-10-31T12:02:00Z"
        )

        class UntimedRerunClient:
            def counted_total(self, path, key):
                return 1

            def paginate_counted(self, path, key):
                if key != "jobs":
                    return ([{
                        "id": 42, "name": "CI", "event": "push",
                        "conclusion": None, "run_attempt": 2,
                        "created_at": "2026-10-31T12:00:00Z",
                        "run_started_at": "2026-11-02T09:00:00Z",
                        "updated_at": "2026-11-02T09:00:00Z",
                        "head_branch": "main",
                    }], 1)
                if "/attempts/1/" in path:
                    return ([
                        lint,
                        job(
                            12, "test", "2026-10-31T12:00:00Z",
                            "2026-10-31T12:30:00Z", "failure",
                        ),
                    ], 2)
                return ([
                    lint,
                    job(22, "test", None, None, conclusion=None, runner=None),
                ], 2)

        data = github.collect(
            UntimedRerunClient(), "example", 2,
            now=dt.datetime(2026, 11, 3, tzinfo=dt.timezone.utc),
        )
        self.assertEqual(data["runs"][0]["included_attempts"], [2])
        self.assertEqual(
            {job["name"]: job["attempt_timestamps_missing"] for job in data["jobs"]},
            {"lint": False, "test": True},
        )
        metrics = analyze_data(data)
        self.assertEqual(
            [(row["job"], row["attempt"]) for row in metrics["incomplete_jobs"]],
            [("test", 2)],
        )
        self.assertEqual(metrics["raw_hosted_minutes"], 0)

    @mock.patch("analyze.github._repositories")
    def test_timestamp_less_attempt_is_retained_as_incomplete(self, repositories):
        repositories.return_value = [{
            "full_name": "example/project", "default_branch": "main",
            "visibility": "private",
        }]

        class QueuedClient:
            def counted_total(self, path, key):
                return 1

            def paginate_counted(self, path, key):
                if key == "jobs":
                    return ([{
                        "id": 901, "name": "queued", "conclusion": None,
                        "runner_name": None, "runner_group_name": None,
                        "labels": [], "started_at": None, "completed_at": None,
                        "steps": [],
                    }], 1)
                return ([{
                    "id": 9, "name": "CI", "event": "push",
                    "conclusion": None, "run_attempt": 1,
                    "created_at": "2026-11-02T12:00:00Z",
                    "updated_at": "2026-11-02T12:01:00Z",
                    "head_branch": "main",
                }], 1)

        data = github.collect(
            QueuedClient(), "example", 2,
            now=dt.datetime(2026, 11, 3, tzinfo=dt.timezone.utc),
        )
        self.assertEqual(data["runs"][0]["included_attempts"], [1])
        self.assertEqual([job["id"] for job in data["jobs"]], [901])
        metrics = analyze_data(data)
        self.assertEqual(metrics["incomplete_jobs"][0]["job"], "queued")


if __name__ == "__main__":
    unittest.main()
