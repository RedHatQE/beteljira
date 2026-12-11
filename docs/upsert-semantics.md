# Upsert semantics

Every write in beteljira is an **upsert** — re-running a command never creates
duplicates.

## Test Cases

Per test (matched by its `:id:` docstring field against the profile's lookup
field):

1. Search for an existing Test Case
2. **Found** → update it in place
3. **Not found** → create it

Lookup = exact match on the profile's `lookup.field` (custom field, or a
label like `tc-<uuid>` on vanilla Jira). There is deliberately no fuzzy match:
if `:id:` is wrong or missing, a new Test Case is created.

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
