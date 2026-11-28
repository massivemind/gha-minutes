"""Small read-only GitHub REST client and collector."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request


API = "https://api.github.com"
NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')
WORKFLOW_RUN_CAP = 1000
RERUN_LOOKBACK_DAYS = 30


class GitHubAPIError(RuntimeError):
    """A sanitized GitHub API error that retains only the HTTP status."""

    def __init__(self, status: int):
        self.status = status
        super().__init__(f"GitHub API request failed with HTTP {status}")


class RateLimitExhausted(RuntimeError):
    """Bounded retries ended while GitHub still reported a rate limit."""

    def __init__(self, reset_at: int | None = None):
        self.reset_at = reset_at
        if reset_at is None:
            message = "GitHub API rate limit remained exhausted after retries"
        else:
            reset = dt.datetime.fromtimestamp(reset_at, tz=dt.timezone.utc)
            message = (
                "GitHub API rate limit remained exhausted after retries; "
                f"reset reported for {reset:%d.%m.%Y %H:%M UTC}"
            )
        super().__init__(message)


class UnsafeRedirect(RuntimeError):
    """A redirect would leave the original same-origin HTTPS boundary."""


def _https_origin(url: str) -> tuple[str, str, int] | None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.casefold() != "https" or not parsed.hostname:
        return None
    try:
        port = parsed.port or 443
    except ValueError:
        return None
    return parsed.scheme.casefold(), parsed.hostname.casefold(), port


class SameOriginHTTPSRedirect(urllib.request.HTTPRedirectHandler):
    """Permit redirects only inside the exact original HTTPS origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        destination = urllib.parse.urljoin(req.full_url, newurl)
        if _https_origin(req.full_url) != _https_origin(destination):
            raise UnsafeRedirect("refusing a cross-origin or non-HTTPS API redirect")
        return super().redirect_request(req, fp, code, msg, headers, destination)


