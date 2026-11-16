import io
import unittest
import urllib.error
from unittest import mock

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


if __name__ == "__main__":
    unittest.main()
