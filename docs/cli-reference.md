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

::: mkdocs-click
    :module: beteljira.cli
    :command: main
    :depth: 1
    :prog: beteljira
