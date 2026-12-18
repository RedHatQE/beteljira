# CLI reference

See [Authentication — result attribution](authentication.md#result-attribution)
for the `--assignee` flag on `test-run` (SSO id / email / accountId → Jira
accountId, created Test Results only) and `--reattribute` (opt-in, update
path — re-assign an existing Test Result to the resolved assignee when it
differs from the stored one; default off).

## Re-attributing existing Test Results with `--reattribute`

`test-run` accepts `--reattribute` (env: `BETELJIRA_REATTRIBUTE`; **opt-in,
default off**). Whenever the update path writes an existing Test Result and
the resolved `--assignee` differs from the result's stored assignee, the
update PUT also sets the new assignee (one write — it rides on the normal
targeted update). Without the flag, updates never touch the assignee
(create-only attribution, the long-standing behavior). The create path is
unchanged either way, and Test Cases are never assigned.

Resolution uses the same rules as `--assignee` (exact `<id>@redhat.com`
match, exact emailAddress, or `<digits>:<uuid>` passthrough) and stays
read-only and failure-proof: an unresolvable or ambiguous assignee means no
re-attribution plus a one-line warning — the run never fails. Bot/shared/
inactive accounts are never assigned. A stored assignee that is missing or
unparseable is treated as "different" and re-attributed (logged at info
level).

Dry-run prints `ASSIGNEE-reattribute would set <name> from <old> to <new>`
(or `ASSIGNEE-reattribute skips: unchanged`) and writes nothing; reading the
stored assignee needs `--resolve`. With `--execute`, a successful
re-attribution prints `ASSIGNEE-reattribute set <name> from <old> to <new>`.

**CTC caution:** a manual re-run with `--reattribute` moves attribution of
every existing result it updates onto the re-runner (i.e. whatever
`--assignee` resolves to). Attribution otherwise stays with the original
creator; leave the flag unset for CTC re-runs unless moving it is intended.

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

## Activating existing Draft Test Cases with `test-case-activate`

`test-case-activate` transitions **existing** issues whose status is **Draft** to
**Active** — explicit selection only, never an implicit "activate every Draft" sweep.
`--activate` (above) only affects cases created in the same run; this command is for
backfilling issues that were imported or created earlier.

```console
$ beteljira test-case-activate --issue RHELTEST-93645,RHELTEST-93646          # dry-run plan
$ beteljira test-case-activate --from-file draft-keys.txt                     # one key per line
$ beteljira test-case-activate --from-file draft-keys.txt --execute           # apply
```

- **Selection (required):** `--issue KEY` (repeatable; comma-separated values accepted,
  keys deduplicated) and/or `--from-file PATH` (one key per line; blank lines and
  `#`-comments ignored). Running with no selector is a usage error — beteljira refuses.
- **Per key:** the issue is fetched; a missing or unreadable issue is `FAIL`; an issue
  whose status is not Draft is `SKIP` (the actual status is reported); a Draft issue is
  transitioned to Active via its own workflow transitions — the transition whose target
  status is Active is picked (matched case-insensitively on transition or target status
  name; an exact `Active` match is preferred). No transition id is hardcoded. A missing
  or ambiguous Active transition keeps the issue in Draft and is reported as `FAIL`.
- **Dry-run is the default** and writes nothing: each selected key is checked (read-only)
  and a plan is printed (`ACTIVATE`/`SKIP`/`FAIL` plus a counts line). `--execute`
  applies the transitions; without credentials the command refuses to run at all — the
  Draft check is the safety gate.
- **Post-verify (default on with `--execute`):** each activated issue is re-fetched and
  must read back as Active; a mismatch is `FAIL`. `--no-verify` disables the re-read.
  If a transition errors but the issue reads Active on re-check, it counts as activated
  with a `WARN` (a 5xx may still mean the write landed).
- **Idempotent:** re-running after activation reports `SKIP` (status is Active) for
  every key and exits 0. Exit code is 1 if any key fails, else 0.
- `--format json` emits a single JSON summary object (`execute`, `ok`, `counts`,
  per-key `activated`/`skipped`/`failed`/`warnings` lists); the exit-code contract is
  unchanged. `--jira-url` overrides `BETELJIRA_JIRA_URL`. Credentials are the same as
  every other command (see [authentication](authentication.md)).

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

## Self-contained run reports with `--report`

Both `test-case` and `test-run` accept `--report PATH`. At the end of the run
beteljira writes a single-file, self-contained report. The format is inferred
from the extension:

- `.html` — a styled single-file report (inline CSS, no external assets):
  header block (tool version, project, compose, test cycle, architecture,
  DRY-RUN/EXECUTE banner, UTC timestamp, git ref of the tests checkout when
  detected), one row per item, and a summary footer (totals by action and by
  fixVersion).
- `.md` — a Markdown pipe table with the same content and the same totals.

Columns: case key (or an http-less fallback: the docstring `:id:` or
`module::name`), action (`created`/`updated`/`skipped`/`failed`/`limited` —
`skipped (limit)` rows from `--limit` surface as `limited`), result key
(test-run only), fixVersion, arch, assignee displayName (created Test
Results only), compose, and a detail column (skip reason / failure message).

All interpolated values are escaped for the target format, and the write is
atomic (temporary file + `os.replace` in the destination directory), so a
reader never sees a half-written report. **A failure to write warns and never
fails the command or alters its exit code.** A missing or unknown extension
is a usage error *before* any Jira work happens. The report is informational
only — it is not a record of truth, and the only identity data it carries is
the assignee displayName of newly created Test Results.

## Belt-and-braces created-log dedup with `--created-log`

`test-case` accepts `--created-log PATH` (env: `BETELJIRA_CREATED_LOG`;
default **disabled**). When set, every newly **created** Test Case appends one
tab-separated line to PATH:

```
<unixtime>\t<issue_key>\t<docstring-id>
```

On later runs — *before* the cf[10591] lookup, with no Jira call made for the
test — any docstring `:id:` already present in the log is reported as
`SKIP … created-log …` (never as failed). This is a backstop for repeated
identical batch applies on one host, e.g. when a freshly created issue is not
yet visible to the cf[10591] JQL search (Jira indexing lag right after a large
apply).

!!! warning "cf[10591] remains the primary dedup"
    The lookup field (`customfield_10591` on RHELTEST) is authoritative;
    this log is **host-local best effort**. It goes stale across machines,
    across branches, and whenever Jira is edited out-of-band. Rotate or
    delete it freely — the next run falls back to cf[10591] alone. Never use
    it as evidence that an issue exists (or does not) in Jira.

Malformed lines are warned about and ignored; blank lines are skipped. If the
file exceeds 100 MiB it is refused: a warning is printed and the run falls
back to the cf[10591] lookup (rotate/truncate the file to re-enable). Any I/O
failure while reading or appending is a warning, never a failure. The flag is
a PATH, not `-` — output never goes to stdout/stderr by design (machine-file
footgun). Default off: zero behavior change, nothing is read or written.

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
