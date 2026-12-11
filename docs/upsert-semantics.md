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
3. **Not found** → create it

Lookup = exact match on the profile's `lookup.field` (custom field, or a
label like `tc-<uuid>` on vanilla Jira). There is deliberately no fuzzy match:
if `:id:` is wrong or missing, a new Test Case is created.

## Targeted writes and field-level diffing

Updates never push a blanket full-payload PUT. On the update path the stored
issue is fetched, and every field in the built payload is compared against
the stored value; **only the fields that differ are PUT**. If nothing
differs, the case is reported as skipped (`no fields differ`) and nothing is
written at all.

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

`test-run --execute` refreshes the case's automation/source URL field with
the same only-if-changed discipline, routed through the same comparison
helper.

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

**Assignee** (`--assignee` / `BETELJIRA_ASSIGNEE`) is set on **created**
results only. On the update path the assignee is left untouched — attribution
stays with whoever the result was created for, so a later manual re-run does
not re-attribute an existing result. See
[Authentication — result attribution](authentication.md#result-attribution).

This implements the RHELTEST User Guide rule of *one Test Result per
fixVersion per Test Case*.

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

## What beteljira will not do

- No deletion of issues. Bad records get the `rheltest-archive` label (or your
  own equivalent) and your sprint hygiene process archives them.
- No blind retries. A network failure during a write raises an
  `JiraAmbiguousWriteError` — inspect Jira before re-running.
