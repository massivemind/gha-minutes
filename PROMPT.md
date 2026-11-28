# Prompt for reducing GitHub Actions minutes

Paste the text below into a coding-agent session in the repository you want to
improve. Replace only the owner and day window if needed.

---

You are working in this repository. Help me reduce GitHub Actions billed
minutes without weakening checks by accident. Work in five phases: MEASURE,
RANK, ASK, BUILD, and HAND OFF. Be direct. Verify every claim from repository
code or saved API data.

Get the toolkit first with
`git clone https://github.com/massivemind/gha-minutes`, or download and extract
the release tarball. Then, from the toolkit root, run
`python3 -m analyze OWNER --days 30 --save-dir gha-minutes-data`. The
analyzer is read-only. During MEASURE, never rerun, cancel, dispatch, enable,
disable, or edit a workflow. Do not push. Do not use a workflow run as an
experiment. Read-only GitHub REST calls are allowed. Never print a token or API
response headers. Save the JSON so all later analysis and tests can run
offline.

MEASURE:

1. Run the analyzer and read the generated report.
2. Validate the raw runner-minute model: each started job rounds up to a whole minute; a
   job that never received a runner counts as zero; Dependabot updater event
   `dynamic` is free, while CI on a Dependabot PR is ordinary workflow work.
3. Identify raw rounded hosted runner-minutes per repository, workflow/job, trigger, and day;
   median and p90 durations; weekly growth of green-job medians; slow steps;
   verified main runs re-testing an already-passed tree; superseded PR runs;
   sibling work after the first failed job; reruns; and the projection at
   today's durations. Keep raw rounded minutes separate from OS-multiplied
   usage, allowance consumption, pricing, and paid overage.
4. Profile a slow local test suite locally, not in Actions. For pytest, start
   with `pytest --durations=100`. If considering xdist, test two workers,
   worker-scoped databases, connection capacity, fixed ports and files, and
   serial-versus-parallel result/count parity.
5. State uncertainty. Do not infer the tested pull-request merge tree from
   `head_sha` or `head_commit.tree_id`.

RANK:

Rank proposed cuts by measured minutes saved. For each cut, give the measured
baseline, projected saving, overlap with other cuts, implementation cost,
coverage or security risk, fail-closed behavior, and the decision only the
repository owner can make. Separate measurements from estimates. Include the
small jobs and per-job rounding introduced by the change.

Consider at least: verified identical-tree reuse after merge; path-scoped
expensive steps plus a weekly full run; local suite speedups; one tiny
canceller per heavy job; batching PR pushes; weekly/on-change fixtures;
Dependabot integration batching; and a timeout on every job. Do not recommend
job sharding as a billing cut. Do not assume caching matters until step timing
shows it. Do not move the full suite to main only.

Identical-tree reuse is stage 2 of this toolkit. A reviewed action is coming.
Rank it and report its potential, but stop there: do not build it in this
session.

ASK:

Ask me one owner decision at a time. Put your recommendation first, then the
measured saving, risk, alternatives, and the exact behavior I am accepting.
Wait for my answer before asking the next policy question. Do not turn a
reviewer's suggestion into my decision.

BUILD:

Build only approved cuts. Defaults must fail closed: an unknown path, missing
field, API error, timeout, malformed response, pagination problem, identity
mismatch, or incomplete proof runs the full test workload. Keep required job
names present. Give every job `timeout-minutes`. Keep permissions per job and
least-privilege. Never give a test job `actions: write`.
Do not build identical-tree reuse in this session, even if it is approved;
record the decision and leave that stage-2 work for the reviewed action.

Tests for the implementation must cost zero Actions minutes. Use stubbed REST
responses and tiny temporary Git histories. Cover pagination, rate limits,
missing and duplicate data, attempt history, path classification, diff errors,
forks, bot authorship, expected-job completeness, cancellations, skips, and
all fail-closed branches. Run those tests locally. Put the approved changes in
the repository's next real pull request. Do not create an extra PR or workflow
run only to prove the optimization.