def resolve_token() -> str:
    """Get a token without logging it."""
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        return token.strip()
    try:
        result = subprocess.run(
            ["gh", "auth", "token"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            "No token found. Set GH_TOKEN or GITHUB_TOKEN, or sign in with gh."
        ) from exc
    token = result.stdout.strip()
    if not token:
        raise SystemExit("gh auth token returned no token")
    return token


class GitHubClient:
    """GET-only client with pagination and bounded rate-limit backoff."""

    def __init__(self, token: str, *, sleep=time.sleep, now=time.time):
        self._token = token
        self._sleep = sleep
        self._now = now
        self._opener = urllib.request.build_opener(SameOriginHTTPSRedirect())

    def _request(self, url: str) -> tuple[object, dict[str, str]]:
        if not url.startswith(API + "/"):
            raise ValueError("refusing a non-GitHub API URL")
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "User-Agent": "gha-minutes-read-only-analyzer",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            method="GET",
        )
        for attempt in range(4):
            try:
                with self._opener.open(request, timeout=30) as response:
                    return json.load(response), dict(response.headers.items())
            except urllib.error.HTTPError as exc:
                headers = dict(exc.headers.items()) if exc.headers else {}
                lower_headers = {key.casefold(): value for key, value in headers.items()}
                body = b""
                if exc.code == 403 and exc.fp is not None:
                    try:
                        body = exc.read(4096).lower()
                    except OSError:
                        body = b""
                secondary_limit = (
                    b"secondary rate limit" in body or b"abuse detection" in body
                )
                limited = exc.code == 429 or (
                    exc.code == 403 and (
                        lower_headers.get("x-ratelimit-remaining") == "0"
                        or "retry-after" in lower_headers
                        or secondary_limit
                    )
                )
                if not limited:
                    raise GitHubAPIError(exc.code) from None
                reset_value = lower_headers.get("x-ratelimit-reset", "")
                reset_at = int(reset_value) if reset_value.isdigit() else None
                if attempt == 3:
                    raise RateLimitExhausted(reset_at) from None
                retry = lower_headers.get("retry-after")
                if retry and retry.isdigit():
                    delay = int(retry)
                else:
                    delay = max(1, (reset_at or 0) - int(self._now()) + 1)
                self._sleep(min(delay, 60))
        raise AssertionError("unreachable")

    def get(self, path_or_url: str) -> object:
        url = path_or_url if path_or_url.startswith("https://") else API + path_or_url
        data, _ = self._request(url)
        return data

    def paginate(self, path_or_url: str, key: str | None = None) -> list[dict]:
        url = path_or_url if path_or_url.startswith("https://") else API + path_or_url
        output: list[dict] = []
        seen: set[str] = set()
        while url:
            if url in seen:
                raise RuntimeError("GitHub pagination loop detected")
            seen.add(url)
            data, headers = self._request(url)
            page = data.get(key, []) if key and isinstance(data, dict) else data
            if not isinstance(page, list):
                raise RuntimeError("unexpected GitHub pagination response")
            output.extend(page)
            lower_headers = {key.casefold(): value for key, value in headers.items()}
            match = NEXT_RE.search(lower_headers.get("link", ""))
            url = match.group(1) if match else ""
            if url and not url.startswith(API + "/"):
                raise RuntimeError("refusing cross-origin pagination")
        return output

    def paginate_counted(self, path_or_url: str, key: str) -> tuple[list[dict], int]:
        """Paginate a count-bearing endpoint and retain its reported total."""
        url = path_or_url if path_or_url.startswith("https://") else API + path_or_url
        output: list[dict] = []
        seen: set[str] = set()
        total: int | None = None
        while url:
            if url in seen:
                raise RuntimeError("GitHub pagination loop detected")
            seen.add(url)
            data, headers = self._request(url)
            if not isinstance(data, dict) or not isinstance(data.get(key), list):
                raise RuntimeError("unexpected GitHub pagination response")
            if total is None:
                reported = data.get("total_count")
                if not isinstance(reported, int) or reported < 0:
                    raise RuntimeError("GitHub response omitted a valid total_count")
                total = reported
            elif data.get("total_count") != total:
                raise RuntimeError("GitHub total_count changed during pagination")
            output.extend(data[key])
            lower_headers = {name.casefold(): value for name, value in headers.items()}
            match = NEXT_RE.search(lower_headers.get("link", ""))
            url = match.group(1) if match else ""
            if url and not url.startswith(API + "/"):
                raise RuntimeError("refusing cross-origin pagination")
        expected = total if total is not None else 0
        if len(output) != expected:
            raise RuntimeError(
                f"incomplete GitHub pagination: fetched {len(output)} of {expected}"
            )
        identifiers = [item.get("id") for item in output if isinstance(item, dict)]
        if len(identifiers) != expected or any(identifier in {None, ""} for identifier in identifiers):
            raise RuntimeError("counted GitHub pagination returned an item without an id")
        if len(set(identifiers)) != expected:
            raise RuntimeError(
                f"counted GitHub pagination returned {len(set(identifiers))} unique ids of {expected}"
            )
        return output, expected

    def counted_total(self, path_or_url: str, key: str) -> int:
        """Read only the first item from a count-bearing endpoint."""
        url = path_or_url if path_or_url.startswith("https://") else API + path_or_url
        data, _ = self._request(url)
        if not isinstance(data, dict) or not isinstance(data.get(key), list):
            raise RuntimeError("unexpected GitHub count response")
        total = data.get("total_count")
        if not isinstance(total, int) or total < 0:
            raise RuntimeError("GitHub response omitted a valid total_count")
        return total


