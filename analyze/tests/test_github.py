import io
import datetime as dt
import unittest
import urllib.error
from unittest import mock

from analyze import github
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

    def test_rate_limit_uses_retry_after_without_printing_headers(self):
        delays = []
        client = GitHubClient("not-a-real-token", sleep=delays.append)
        limited = urllib.error.HTTPError(
            f"{API}/item", 429, "rate limited", {"Retry-After": "2"}, None
        )
        response = io.BytesIO(b'{"ok": true}')
        response.headers = {}
        with mock.patch("urllib.request.urlopen", side_effect=[limited, response]):
            self.assertEqual(client.get("/item"), {"ok": True})
        self.assertEqual(delays, [2])

    def test_busy_day_is_split_below_workflow_run_cap(self):
        class BusyClient:
            def __init__(self):
                self.calls = []

            def paginate_counted(self, path, key):
                self.calls.append(path)
                if len(self.calls) == 1:
                    return ([{"id": number} for number in range(1000)], 1500)
                if len(self.calls) == 2:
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
        self.assertEqual(len(client.calls), 3)
        self.assertTrue(all("created=" in call for call in client.calls))

    def test_split_ranges_must_reconcile_to_parent_total(self):
        client = mock.Mock()
        client.paginate_counted.side_effect = [
            ([{"id": number} for number in range(1000)], 1500),
            ([{"id": 1}], 1),
            ([{"id": 2}], 1),
        ]
        with self.assertRaisesRegex(RuntimeError, "split ranges fetched 2 of 1500"):
            github._workflow_runs_for_window(
                client, "example/project",
                dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
                dt.datetime(2026, 1, 1, 23, 59, 59, tzinfo=dt.timezone.utc),
            )

    def test_incomplete_terminal_range_fails_loudly(self):
        client = mock.Mock()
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
            def paginate_counted(self, path, key):
                if "example/blocked" in path:
                    raise github.GitHubAPIError(403)
                return ([], 0)

        data = github.collect(CollectionClient(), "example", 1)
        self.assertEqual(data["skipped_repositories"], [
            {"full_name": "example/blocked", "http_status": 403}
        ])
        self.assertEqual(data["repositories"], [
            {"full_name": "example/open", "default_branch": "trunk", "visibility": "public"}
        ])


if __name__ == "__main__":
    unittest.main()
