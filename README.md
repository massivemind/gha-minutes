# gha-minutes

`gha-minutes` is a read-only analyzer and a set of copy-paste patterns for
reducing GitHub Actions billed minutes. It helps you find repeated work before
you change a workflow.

Stage 1 contains documentation, the analyzer, and YAML snippets. It does not
contain a reusable action. The analyzer never reruns, cancels, or dispatches a
workflow.

## Five-minute quick start

You need Python 3.7 or newer and a GitHub token with read-only access to the repositories
you want to inspect. The analyzer reads `GH_TOKEN`, then `GITHUB_TOKEN`, then
tries `gh auth token`. It does not print the token or response headers.

```console
python3 -m analyze YOUR_OWNER --days 30 --save-dir gha-minutes-data
```

This writes `gha-minutes-report.md`. Read these sections first:

1. **Per workflow and job** shows the large jobs and duration growth.
2. **Repeated and avoidable work** shows duplicate work, superseded PR runs,
   sibling work after a failure, and reruns.
3. **Projection at today's durations** separates a flat run count from slower
   runs.

Rank the cuts by measured minutes. Decide what coverage you are willing to
change. Apply one approved cut at a time in the next real pull request. Run the
analyzer again from saved data without using the network:

```console
python3 -m analyze --from-dir gha-minutes-data --output report-again.md
```

The report calculates **raw rounded hosted runner-minutes** by summing
`ceil(job seconds / 60)` for each started hosted job. A job that never received
a runner counts as zero. This raw total is not OS-multiplied usage, allowance
consumption, an invoice, or paid overage. In GitHub's included-minute accounting,
Windows uses ×2 and macOS ×10 relative to Linux; the analyzer does not apply
those multipliers, larger-runner pricing, allowances, prices, or currency.

A started job's runner provenance is classified by this fail-closed rule:

1. A `self-hosted` label means self-hosted.
2. An optional, reviewed saved-data field `runner_provenance` may explicitly say
   `standard-hosted`, `larger-hosted`, or `self-hosted`.
3. Otherwise, only the exact runner group `GitHub Actions` means standard-hosted.
4. Every other or missing runner group is **unknown**.

Standard-hosted work in public repositories is reported separately as free.
Larger-hosted, self-hosted, and unknown work have separate totals. Unknown work
is listed by job and is never silently put in a hosted, self-hosted, or free bucket.
Dependabot updater jobs with event `dynamic` are shown as free. CI that runs on
a Dependabot pull request is still normal workflow work.

The report lists every runner label seen as provenance evidence. Do not call the
raw total “multiplied minutes” or “paid minutes”; those require billing-period,
allowance, runner-pricing, and account data that this analyzer does not collect.

An active job with no completion time is never treated as a completed zero-minute
job. It is listed under **Incomplete jobs**, excluded from duration/minute totals,
and makes the report status explicitly incomplete. An attempt whose jobs all lack
timestamps is retained and reported the same way instead of being dropped.
In a partial rerun, that incomplete status applies only to the untimed rerun job;
a carried job with its own completion time is not relabelled as active.

## Anonymous case study

We examined 5 private repositories in one 30-day window in late 2026.

- 480 workflow runs used about 10,700 raw rounded hosted runner-minutes.
- Run counts stayed flat while a green run became 3–13× longer in four weeks.
- About 35 % of the minutes were push-to-main runs that re-tested a tree whose
  pull request run had already passed.
- 54 % of one busy 48-hour window bought no new information.
- Most red runs failed at a check the local gate could have run.

The useful lesson was not one magic cache. Measure repeated work, growth, and
early failures separately.

## Cut catalogue

Savings overlap. Do not add the rows together.

| Cut | Typical saving share | Risk | What the owner must decide |
|---|---:|---|---|
| Reuse a verified PR result for an identical merged tree | The duplicate-main share; 35% in the case study | A false proof can skip required testing; push-only work still needs to run | Whether an identical-tree PR verdict may stand for the main verdict |
| Run expensive steps only for relevant paths, plus a weekly full run | Workload-dependent; often most of a large mixed job | A cross-area regression may be found by the weekly run instead of the PR | Which paths select each suite and how much delay is acceptable |
| Profile and shorten the slow suite locally | Proportional to the measured speedup | Parallel tests can expose order dependence and shared-state bugs | Whether to change test isolation, scale cases, or schedule |
| Cancel siblings after one heavy job fails | An upper bound: `ceil(full) - ceil(elapsed)` per sibling, minus at least one rounded canceller minute; latency reduces it further | A second independent failure may wait for the next round | Whether faster feedback is worth seeing one failure at a time |
| Batch review fixes into one push | The cost of superseded PR runs | Larger local batches need a reliable local gate | Which local evidence is required before a push |
| Move slow nightly fixtures to weekly and on-change | Most unchanged nightly fixture runs | An unrelated regression can wait up to a week | Whether the fixture suite is a merge gate or a periodic safety net |
| Defer non-required dependency-PR work to an integration batch | The non-required dependency-PR share, less marker jobs | Extra security and compatibility feedback is delayed; required checks still run | Maximum acceptable delay and who batches updates |
| Set a timeout on every job | Rare until it matters; caps the worst case | A valid slow run can be stopped | The longest legitimate duration plus a safe margin |

