"""Metric calculation and Markdown rendering."""

from __future__ import annotations

import collections
import datetime as dt
import math
import statistics
from typing import Iterable


def parse_time(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def duration_seconds(item: dict) -> float:
    start = parse_time(item.get("started_at"))
    end = parse_time(item.get("completed_at"))
    if not start or not end or end <= start:
        return 0.0
    return (end - start).total_seconds()


def rounded_minutes(job: dict) -> int:
    if not job.get("runner_name"):
        return 0
    seconds = duration_seconds(job)
    return math.ceil(seconds / 60) if seconds > 0 else 0


def is_self_hosted(job: dict) -> bool:
    return runner_provenance(job) == "self-hosted"


def runner_provenance(job: dict) -> str:
    """Classify only explicit runner provenance; ambiguity stays unknown."""
    if not job.get("runner_name"):
        return "not-started"
    labels = {str(label).casefold() for label in job.get("labels") or []}
    if "self-hosted" in labels:
        return "self-hosted"
    explicit = str(job.get("runner_provenance") or "").strip().casefold()
    if explicit in {"standard-hosted", "larger-hosted", "self-hosted"}:
        return explicit
    group = str(job.get("runner_group_name") or "").strip().casefold()
    if group == "github actions":
        return "standard-hosted"
    return "unknown"


def raw_rounded_minutes(job: dict) -> int:
    """Raw hosted runner-minutes: round each hosted job independently."""
    if runner_provenance(job) not in {"standard-hosted", "larger-hosted"}:
        return 0
    return rounded_minutes(job)


def percentile(values: Iterable[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(ordered[lower])
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _repo(run: dict) -> str:
    return str(run.get("repository_full_name") or run.get("repository", {}).get("full_name") or "unknown")


def _is_dependabot(run: dict) -> bool:
    actor = str(run.get("actor", {}).get("login") or "").casefold()
    branch = str(run.get("head_branch") or "").casefold()
    return actor == "dependabot[bot]" or branch.startswith("dependabot/")


def _trigger(run: dict, defaults: dict[str, str]) -> str:
    event = str(run.get("event") or "unknown")
    if event == "dynamic":
        return "Dependabot updater (free)"
    if _is_dependabot(run) and event == "pull_request":
        return "Dependabot pull request"
    if event == "push":
        branch = str(run.get("head_branch") or "")
        return "push to default branch" if branch == defaults.get(_repo(run), "main") else "push to branch"
    return event


def _week(value: str | None) -> str:
    parsed = parse_time(value)
    if not parsed:
        return "unknown"
    monday = parsed.date() - dt.timedelta(days=parsed.weekday())
    return monday.isoformat()


def _job_key(job: dict, index: int) -> tuple[str, int, int, int]:
    return (
        str(job.get("repository_full_name") or "unknown"),
        int(job.get("run_id") or 0),
        int(job.get("attempt") or job.get("run_attempt") or 1),
        int(job.get("id") or index),
    )


def _carried_job_keys(
    jobs: list[dict], run_by_key: dict[tuple[str, int], dict]
) -> set[tuple[str, int, int, int]]:
    """Find jobs copied into later partial-rerun attempt listings."""
    grouped: dict[tuple[str, int], list[tuple[int, dict]]] = collections.defaultdict(list)
    for index, job in enumerate(jobs):
        grouped[(_job_key(job, index)[0], _job_key(job, index)[1])].append((index, job))

    carried: set[tuple[str, int, int, int]] = set()
    for run_key, indexed_jobs in grouped.items():
        earlier_signatures: set[tuple[str, str, str]] = set()
        run = run_by_key.get(run_key, {})
        latest_attempt = int(run.get("run_attempt") or 1)
        latest_started = parse_time(run.get("run_started_at"))
        ordered_jobs = sorted(
            indexed_jobs,
            key=lambda item: (_job_key(item[1], item[0])[2], item[0]),
        )
        for index, job in ordered_jobs:
            key = _job_key(job, index)
            attempt = key[2]
            if job.get("carried_from_earlier_attempt") is True:
                carried.add(key)
            signature = (
                str(job.get("name") or ""),
                str(job.get("started_at") or ""),
                str(job.get("completed_at") or ""),
            )
            has_timing = bool(signature[1] and signature[2])
            started = parse_time(job.get("started_at"))
            copied_from_earlier = attempt > 1 and has_timing and signature in earlier_signatures
            predates_latest_attempt = (
                attempt > 1 and attempt == latest_attempt and latest_started is not None
                and started is not None and started < latest_started
            )
            if copied_from_earlier or predates_latest_attempt:
                carried.add(key)
            earlier_signatures.add(signature)
    return carried


def analyze_data(data: dict) -> dict:
    runs = data.get("runs", [])
    jobs = data.get("jobs", [])
    run_by_key = {(_repo(run), int(run["id"])): run for run in runs}
    defaults = {
        str(repo.get("full_name")): str(repo.get("default_branch") or "main")
        for repo in data.get("repositories", [])
    }
    visibility = {
        str(repo.get("full_name")): str(repo.get("visibility") or "unknown").casefold()
        for repo in data.get("repositories", [])
    }
    carried_jobs = _carried_job_keys(jobs, run_by_key)
    incomplete_jobs = [
        {
            "repo": str(job.get("repository_full_name") or "unknown"),
            "run_id": int(job.get("run_id") or 0),
            "attempt": int(job.get("attempt") or job.get("run_attempt") or 1),
            "job": str(job.get("name") or "unknown"),
            "started_at": str(job.get("started_at") or "not started"),
        }
        for index, job in enumerate(jobs)
        if (
            job.get("attempt_timestamps_missing") is True
            and _job_key(job, index) not in carried_jobs
        ) or (job.get("completed_at") is None and job.get("conclusion") is None)
    ]

    billable_by_job: dict[tuple[str, int, int, int], int] = {}
    run_cost = collections.Counter()
    free_dynamic = 0
    free_public = 0
    self_hosted = 0
    larger_hosted = 0
    unknown_runner = 0
    unknown_runners: list[dict] = []
    runner_labels: set[str] = set()
    for index, job in enumerate(jobs):
        key = _job_key(job, index)
        repo, run_id, _attempt, _job_id = key
        provenance = runner_provenance(job)
        minutes = rounded_minutes(job)
        runner_labels.update(str(label) for label in job.get("labels") or [])
        run = run_by_key.get((repo, run_id), {})
        if key in carried_jobs:
            billable_by_job[key] = 0
        elif provenance == "not-started":
            billable_by_job[key] = 0
        elif provenance == "self-hosted":
            self_hosted += minutes
            billable_by_job[key] = 0
        elif provenance == "unknown":
            unknown_runner += minutes
            unknown_runners.append({
                "repo": repo,
                "run_id": run_id,
                "attempt": key[2],
                "job": str(job.get("name") or "unknown"),
                "runner_group": str(job.get("runner_group_name") or "not reported"),
            })
            billable_by_job[key] = 0
        elif provenance == "larger-hosted":
            larger_hosted += minutes
            billable_by_job[key] = 0
        elif run.get("event") == "dynamic":
            free_dynamic += rounded_minutes(job)
            billable_by_job[key] = 0
        elif visibility.get(repo) == "public":
            free_public += rounded_minutes(job)
            billable_by_job[key] = 0
        else:
            run_cost[(repo, run_id)] += minutes
            billable_by_job[key] = minutes

    per_repo = collections.defaultdict(lambda: {"runs": set(), "minutes": 0})
    per_trigger = collections.defaultdict(lambda: {"runs": set(), "minutes": 0})
    for run in runs:
        repo = _repo(run)
        key = (repo, int(run["id"]))
        cost = run_cost[key]
        per_repo[repo]["runs"].add(int(run["id"]))
        per_repo[repo]["minutes"] += cost
        trigger = _trigger(run, defaults)
        per_trigger[trigger]["runs"].add(key)
        per_trigger[trigger]["minutes"] += cost

    per_day = collections.Counter()
    for index, job in enumerate(jobs):
        if _job_key(job, index) in carried_jobs:
            continue
        day = str(
            job.get("attempt_started_at")
            or job.get("started_at")
            or job.get("completed_at")
            or "unknown"
        )[:10]
        per_day[day] += billable_by_job.get(_job_key(job, index), 0)

    job_groups = collections.defaultdict(list)
    weekly_groups = collections.defaultdict(list)
    step_groups = collections.defaultdict(list)
    for index, job in enumerate(jobs):
        if _job_key(job, index) in carried_jobs:
            continue
        repo = str(job.get("repository_full_name") or "unknown")
        run = run_by_key.get((repo, int(job.get("run_id") or 0)), {})
        name = (repo, str(run.get("name") or run.get("path") or "unknown"), str(job.get("name") or "unknown"))
        seconds = duration_seconds(job)
        if job.get("runner_name") and seconds > 0:
            job_groups[name].append(seconds / 60)
        if job.get("runner_name") and job.get("conclusion") == "success" and seconds > 0:
            weekly_groups[(name, _week(
                job.get("attempt_started_at") or job.get("started_at") or run.get("created_at")
            ))].append(seconds / 60)
        for step in job.get("steps") or []:
            step_seconds = duration_seconds(step)
            if step_seconds > 0:
                step_groups[(repo, str(step.get("name") or "unknown"))].append(step_seconds / 60)

    workflow_jobs = []
    for name, values in job_groups.items():
        matching = [
            billable_by_job[_job_key(job, index)] for index, job in enumerate(jobs)
            if str(job.get("repository_full_name") or "unknown") == name[0]
            and str(run_by_key.get((name[0], int(job.get("run_id") or 0)), {}).get("name")
                    or run_by_key.get((name[0], int(job.get("run_id") or 0)), {}).get("path") or "unknown") == name[1]
            and str(job.get("name") or "unknown") == name[2]
        ]
        workflow_jobs.append({
            "repo": name[0], "workflow": name[1], "job": name[2], "count": len(values),
            "billed": sum(matching), "median": statistics.median(values), "p90": percentile(values, 0.9),
        })
    workflow_jobs.sort(key=lambda row: (-row["billed"], row["repo"], row["job"]))

    weeks = sorted({week for _, week in weekly_groups})
    growth = []
    for name in sorted({name for name, _ in weekly_groups}):
        medians = {
            week: statistics.median(weekly_groups[(name, week)])
            for week in weeks if (name, week) in weekly_groups
        }
        available = [week for week in weeks if week in medians]
        ratio = (medians[available[-1]] / medians[available[0]]) if len(available) > 1 and medians[available[0]] else 1.0
        growth.append({"repo": name[0], "workflow": name[1], "job": name[2], "weeks": medians, "ratio": ratio})

    slow_steps = []
    for (repo, name), values in step_groups.items():
        slow_steps.append({
            "repo": repo, "step": name, "count": len(values),
            "median": statistics.median(values), "p90": percentile(values, 0.9), "max": max(values),
        })
    slow_steps.sort(key=lambda row: (-row["p90"], -row["max"], row["step"]))

    # A PR run's head_commit.tree_id is the PR head, not necessarily the merge
    # tree tested by refs/pull/N/merge. Only explicit tested_tree evidence counts.
    passed_trees: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
    candidate_head_trees: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
    unresolved_pr = 0
    for run in sorted(runs, key=lambda item: str(item.get("created_at") or "")):
        if run.get("event") != "pull_request" or run.get("conclusion") != "success":
            continue
        tested_tree = run.get("tested_tree")
        if tested_tree:
            passed_trees[(_repo(run), str(tested_tree))].append(run)
        else:
            unresolved_pr += 1
        head_tree = str(run.get("head_commit", {}).get("tree_id") or "")
        if head_tree:
            candidate_head_trees[(_repo(run), head_tree)].append(run)
    main_retests = []
    main_retest_candidates = []
    for run in sorted(runs, key=lambda item: str(item.get("created_at") or "")):
        repo = _repo(run)
        tree = str(run.get("head_commit", {}).get("tree_id") or run.get("tree_id") or "")
        if run.get("event") != "push" or run.get("head_branch") != defaults.get(repo, "main") or not tree:
            continue
        candidates = [candidate for candidate in passed_trees.get((repo, tree), [])
                      if str(candidate.get("created_at") or "") < str(run.get("created_at") or "")]
        if candidates:
            main_retests.append({
                "repo": repo, "run_id": int(run["id"]), "source_run_id": int(candidates[-1]["id"]),
                "minutes": run_cost[(repo, int(run["id"]))], "tree": tree,
            })
        head_candidates = [candidate for candidate in candidate_head_trees.get((repo, tree), [])
                           if str(candidate.get("created_at") or "") < str(run.get("created_at") or "")]
        if head_candidates:
            main_retest_candidates.append({
                "repo": repo, "run_id": int(run["id"]),
                "source_run_id": int(head_candidates[-1]["id"]),
                "minutes": run_cost[(repo, int(run["id"]))], "tree": tree,
            })

    branches = collections.defaultdict(list)
    for run in runs:
        if run.get("event") == "pull_request":
            workflow = run.get("workflow_id") or run.get("path") or run.get("name") or "unknown"
            branch = str(run.get("head_branch") or run.get("head_sha") or run["id"])
            branches[(_repo(run), str(workflow), branch)].append(run)
    superseded = collections.Counter()
    for branch_runs in branches.values():
        ordered = sorted(branch_runs, key=lambda item: str(item.get("created_at") or ""))
        for index, run in enumerate(ordered[:-1]):
            head_sha = str(run.get("head_sha") or "")
            if not head_sha or not any(
                str(later.get("head_sha") or "") not in {"", head_sha}
                for later in ordered[index + 1:]
            ):
                continue
            conclusion = str(run.get("conclusion") or "unknown")
            category = "green" if conclusion == "success" else "red_or_cancelled" if conclusion in {"failure", "cancelled", "timed_out"} else "other"
            superseded[(category, "runs")] += 1
            superseded[(category, "minutes")] += run_cost[(_repo(run), int(run["id"]))]

    sibling_gross_minutes = 0
    sibling_canceller_minutes = 0
    sibling_net_upper_bound = 0
    sibling_runs = []
    jobs_by_run = collections.defaultdict(list)
    for index, job in enumerate(jobs):
        jobs_by_run[(
            str(job.get("repository_full_name") or "unknown"),
            int(job.get("run_id") or 0),
            int(job.get("attempt") or job.get("run_attempt") or 1),
        )].append((index, job))
    for key, run_jobs in jobs_by_run.items():
        failures = [(index, job) for index, job in run_jobs
                    if job.get("conclusion") == "failure" and parse_time(job.get("completed_at"))]
        if not failures:
            continue
        first = min(parse_time(job["completed_at"]) for _, job in failures)
        gross = 0
        for index, job in run_jobs:
            if (index, job) in failures and parse_time(job.get("completed_at")) == first:
                continue
            if billable_by_job.get(_job_key(job, index), 0) <= 0:
                continue
            start = parse_time(job.get("started_at"))
            end = parse_time(job.get("completed_at"))
            if not job.get("runner_name") or not start or not end or end <= first:
                continue
            full_rounded = billable_by_job.get(_job_key(job, index), 0)
            elapsed_seconds = max(0.0, (first - start).total_seconds())
            elapsed_rounded = math.ceil(elapsed_seconds / 60) if elapsed_seconds else 0
            gross += max(0, full_rounded - elapsed_rounded)
        if gross:
            minimum_canceller = 1
            net_upper_bound = max(0, gross - minimum_canceller)
            sibling_gross_minutes += gross
            sibling_canceller_minutes += minimum_canceller
            sibling_net_upper_bound += net_upper_bound
            sibling_runs.append({
                "repo": key[0], "run_id": key[1], "attempt": key[2],
                "gross_minutes": gross,
                "minimum_canceller_minutes": minimum_canceller,
                "net_upper_bound": net_upper_bound,
            })

    rerun_runs = [run for run in runs if int(run.get("run_attempt") or 1) > 1]
    rerun_minutes = sum(run_cost[(_repo(run), int(run["id"]))] for run in rerun_runs)
    rerun_attempt_minutes = 0
    for index, job in enumerate(jobs):
        if int(job.get("attempt") or job.get("run_attempt") or 1) > 1:
            rerun_attempt_minutes += billable_by_job.get(_job_key(job, index), 0)

    timestamps = [
        parse_time(job.get("attempt_started_at") or job.get("started_at"))
        for job in jobs
    ]
    timestamps = [value for value in timestamps if value]
    newest = max(timestamps) if timestamps else dt.datetime.now(dt.timezone.utc)
    recent_cutoff = newest - dt.timedelta(days=7)
    recent_success_costs = collections.defaultdict(list)
    counts = collections.Counter()
    for run in runs:
        repo = _repo(run)
        if run.get("event") == "dynamic":
            continue
        counts[repo] += 1
        run_times = [
            parsed
            for job in jobs
            if str(job.get("repository_full_name") or "unknown") == repo
            and int(job.get("run_id") or 0) == int(run["id"])
            for parsed in [parse_time(job.get("attempt_started_at") or job.get("started_at"))]
            if parsed is not None
        ]
        activity = max(run_times, default=None)
        if run.get("conclusion") == "success" and activity and activity >= recent_cutoff:
            recent_success_costs[repo].append(run_cost[(repo, int(run["id"]))])
    projection = []
    for repo in sorted(counts):
        values = recent_success_costs.get(repo, [])
        median = statistics.median(values) if values else 0
        projection.append({"repo": repo, "runs": counts[repo], "current_median": median, "minutes": round(counts[repo] * median)})

    return {
        "owner": data.get("owner", "unknown"), "days": int(data.get("days") or 0),
        "run_count": len(runs), "job_attempt_count": len(jobs),
        "incomplete_jobs": incomplete_jobs,
        "raw_hosted_minutes": sum(run_cost.values()), "free_dynamic_minutes": free_dynamic,
        "public_repo_minutes": free_public, "self_hosted_minutes": self_hosted,
        "larger_hosted_minutes": larger_hosted, "unknown_runner_minutes": unknown_runner,
        "unknown_runners": unknown_runners,
        "runner_labels": sorted(runner_labels, key=str.casefold),
        "skipped_repositories": list(data.get("skipped_repositories") or []),
        "per_repo": [{"repo": repo, "runs": len(value["runs"]), "minutes": value["minutes"]}
                     for repo, value in sorted(per_repo.items(), key=lambda item: (-item[1]["minutes"], item[0]))],
        "workflow_jobs": workflow_jobs,
        "per_trigger": [{"trigger": name, "runs": len(value["runs"]), "minutes": value["minutes"]}
                        for name, value in sorted(per_trigger.items(), key=lambda item: (-item[1]["minutes"], item[0]))],
        "per_day": dict(sorted(per_day.items())), "weeks": weeks, "growth": growth,
        "slow_steps": slow_steps, "main_retests": main_retests,
        "main_retest_candidates": main_retest_candidates,
        "unresolved_pr_trees": unresolved_pr,
        "superseded": {
            category: {"runs": superseded[(category, "runs")], "minutes": superseded[(category, "minutes")]}
            for category in ("red_or_cancelled", "green", "other")
        },
        "sibling_gross_minutes": sibling_gross_minutes,
        "sibling_canceller_minutes": sibling_canceller_minutes,
        "sibling_net_upper_bound": sibling_net_upper_bound,
        "sibling_runs": sibling_runs,
        "reruns": {"runs": len(rerun_runs), "all_attempt_minutes": rerun_minutes, "later_attempt_minutes": rerun_attempt_minutes},
        "projection": projection, "projection_total": sum(row["minutes"] for row in projection),
    }


def _table(headers: list[str], rows: Iterable[Iterable[object]]) -> list[str]:
    output = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        output.append("| " + " | ".join(str(cell).replace("|", "\\|") for cell in row) + " |")
    return output


def render_report(m: dict) -> str:
    lines = [
        "# GitHub Actions minutes report", "",
        f"Window: {m['days']} days. Owner: `{m['owner']}`.", "",
        f"Analyzed {m['run_count']} runs and {m['job_attempt_count']} job attempts. "
        f"Raw rounded hosted runner time: **{m['raw_hosted_minutes']:,} runner-minutes**.", "",
        "This is the sum of each started hosted job rounded up to a whole minute. It is not "
        "OS-multiplied usage, allowance consumption, an invoice, or paid overage. Jobs that never "
        "received a runner count as zero. "
        f"Dependabot updater (`dynamic`) jobs are listed separately as free: {m['free_dynamic_minutes']:,} runner-minutes. "
        f"Free (public repository): {m['public_repo_minutes']:,} runner-minutes. "
        f"Self-hosted work is listed outside the bill: {m['self_hosted_minutes']:,} runner-minutes.", "",
        f"Explicitly identified larger-hosted work: {m['larger_hosted_minutes']:,} raw rounded "
        "runner-minutes; larger-runner pricing is not applied. "
        f"Unknown runner provenance: {m['unknown_runner_minutes']:,} raw rounded runner-minutes, "
        "excluded from all hosted/free totals.", "",
        "Provenance rule: a `self-hosted` label wins; otherwise an explicit reviewed "
        "`runner_provenance` value identifies standard/larger/self-hosted work; otherwise only the "
        "exact `GitHub Actions` group is standard-hosted. Every other started runner is unknown.", "",
    ]
    if m["incomplete_jobs"]:
        lines.extend([
            f"Report status: **INCOMPLETE**. {len(m['incomplete_jobs'])} active job(s) have no "
            "completion time and are excluded from every duration and minute total below.", "",
            "## Incomplete jobs", "",
            *_table(
                ["Repository", "Run", "Attempt", "Job", "Started"],
                ((row["repo"], row["run_id"], row["attempt"], row["job"], row["started_at"])
                 for row in m["incomplete_jobs"]),
            ), "",
        ])
    else:
        lines.extend(["Report status: complete; no active jobs were present in the saved data.", ""])
    if m["unknown_runners"]:
        lines.extend([
            "## Unknown runner provenance", "",
            *_table(
                ["Repository", "Run", "Attempt", "Job", "Reported group"],
                ((row["repo"], row["run_id"], row["attempt"], row["job"], row["runner_group"])
                 for row in m["unknown_runners"]),
            ), "",
        ])
    lines.extend([
        "## Per repository", "",
        *_table(["Repository", "Runs", "Raw hosted min"], ((r["repo"], r["runs"], r["minutes"]) for r in m["per_repo"])), "",
        "## Per workflow and job", "",
        *_table(["Repository", "Workflow", "Job", "Attempts", "Raw hosted min", "Median min", "p90 min"],
                ((r["repo"], r["workflow"], r["job"], r["count"], r["billed"], f"{r['median']:.1f}", f"{r['p90']:.1f}") for r in m["workflow_jobs"])), "",
        "## Per trigger", "",
        *_table(["Trigger", "Runs", "Raw hosted min"], ((r["trigger"], r["runs"], r["minutes"]) for r in m["per_trigger"])), "",
        "## Per day", "",
        *_table(["Day", "Raw hosted min"], m["per_day"].items()), "",
        "## Growth of green-job medians by week", "",
    ])
    growth_headers = ["Repository", "Workflow", "Job", *m["weeks"], "Last / first"]
    growth_rows = []
    for row in m["growth"]:
        growth_rows.append((row["repo"], row["workflow"], row["job"],
                            *(f"{row['weeks'][week]:.1f}" if week in row["weeks"] else "—" for week in m["weeks"]),
                            f"{row['ratio']:.2f}×"))
    lines.extend(_table(growth_headers, growth_rows))
    lines.extend(["", "## Slowest steps", ""])
    lines.extend(_table(["Repository", "Step", "Runs", "Median min", "p90 min", "Max min"],
                        ((r["repo"], r["step"], r["count"], f"{r['median']:.1f}", f"{r['p90']:.1f}", f"{r['max']:.1f}") for r in m["slow_steps"][:30])))
    lines.extend(["", "## Repeated and avoidable work", ""])
    retest_minutes = sum(row["minutes"] for row in m["main_retests"])
    candidate_minutes = sum(row["minutes"] for row in m["main_retest_candidates"])
    lines.append(f"- Verified default-branch re-tests of a tree already passed by a PR: {len(m['main_retests'])} runs, {retest_minutes} minutes.")
    lines.append(f"- Content-match candidates based on PR head trees: {len(m['main_retest_candidates'])} runs, {candidate_minutes} minutes. This is a savings lead, not reuse proof.")
    lines.append(f"- Successful PR runs without explicit tested-tree evidence: {m['unresolved_pr_trees']}. They are not counted as reusable evidence.")
    for category, label in (("red_or_cancelled", "Red or cancelled superseded PR runs"), ("green", "Green superseded PR runs"), ("other", "Other superseded PR runs")):
        value = m["superseded"][category]
        lines.append(f"- {label}: {value['runs']} runs, {value['minutes']} minutes.")
    lines.append(
        "- Sibling-cancellation upper bound after per-job rounding and the minimum rounded "
        f"canceller cost: {m['sibling_net_upper_bound']} raw runner-minutes "
        f"({m['sibling_gross_minutes']} gross − {m['sibling_canceller_minutes']} canceller). "
        "Cancellation latency is not present in the dataset, so this is not guaranteed savings."
    )
    lines.append(f"- Runs with reruns: {m['reruns']['runs']}; {m['reruns']['all_attempt_minutes']} minutes across all attempts, including {m['reruns']['later_attempt_minutes']} in later attempts.")
    lines.extend(["", "A PR run's `head_sha` and `head_commit.tree_id` do not prove the merge tree that the workflow tested. "
                  "This report counts tree reuse only when the saved run has explicit `tested_tree` evidence.", "",
                  "## Projection at today's durations", "",
                  "This projection keeps the observed run count and replaces each repository's run cost with the median successful run cost from the latest seven days in the dataset.", ""])
    lines.extend(_table(["Repository", "Observed runs", "Current median", "Projected minutes"],
                        ((r["repo"], r["runs"], f"{r['current_median']:.1f}", r["minutes"]) for r in m["projection"])))
    lines.extend(["", f"Projected total: **{m['projection_total']:,} raw rounded hosted runner-minutes**.", "",
                  "## Interpretation notes", "",
                  "- Raw rounded hosted runner-minutes are `sum(ceil(job seconds / 60))`.",
                  "- OS-multiplied usage, included allowances, pricing, currency, and paid overage are not calculated.",
                  "- Public-repository hosted minutes are shown separately and excluded from the raw private-hosted total.",
                  "- Unknown runner provenance is never silently treated as hosted, self-hosted, or free.",
                  "- GitHub's Windows ×2 and macOS ×10 included-minute multipliers and larger-runner pricing are not applied.",
                  "- Runner labels seen: " + (", ".join(f"`{label}`" for label in m["runner_labels"]) or "none") + ".",
                  "- Partial reruns retain earlier successful jobs. Treat attempt history as one run, not independent proof.",
                  "- Rank changes by measured minutes, then consider the coverage and security tradeoff.", ""])
    if m["skipped_repositories"]:
        lines.extend(["", "## Skipped repositories", ""])
        lines.extend(_table(
            ["Repository", "Reason"],
            ((item["full_name"], f"HTTP {item['http_status']}") for item in m["skipped_repositories"]),
        ))
        lines.append("")
    return "\n".join(lines)
