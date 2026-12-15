# CLI reference

See [Authentication — result attribution](authentication.md#result-attribution)
for the `--assignee` flag on `test-run` (SSO id / email / accountId → Jira
accountId, created Test Results only).

## Scope selection with `--junit`

Both `test-case` and `test-run` accept `--junit <path>` (env: `BETELJIRA_JUNIT`).
The collected docstring/test corpus is restricted to tests whose `(module,
function)` pair appears in the given jUnit XML, using the same `base_id`
matching as jUnit↔source correlation — no marker logic is duplicated. Point it
at the jUnit produced by the run you want to mirror (e.g. CI's tier1 junit) to
upload exactly the tests that would be selected for a run. beteljira prints
how many tests were kept and filtered out.

## Activating newly created Test Cases with `--activate`

`test-case` accepts `--activate` (env: `BETELJIRA_ACTIVATE`) — **opt-in, create path
only**. Newly created Test Cases normally stay in their initial workflow status
(e.g. Draft on RHELTEST). With `--activate`, each created case is transitioned to
**Active** via its available workflow transitions: beteljira picks the transition
whose target status is "Active" (matched case-insensitively on the transition or
target status name; an exact `Active` match is preferred). Failure anywhere — no
matching transition, an ambiguous match, or an API error — is logged as a WARN, the
case stays in its current status, and the command is not failed. The update path
never transitions. Dry-run and `--resolve` make no workflow calls.

## Bounded apply with `--limit`

Both `test-case` and `test-run` accept `--limit N` (env: `BETELJIRA_LIMIT`).
With `--execute`, at most N writes are applied — **creates and updates both
count** — in **collection order**: source files are traversed in sorted path
order, tests appear in docstring order within a file, and multiple
`SOURCE_PATH` arguments are processed in argument order (deterministic across
platforms). Eligible writes beyond the limit are reported as `skipped
(limit)` and a final line `limited: applied N of M eligible` is printed
(on stderr in JSON mode; the report shape is unchanged).

Resolve/diff still covers every collected test — `--limit` scopes the write
phase only. Dry-run is unchanged: the flag is accepted, the planned limit is
echoed (`limit: N planned`), and nothing is written. Outcomes that produce no
write (skipped tests, unchanged cases, outcomes with no matching Test Case)
are not eligible and consume nothing. A failing write still consumes a slot.
`0` disables the limit (default: unset); negative values are rejected.
Re-running without `--limit` picks up the skipped items (beteljira is
idempotent), so `--limit` is a canary for the first live apply — cf.
`ansible-playbook --limit`, `terraform apply -target`.

Note: in `test-run --execute`, the best-effort refresh of the Test Case's
automation/source URL field (only-if-changed) is **not** governed by
`--limit`; nor are `--activate` workflow transitions on created cases
(activation rides on an item that already consumed a slot).
See [upsert semantics](upsert-semantics.md#applying-only-the-first-n-writes-limit).

## Update scoping with `--update-fields` and `--show-all-diffs`

`test-case` accepts `--update-fields a,b,c` (comma-separated) — overrides the
profile's `[case] update_fields`, the list of fields eligible for update
writes. `--update-fields ""` disables case updates entirely (creates are
unaffected). Default: the profile's value (rheltest: `customfield_10933`
only). Labels are always union-merged with the stored set on update, and the
external/reference URL field (`customfield_10766` on RHELTEST) is write-once —
neither is ever written on update, even if listed explicitly.

By default the live resolve/diff printout shows only in-scope diffs per case,
write-once suppressions (`preserved (write-once)`), and a one-line
`hidden diffs (out of scope): k fields preserved`. Pass `--show-all-diffs` to
print every would-be diff across buckets A/B/C, tagged with its disposition
(`[A] in scope`, `[C] preserved (out of scope)`, `[B] preserved (write-once)`,
`[B] preserved (union: never drop stored)`). See
[upsert semantics](upsert-semantics.md#field-buckets-update-scoping).

::: mkdocs-click
    :module: beteljira.cli
    :command: main
    :depth: 1
    :prog: beteljira