For a slow pytest suite, profile locally with `pytest --durations=100` before
changing CI. If you try `pytest-xdist`, start with two workers. Use worker-scoped
database names and test serial-versus-parallel result parity. Shared databases
can make a fast run invalid.

## Copy-paste patterns

- [Decisive-failure whole-run cancellation](snippets/cancel-on-failure.yml)
  gives only the tiny canceller job `actions: write` and does not check out
  code. The API cancels the entire workflow run, so use this only when every
  unfinished job is disposable; isolate unrelated required checks elsewhere.
- [Dependabot author guard and marker](snippets/dependabot-marker.yml) checks
  `github.event.pull_request.user.login`, not `github.actor`. The required job
  always runs, including for Dependabot, and the marker waits for that job to
  succeed before saying it ran. The marker may explain deferral of additional
  non-required work, but it is not a merge gate.
- [Path-scoped expensive steps](snippets/path-scoped-required-job.yml) keeps a
  required job present. Its classifier selects all expensive work when a
  workflow file, lockfile, unknown path, or diff error is seen. A weekly run
  exercises everything.
- [Weekly and on-change fixtures](snippets/weekly-on-change.yml) removes a slow
  non-required fixture suite from nightly runs.
- [Timeouts everywhere](snippets/timeouts.yml) shows the minimum shape. Set a
  limit on every job, including small control jobs.

Adapt job names, paths, runner labels, and commands. Test the resulting YAML
with stubbed event data and tiny fixture histories before the next normal PR.

Tree-reuse skipping is **stage 2**. A reviewed action is coming. Do not
hand-roll it without the traps in [PROMPT.md](PROMPT.md). A PR run's `head_sha`
and `head_commit.tree_id` do not identify the merge commit that it tested.

## What not to do

- Do not split one suite into more jobs just to save money. Sharding reduces
  waiting time but can leave the same or a larger bill because every job rounds
  separately.
- Do not assume another cache is the answer. Install steps are often small next
  to the test suite. Measure first.
- Do not run the full suite only after merge to main. A red result then sits on
  main.
- Do not use a long-running polling canceller. It can cost about as much as the
  work it is meant to stop.
- Do not treat a skipped required job as a merge gate. A job skipped by `if:`
  reports success for required-check purposes.
- Do not push a diagnostic commit just to read CI. Reproduce locally or use the
  existing log.

Public repositories receive standard GitHub-hosted runners free under GitHub's
current policy. Check the current GitHub terms before relying on that policy.
A self-hosted runner moves work off the hosted-minutes bill, but it brings its
own isolation, patching, token, network, cleanup, and untrusted-code security
work.

## Analyzer details

The analyzer uses only the Python standard library. It follows REST pagination,
splits capped workflow-run queries into smaller ranges, checks each range against
`total_count`, backs off on rate limits, and discovers older runs updated by a
rerun by listing from 30 days before the report window. It selects each attempt by
that attempt's own job start/completion interval,
excluding jobs copied from earlier attempts, and dates each job's minutes by that
job's own start time rather than the original run's creation time.
Every attempt's job pages must match `total_count` by both row count and unique job
IDs; response header names are normalized before following `Link` pagination.
A REST redirect is followed only when it remains on the exact same HTTPS origin
(scheme, hostname, and normalized port). Cross-origin redirects and HTTPS
downgrades are rejected before authorization can be sent to the destination.
A repository that returns HTTP 401, 403, or 404 is skipped,
named on one error line, and listed in the report. Saved data lives in one
`dataset.json` file so tests and reviews can stay offline. A newly created save
directory is forced to `0700`; an existing directory keeps its mode and is named
on stderr. Datasets and generated reports are atomically written `0600`, independent
of the caller's umask.

GitHub's workflow-run response does not safely expose the historical
`refs/pull/N/merge` tree. The report shows PR-head content matches as candidates
worth investigating, but they are not safe reuse proof. The verified
duplicate-tree metric accepts only an explicit `tested_tree` field from
reviewed evidence. Runs without that evidence are reported as unresolved, not
treated as permission to skip work.

Run the offline test suite with:

```console
python3 -m unittest discover -s analyze/tests
```

The implementation is in [analyze](analyze), with offline fixtures in
[analyze/tests](analyze/tests). The repository's own read-only
[test workflow](.github/workflows/test.yml) runs Python 3.7 on Ubuntu 22.04 and
the current Python on `ubuntu-latest`. Maintainers can run
[scrub-check.sh](scripts/scrub-check.sh) with a private denylist before a public
release. It scans current tracked content without following worktree symlinks and
every reachable historical blob, commit, tag, and tree entry name. On a match it
emits only the object/path, line or tree-entry number, and denylist rule number;
the matched value is suppressed. A file name that matches a rule is replaced by
`<name suppressed>` in tracked-file and historical-blob labels. The historical
tree-name scan reads NUL-delimited names without requiring GNU `cut -z`. Matching
uses an installed UTF-8 locale that demonstrates Unicode case folding when one
is available. Without such a locale, matching falls back to the `C` locale, so
non-ASCII upper/lowercase equivalents may not be detected.

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution rules. The project is
licensed under the [MIT License](LICENSE).
