# Upsert semantics

Every write in beteljira is an **upsert** — re-running a command never creates
duplicates.

## Test Cases

Per test (matched by its `:id:` docstring field against the profile's lookup
field):

1. Search for an existing Test Case
2. **Found** → fetch it and PUT only the fields that differ (see
   [Targeted writes and field-level diffing](#targeted-writes-and-field-level-diffing));
   if nothing differs the case is skipped and not written
3. **Not found** → create it (see
   [Activation on create](#activation-on-create))

Lookup = exact match on the profile's `lookup.field` (custom field, or a
label like `tc-<uuid>` on vanilla Jira). There is deliberately no fuzzy match:
if `:id:` is wrong or missing, a new Test Case is created.

## Activation on create

By default, newly created Test Cases stay in their initial workflow status
(e.g. Draft on RHELTEST) — beteljira never activates on its own. With
`beteljira test-case --activate` (env `BETELJIRA_ACTIVATE=1`), the **create
path only** transitions each newly created case to **Active**: beteljira
queries the issue's available transitions and picks the one whose target is
"Active" — matched case-insensitively on the transition name or the target
status name. When several match, an exact `Active` (transition or target
status) is preferred; if no single transition can be picked unambiguously
the case is kept in its current status. The update path never transitions,
and activation failure — unknown transition, no match, ambiguous match, or
API error — is logged as a WARN and never fails the command. This mirrors
the estate-Active opt-in used by the kernel-FS prior art; Draft-by-default
remains the safe baseline.

## Targeted writes and field-level diffing

Updates never push a blanket full-payload PUT. On the update path the stored
issue is fetched, and every field in the built payload is compared against
the stored value; **only the fields that differ are PUT** — and only those
whose name appears in the effective `update_fields` scope (see
[Field buckets](#field-buckets-update-scoping)). If nothing is writable, the
case is reported as skipped and nothing is written at all.

Comparison rules (canonical form):

- **ADF documents** compare structurally after normalization: node type,
  text (whitespace-collapsed), marks (link `href` kept) and content order are
  significant; node-level `attrs` (e.g. table layout hints Jira may rewrite)
  and the top-level `version` key are ignored. Two ADF docs with the same
  semantic content compare equal even if Jira re-serialized the document.
- **Strings** compare with whitespace collapsed.
- **Lists** compare as sets (e.g. labels, components).
- **Option objects** (`{"value": ...}` — Tier, AssignedTeam, Architecture)
  compare on `value`; **component/version objects** on `name`; **issue
  types** on the lower-cased `name` when present (Jira echoes id and name
  together; beteljira payloads typically carry the name), else on `id`.

Conservative rule: when the stored value cannot be canonicalized (unexpected
shape), the stored value is **kept**, the field is not written, and a WARN
naming the field is emitted and included in the report. beteljira never
guesses over an unreadable stored value.

`beteljira test-case`'s dry-run uses the same machinery: with Jira
credentials configured it resolves and diffs every collected test read-only
and prints the per-field changes that would be written (`field: old → new`,
truncated). Without credentials it prints an offline estimate (every
collected test counted as to-create) clearly labelled as such — no Jira
contact is made. `--resolve` forces the live read-only path (credentials
required, zero writes).

By default the printout shows only the in-scope diffs plus one line,
`hidden diffs (out of scope): k fields preserved`, so the output stays
focused and honest. `--show-all-diffs` prints every would-be diff across all
buckets, each tagged `[A]`/`[B]`/`[C]` with its disposition (`in scope` /
`preserved (…)`).

`test-run --execute` refreshes the case's automation/source URL field with
the same only-if-changed discipline, routed through the same comparison
helper.

## Field buckets (update scoping)

The docstring is the source of truth for case **content** — but RHELTEST
also carries Polarion-migration lineage that beteljira must not trample.
Fields are divided into three buckets:

| Bucket | Ownership | Update behavior |
|---|---|---|
| **A** | beteljira-owned (source/automation URL, e.g. `customfield_10933`) | Always refreshed on update (subject to `update_fields` scope) |
| **B** | RHELTEST / migration lineage (`labels`, external/reference URL e.g. `customfield_10766`) | **Preserved.** Labels: union of stored+built, never dropped. External URL: **write-once** — never overwritten on update |
| **C** | Content mirror (summary, description, steps, components, AssignedTeam, Tier, …) | **Off** on update by default; opt in via `update_fields` |

Rules that hold on the update path regardless of `update_fields`:

- **Labels are union-merged**: the built labels are unioned with the stored
  set before diffing, so a write can never drop a stored label (e.g. the
  Polarion-imported `Positive`). Stored labels keep their order; built
  labels add anything new. If the docstring would have dropped stored
  labels, the raw would-be diff is reported as `preserved (union: never
  drop stored)`.
- **The external/reference URL is write-once**: if the stored field is
  non-empty it is *never* written on update — even if the field is listed
  in `update_fields`, and even if the docstring carries `:reference:`. The
  diff printout notes `preserved (write-once)`. On create the docstring
  value is written as usual. On update the field is never filled from the
  docstring at all (fill happens on create only).
- **`update_fields`** (profile `[case] update_fields`, override with
  `--update-fields`) lists the only fields eligible for update writes. The
  outgoing PUT carries `changed ∩ update_fields`, minus the write-once
  field. An **empty list means no case updates at all**. Unset (profiles
  without the key, e.g. `basic`) means no restriction — the guards above
  still apply. Unknown field names in `update_fields` are ignored with a
  WARN (check for typos).
- Updates report `SKIP … — no in-scope fields differ (k hidden diff(s)
  preserved)` when only preserved differences remain, and make no write.

The built-in `rheltest` profile ships `update_fields = ["customfield_10933"]`
— the first real import of a migrated project therefore refreshes only the
automation URL on matched cases; summary/steps/labels/Tier stay exactly as
stored. When you *do* want to re-baseline docstring content onto
docstring-true values (e.g. after agreeing content has drifted), that is a
deliberate, separate operation: a `--rebaseline` flag is planned for a
future round and is **not** implemented yet. Until then, changing bucket C
on existing cases means listing them explicitly in `update_fields` — with
the write-once and union guarantees still applied.

For orientation, bucket assignment: **A** = the configured automation URL
field; **B** = `labels` and the configured external URL field; **C** =
everything else.

## Test Results

Test Results are subtasks of the Test Case. A result is identified by the
dimensions listed in `profile.upsert.match` (default for RHELTEST:
`fixVersions` + Architecture + parameter string).

For each jUnit outcome (after or during correlation):

1. **skipped** tests produce **no result** (a skip is not a test result)
2. Otherwise, find a Test Result on the parent Test Case matching all
   `upsert.match` fields and the same label set (ignoring `upsert.ignore_labels`)
3. **Found** → update it and re-apply the PASS/FAIL transition
4. **Not found** → create it and apply the transition

**Compose Version and Component Fix Version(s) are set via a post-create
follow-up PUT.** RHELTEST's Test Result create screen does not carry Compose
Version (`customfield_11500`; `11501` on stage, `11178` on general prod) or
Component Fix Version(s) (`customfield_10742`) — a create carrying them is
silently stored as empty (the same create→edit split both prior-art uploaders
document). After `create_issue`, beteljira PUTs the Compose Version (when
configured and non-empty) and the Component Fix Version(s) (when set) as two
follow-up writes, which the create screen accepts. If a follow-up PUT fails,
the created Test Result is **kept** (never rolled back), an error is logged,
the failure is recorded as `created <key> but setting <field> failed: <err>`
in the report (so it is visible and the command exits non-zero), and the run
continues — a Compose Version miss never aborts the upload. The update path
is unchanged (already a full targeted PUT).

**Assignee** (`--assignee` / `BETELJIRA_ASSIGNEE`) is set on **created**
results only. On the update path the assignee is left untouched — attribution
stays with whoever the result was created for, so a later manual re-run does
not re-attribute an existing result. See
[Authentication — result attribution](authentication.md#result-attribution).

**Re-attribution on update (opt-in):** `test-run --reattribute` (env
`BETELJIRA_REATTRIBUTE`, default off) changes the update-path rule only. On
the update path, if the *resolved* `--assignee` differs from the assignee
stored on the existing result, the update PUT carries the new assignee
(one write, rides on the normal targeted update). The create path and
Test Cases are unchanged. Details:

- Same resolution rules as `--assignee` (exact `<id>@redhat.com`, exact
  emailAddress, or `<digits>:<uuid>` passthrough); resolution stays
  read-only and never fails the run.
- A stored assignee that is **missing or unparseable** is treated as
  "different" and re-attributed (logged at info level).
- An unresolvable or ambiguous assignee means **no re-attribution** plus a
  one-line warning; the result keeps its stored assignee. Bot/shared/
  inactive accounts are never assigned (resolution refuses them).
- Dry-run prints `ASSIGNEE-reattribute would set <name> from <old> to
  <new>` (or `ASSIGNEE-reattribute skips: unchanged`) and writes nothing; it
  needs `--resolve` to read the stored assignee. Without a client (plain
  dry-run) a NOTE is printed and nothing is checked.
- With `--execute`, a successful re-attribution prints `ASSIGNEE-reattribute
  set <name> from <old> to <new>`.
- **CTC caution:** a manual re-run with `--reattribute` moves attribution of
  every existing result it updates onto the re-runner (i.e. whatever
  `--assignee` resolves to). Attribution otherwise stays with the original
  creator; leave the flag unset unless moving it is intended.

This implements the RHELTEST User Guide rule of *one Test Result per
fixVersion per Test Case*.

### Dry-run output: matched/unmatched and would-create

A plain `test-run` dry-run **makes no Jira calls** and prints a clearly
labelled `OFFLINE ESTIMATE` banner saying so. Every non-skipped jUnit
outcome is counted and printed as a would-create; the final summary line
`matched=N unmatched=M would-create=K` uses `matched`/`unmatched` for the
jUnit↔source correlation only (outcomes whose classname maps to a collected
test vs. outcomes present in the jUnit but not collectable from `SOURCE_PATH`)
— it says nothing about whether the parent Test Cases exist. "0 to update" is
therefore structural in a plain dry-run, not a lookup result.

`test-run --resolve` performs live **read-only** Jira calls and the dry-run
then accounts for outcomes exactly as an apply would, minus the writes:
outcomes whose Test Case resolves to nothing are printed as
`SKIP <test> — no matching Test Case found` (named, not just counted), and an
outcome matching an existing Test Result prints `WOULD UPDATE <key>` instead of
`WOULD CREATE`. The summary line appends `would-update=U` when at least one
would-update exists; `--format json` exposes the same counts as a `counts`
object (`created`/`updated`/`skipped`/`failed`). Zero writes are made in either mode without `--execute`.

!!! warning "Reading RHELTEST dry-runs for rhc"
    rhc's imported RHELTEST Test Cases cover only a fraction of the tier1
    suite — a 2026-12 JQL sweep found **10 of 53** distinct rhc tier1 tests
    resolve to an existing imported case. A plain dry-run of something like
    `pytest -m tier1` therefore prints a would-create number that is mostly
    *outcomes whose Test Case does not exist yet*: at apply time those
    outcomes are skipped as `no matching Test Case found`, and re-running
    after `test-case` has imported the missing cases is the intended
    sequence. Always read `test-run --resolve` output (or run `test-case`
    first, then re-dry-run) before quoting any "to create" number for an
    rhc change as if it were the number of Test Results that will actually
    be written. The same asymmetry does not apply to insights-client, where
    the imported corpus resolves almost completely.

## One fixVersion, one result

If you run the same suite against rhel-10.4 and rhel-10.5, two Test Results
are created — one per fixVersion. If you re-run against the same fixVersion,
the existing result is updated in place (idempotent).

## Parametrized tests

Each jUnit `<testcase name="test_x[a-1-2]">` produces its own result, keyed by
the parameter string. `test_x[1]` and `test_x[2]` are separate results;
re-running updates each.

## Ties to architecture variants

Architecture is part of the upsert match for RHELTEST, so x86_64 and ppc64le
results coexist. Vanilla `basic` profile doesn't match on architecture —
it matches on fixVersion only.

## Applying only the first N writes (`--limit`)

`test-case` and `test-run` accept `--limit N` (env: `BETELJIRA_LIMIT`) for
**guarded applies**. With `--execute`, at most N writes are applied — a
**create or an update both count** — in **collection order**. Eligible
writes beyond the limit are reported as skipped with reason `skipped
(limit)` and a final line `limited: applied N of M eligible` is printed
(JSON output keeps its shape; the line goes to stderr there).

Semantics:

- **Write phase only.** Resolve/diff still covers every collected test;
  nothing about `--limit` reduces what is inspected or planned. Dry-run is
  a complete no-op for the limit: the flag is accepted and, if set, the
  planned limit is echoed (`limit: N planned`), but the report and its
  shape are unchanged.
- **What counts.** One slot per write actually attempted — the Test Case
  create/update in `test-case`, the Test Result create/update in
  `test-run`. Outcomes that produce no write (skipped tests, unchanged
  cases, outcomes with no matching Test Case) are **not eligible** and
  consume nothing. `creates + updates ≤ N` holds exactly; there is no
  separate allowance for one kind.
- **Order.** Collection order is the order: source files are traversed in
  sorted path order (deterministic across platforms), tests appear in
  docstring order within each file, parametrized cases in doc order, and
  multiple `SOURCE_PATH` arguments are processed in argument order. The
  first N eligible writes in that order are applied; the rest are skipped.
  This is deterministic — the same tree, arguments and Jira state produce
  the same selection.
- **Failures consume slots.** A write that raises still consumes a slot
  (a guard caps attempts, not just successes). The failed item is reported
  as failed, and subsequent eligible items — up to the remaining budget —
  are applied normally; beyond the budget they are `skipped (limit)`, not
  failed.
- **`0` disables** (like leaving the flag unset); negative values are
  rejected at argument parsing. `--limit` does not imply `--execute`;
  without `--execute` nothing is written, ever.
- **Scope of the guard.** In `test-run --execute`, the best-effort refresh
  of the Test Case's automation/source URL field (only-if-changed,
  bucket A) is a separate write that is **not** governed by `--limit`, and
  neither is its dry-run note. Likewise, the `--activate` workflow
  transition on created Test Cases (opt-in, `test-case` only) rides on an
  item that already consumed a slot — it is never attempted for items
  capped by the limit, but the transition itself is not counted against
  the budget. If you need a hard bound on total API writes, account for
  these separately.
- **Re-running is safe.** beteljira is idempotent, so `--limit` is a
  canary, not a checkpoint: inspect the first N results in Jira, then
  re-run without `--limit` — the capped items are upserted on the next run
  (creates won't duplicate; updates diff against the now-current state).

Why it exists: **first-apply safety**. The first live apply against a
migrated project (the RHELTEST backfill) should be a handful of writes you
can eyeball in Jira before committing to the rest — the same reason
`ansible-playbook --limit` canaries a subset of hosts and `terraform apply
-target` constrains a first apply. Bucket scoping (above) already keeps an
update diff minimal; `--limit` bounds the blast radius of the whole run.

## Created log (belt-and-braces dedup)

`test-case --created-log PATH` (env: `BETELJIRA_CREATED_LOG`; default
**disabled**) appends one `<unixtime>\t<issue_key>\t<docstring-id>` line per
successfully **created** Test Case. Before the cf[10591] lookup — and before
any Jira call for the test — any docstring `:id:` already present in the log
is reported as skipped with reason `created-log: …`, never as failed.

This exists for **repeated identical batch applies on a single host**: after
a large `--execute`, Jira's search index may lag real-time writes, so the
immediately-following run cannot see just-created issues through cf[10591].
The log closes that gap with a machine-local ledger.

!!! warning "The log goes stale; cf[10591] remains authoritative"
    The lookup field (`customfield_10591` on RHELTEST, or `tc-*` labels on a
    vanilla `basic` profile) is and remains the **primary** dedup. The log
    is a host-local, best-effort backstop:

    - it goes **stale across machines** — a log written on host A says
      nothing about host B;
    - it goes stale **across branches** — a branch recreated or re-pointed
      at a different logical project can carry an irrelevant log;
    - it never notices **out-of-band Jira edits** (an issue deleted or its
      `:id:` edited in Jira is invisible to the log).

    Rotate or delete the log at will; the next run degrades gracefully to
    cf[10591] alone. Never use the log as evidence of what exists in Jira.

Robustness rules (all deliberate):

- **Format**: one line per create, tab-separated unixtime, issue key and
  docstring `:id:`. Blank lines are ignored; malformed lines
  (wrong field count, non-numeric timestamp, empty key/id) are warned
  about and ignored — a corrupt log never aborts or crashes a run.
- **Size cap**: a file larger than 100 MiB is refused with a warning; the
  run proceeds using cf[10591] alone. Rotate/truncate the file to
  re-enable it.
- **Failures are warnings**: any I/O error while reading or appending is
  reported as a warning and never fails the command or its exit code. A
  created issue is never rolled back because the log could not be
  appended.
- **Default off**: unset flag and env var ⇒ nothing is read, written or
  warned — zero behavior change, on purpose.
- **No `-` sentinel**: the value is always a filesystem path; the log is
  never written to stdout/stderr.
- **Create path only**: updates and skips leave no trace in the log, and
  `test-run` Test Results are not tracked by it (they have their own
  upsert semantics — see above).

## What beteljira will not do

- No deletion of issues. Bad records get the `rheltest-archive` label (or your
  own equivalent) and your sprint hygiene process archives them.
- No blind retries. A network failure during a write raises an
  `JiraAmbiguousWriteError` — inspect Jira before re-running.