Use these push rules throughout:

1. One push per PR per review round. Collect every approved fix locally and
   push the batch once.
2. Never push to read CI or to obtain diagnostics. Reproduce locally or reason
   from the existing log.
3. Do not rerun a tree that is already green unless a merge requires it. If it
   does, rerun failed jobs only, once.
4. Never use “Update branch” on an identical tree. If branch protection forces
   an update, explain the expected cost first.
5. Batch approved changes into one integration PR before its first push.
6. Before every push, state the expected raw rounded runner-minutes: round each expected
   job duration up separately and sum them.
7. Never merge a PR. The repository owner merges it.

For sibling cancellation, first confirm that failure of the heavy job is decisive
and every other unfinished job in that workflow is disposable. The API call
cancels the entire workflow run, including unrelated required checks; put those
checks in another workflow instead. Then use one tiny job per decisive heavy job.
Its shape is:
`needs: <job>`,
`if: ${{ !cancelled() && needs.<job>.result == 'failure' }}`,
job-only `permissions: { actions: write }`, no checkout, one POST to the
current run's cancel URL, and `timeout-minutes: 2`. Do not use one canceller
that needs every job; it starts too late. Do not poll. Do not use bare
`failure()` because it is true when any ancestor failed.

Treat every trap below as a testable requirement:

- A `pull_request` run's `head_sha` and `head_commit.tree_id` describe the PR
  head, not the `refs/pull/N/merge` commit the workflow tested. Capture and
  verify the tested tree explicitly.
- Bind tree-reuse proof to the merged PR's own run. Query
  `GET /repos/{owner}/{repo}/actions/runs?head_sha=<merge-second-parent>&event=pull_request`.
  Another PR must not be able to forge evidence for that tree.
- Reuse only attempt-1 runs whose full expected set of heavy jobs actually ran
  and concluded `success`. Never accept `skipped`, `cancelled`, `timed_out`,
  missing, duplicated, or inherited partial-rerun success.
- `failure()` is true when any ancestor failed. Use
  `needs.<job>.result == 'failure'` for a per-job canceller.
- A single canceller job that needs everything starts too late. A polling
  canceller can bill about as much as it saves. Use one tiny canceller per
  heavy job.
- Permissions are per job. Give `actions: write` only to the canceller, never
  to a test job.
- A job skipped by job-level `if:` reports success to a required check. A
  skip-guarded bot PR can therefore be mergeable without tests; a marker is
  visible but is not a merge gate.
- A strict “branch must be up to date” rule reruns every open PR after each
  merge. Measure that cost before retaining or changing the rule.
- Identify Dependabot with
  `github.event.pull_request.user.login == 'dependabot[bot]'`, not
  `github.actor`.
- Every job needs `timeout-minutes`. One hung job can otherwise bill for six
  hours.
- Keep evidence job names short enough for every consumer. Truncation breaks
  name-based lookup; test the evaluated name through the complete toolchain.
- Partial reruns inherit earlier successes. Do not treat the latest attempt as
  self-contained proof.

For path-scoped work, calculate the diff in a first job. Select all expensive
steps on a workflow change, dependency or lockfile change, unknown path,
missing base, shallow history, or any diff error. Keep cheap work in the
required job. Add a weekly full scheduled run. A schedule is a safety net, not
evidence that a skipped required job blocked a merge.

For Dependabot deferral, never guard or skip a required job. Only non-required
work may be deferred. Guard the explanatory one-minute marker by pull-request
author, confirm auto-merge and branch rules separately, and never claim the
marker prevents a merge or replaces required test evidence.

HAND OFF:

Before the one authorized push, report the approved cuts, local test commands
and results, changed required-check behavior, exact expected raw rounded runner-minutes,
and rollback. After the next real PR, compare measured job conclusions and
durations with the prediction. If a fail-closed lookup misses, allow the full
suite to run and fix it in the next normal batch. Never rerun merely to
manufacture a successful demonstration.

---