def _quoted(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def _repositories(client: GitHubClient, owner: str) -> list[dict]:
    owner_q = _quoted(owner)
    account = client.get(f"/users/{owner_q}")
    if not isinstance(account, dict):
        raise RuntimeError("unexpected owner response")
    if account.get("type") == "Organization":
        return client.paginate(f"/orgs/{owner_q}/repos?type=all&per_page=100")

    authenticated = client.get("/user")
    if isinstance(authenticated, dict) and str(authenticated.get("login", "")).casefold() == owner.casefold():
        repos = client.paginate("/user/repos?affiliation=owner&visibility=all&per_page=100")
        return [
            repo for repo in repos
            if str(repo.get("owner", {}).get("login", "")).casefold() == owner.casefold()
        ]
    return client.paginate(f"/users/{owner_q}/repos?type=owner&per_page=100")


def _workflow_runs_for_window(
    client: GitHubClient,
    full_name: str,
    start: dt.datetime,
    end: dt.datetime,
) -> list[dict]:
    """Fetch one time range, recursively splitting ranges that reach the API cap."""
    full_q = "/".join(_quoted(part) for part in full_name.split("/", 1))
    created = urllib.parse.quote(
        f"{start:%Y-%m-%dT%H:%M:%SZ}..{end:%Y-%m-%dT%H:%M:%SZ}", safe=""
    )
    base = f"/repos/{full_q}/actions/runs?created={created}"
    total = client.counted_total(base + "&per_page=1", key="workflow_runs")
    if total == 0:
        return []
    if total >= WORKFLOW_RUN_CAP:
        span = int((end - start).total_seconds())
        if span <= 0:
            raise RuntimeError(
                f"workflow-run range {start.isoformat()} still reaches the {WORKFLOW_RUN_CAP}-run cap"
            )
        midpoint = start + dt.timedelta(seconds=span // 2)
        split_rows = (
            _workflow_runs_for_window(client, full_name, start, midpoint)
            + _workflow_runs_for_window(client, full_name, midpoint + dt.timedelta(seconds=1), end)
        )
        if len(split_rows) != total:
            raise RuntimeError(
                f"incomplete workflow-run range for {full_name}: "
                f"split ranges fetched {len(split_rows)} of {total}"
            )
        return split_rows
    rows, fetched_total = client.paginate_counted(base + "&per_page=100", key="workflow_runs")
    if fetched_total != total:
        raise RuntimeError(
            f"workflow-run range changed while fetching {full_name}: "
            f"count was {total}, then {fetched_total}"
        )
    if len(rows) != total:
        raise RuntimeError(
            f"incomplete workflow-run range for {full_name}: fetched {len(rows)} of {total}"
        )
    return rows


def _attempt_interval(jobs: list[dict]) -> tuple[dt.datetime | None, dt.datetime | None]:
    """Return the attempt's own job interval, preserving an active end."""
    starts = [
        value for value in (parse_api_time(job.get("started_at")) for job in jobs)
        if value is not None
    ]
    completions = [
        value for value in (parse_api_time(job.get("completed_at")) for job in jobs)
        if value is not None
    ]
    start = min(starts or completions, default=None)
    end = None if any(job.get("completed_at") is None for job in jobs) else max(
        completions or starts, default=None
    )
    return start, end


def _job_attempt_signature(job: dict) -> tuple[str, str, str]:
    """Identify a completed job copied into a later partial-rerun listing."""
    return (
        str(job.get("name") or ""),
        str(job.get("started_at") or ""),
        str(job.get("completed_at") or ""),
    )


def parse_api_time(value: object) -> dt.datetime | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _overlaps_window(
    start: dt.datetime | None,
    end: dt.datetime | None,
    window_start: dt.datetime,
    window_end: dt.datetime,
) -> bool:
    if start is None:
        return False
    return start <= window_end and (end is None or end >= window_start)


def collect(
    client: GitHubClient,
    owner: str,
    days: int,
    *,
    now: dt.datetime | None = None,
) -> dict:
    """Collect runs and every job attempt. This function only issues GET requests."""
    now = (now or dt.datetime.now(dt.timezone.utc)).replace(microsecond=0)
    since = now - dt.timedelta(days=days)
    repositories = _repositories(client, owner)
    runs: list[dict] = []
    jobs: list[dict] = []
    readable_repositories: list[dict] = []
    skipped_repositories: list[dict] = []

    for repo in sorted(repositories, key=lambda item: item.get("full_name", "")):
        full_name = repo.get("full_name")
        if not full_name:
            continue
        full_name = str(full_name)
        full_q = "/".join(_quoted(part) for part in full_name.split("/", 1))
        repo_runs: list[dict] = []
        repo_jobs: list[dict] = []
        try:
            discovered_runs = _workflow_runs_for_window(
                client, full_name, since - dt.timedelta(days=RERUN_LOOKBACK_DAYS), now
            )
            candidate_runs = []
            for run in discovered_runs:
                created = parse_api_time(run.get("created_at"))
                updated = parse_api_time(run.get("updated_at"))
                if ((created is not None and created >= since)
                        or (updated is not None and updated >= since)):
                    candidate_runs.append(run)
            for run in candidate_runs:
                run["repository_full_name"] = full_name
                attempts = max(1, int(run.get("run_attempt") or 1))
                included_attempts: list[int] = []
                earlier_job_signatures: set[tuple[str, str, str]] = set()
                for attempt in range(1, attempts + 1):
                    attempt_jobs, _job_total = client.paginate_counted(
                        f"/repos/{full_q}/actions/runs/{int(run['id'])}/attempts/{attempt}/jobs"
                        "?filter=all&per_page=100",
                        key="jobs",
                    )
                    carried_flags = []
                    interval_jobs = []
                    for job in attempt_jobs:
                        signature = _job_attempt_signature(job)
                        has_timing = bool(signature[1] and signature[2])
                        carried = attempt > 1 and has_timing and signature in earlier_job_signatures
                        carried_flags.append(carried)
                        if not carried:
                            interval_jobs.append(job)
                    earlier_job_signatures.update(
                        _job_attempt_signature(job) for job in attempt_jobs
                    )
                    attempt_start, attempt_end = _attempt_interval(interval_jobs)
                    attempt_timestamps_missing = bool(interval_jobs) and (
                        attempt_start is None and attempt_end is None
                    )
                    if not attempt_timestamps_missing and not _overlaps_window(
                        attempt_start, attempt_end, since, now
                    ):
                        continue
                    included_attempts.append(attempt)
                    for job, carried in zip(attempt_jobs, carried_flags):
                        job_start = parse_api_time(job.get("started_at"))
                        job_end = parse_api_time(job.get("completed_at"))
                        job["repository_full_name"] = full_name
                        job["run_id"] = int(run["id"])
                        job["attempt"] = attempt
                        job["carried_from_earlier_attempt"] = carried
                        job["attempt_timestamps_missing"] = (
                            attempt_timestamps_missing and not carried
                            and job_start is None and job_end is None
                        )
                        job["attempt_started_at"] = (
                            job_start.isoformat().replace("+00:00", "Z")
                            if job_start else None
                        )
                        job["attempt_completed_at"] = (
                            job_end.isoformat().replace("+00:00", "Z")
                            if job_end else None
                        )
                        repo_jobs.append(job)
                if included_attempts:
                    run["included_attempts"] = included_attempts
                    repo_runs.append(run)
        except GitHubAPIError as exc:
            if exc.status not in {401, 403, 404}:
                raise
            skipped_repositories.append({"full_name": full_name, "http_status": exc.status})
            continue
        runs.extend(repo_runs)
        jobs.extend(repo_jobs)
        readable_repositories.append(repo)

    return {
        "schema_version": 1,
        "owner": owner,
        "days": days,
        "collected_at": now.isoformat().replace("+00:00", "Z"),
        "repositories": [
            {
                "full_name": repo.get("full_name"),
                "default_branch": repo.get("default_branch", "main"),
                "visibility": (
                    repo.get("visibility")
                    or ("private" if repo.get("private") is True else
                        "public" if repo.get("private") is False else "unknown")
                ),
            }
            for repo in readable_repositories
        ],
        "skipped_repositories": skipped_repositories,
        "runs": runs,
        "jobs": jobs,
    }
