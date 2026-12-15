# QE runbook: RHELTEST upload from compose jobs

How QE manually triggers the RHELTEST Test Result upload from the CCT compose
Jenkins jobs, what to expect, and who to call when it breaks. For the CLI
itself, see [Recipe: RHELTEST](rheltest.md) and the [CLI reference](../cli-reference.md) —
this page is the runbook, not the manual.

## Who this is for, and why

Red Hat QE records pytest results for the `rhc` and `insights-client` compose
jobs in the **RHELTEST** Jira project. Polarion is retired and betelgeuse is
unmaintained; the upload path is now
[beteljira](https://github.com/RedHatQE/beteljira), wired into the compose
jobs as a post-run step (`uploadJiraReport` in rhsm-jobs, see
[reference](#links)). Compose jobs call it automatically on every run; this
page covers triggering it by hand, reading the output, and triaging failures.

## Triggering it manually

In Jenkins, open **rhc/compose** or **insights-client/compose** →
**Build with Parameters**:

| Parameter | Default | When to set |
|---|---|---|
| `UPLOAD_JIRA_REPORT` | `false` | Set `true` to run the upload step at all. |
| `JIRA_REPORT_EXECUTE` | `false` | Leave `false` for the first run (dry-run). Set `true` for real writes. |
| `JIRA_TEST_CYCLE` | _(empty)_ | CTC label, e.g. `CTC1`. |
| `JIRA_FIX_VERSION` | _(empty)_ | Override the fixVersion derived from the compose. |
| `JIRA_COMPONENT_VERSION` | _(empty)_ | NVR of the component under test. |

Recommended sequence:

1. **First run with `JIRA_REPORT_EXECUTE=false`.** Live RHELTEST lookups,
   zero writes. Read the counts (below), then decide.
2. **Then `JIRA_REPORT_EXECUTE=true`** to upsert Test Results — one per
   fixVersion × architecture × parameters. Re-running a CTC overwrites the
   existing result instead of piling up subtasks.

The step runs post-always: the upload happens even when tests fail, and a
failed upload marks the build **unstable**, never failed — the product build
is not held hostage by Jira. FIPS cells are uploaded with a `fips` marker so
they upsert separately from standard cells.

!!! note "Scope"
    Only the rhc and insights-client compose jobs expose these parameters.
    virt-who and yggdrasil are not wired (no Test Cases yet / not enabled).

## Attribution: who gets assigned the Test Result

- **UI trigger ("Build Now")** sets `BUILD_USER_ID`, and created Test Results
  get **you** as assignee.
- **API/CLI/token-triggered runs — and any run without a user cause — get no
  `BUILD_USER_ID`.** Created Test Results are left **unassigned**, and the
  RHELTEST auto-assign bot (CSI Client Tools Bugs Bot) picks them up. That is
  expected, not a bug. If you want your name on the results, click Build Now
  in the UI; do not curl the build URL.
- `--assignee` applies to **created** results only. Re-runs never
  re-attribute existing results — an unassigned result stays unassigned until
  the bot or a human picks it up.

## What the dry-run prints

Per cell you will see something like:

```text
DRY-RUN: no changes made to Jira
  WOULD CREATE integration-tests/test_connect.py::test_connect
  SKIP integration-tests/test_manpage.py::test_manpage — skipped tests do not produce results
77 to create, 0 to update, 10 skipped, 0 failed
matched=67 unmatched=0 would-create=77
```

- **matched** — tests whose docstring `:id:` matches a Test Case in RHELTEST
  (exact match on `customfield_10591`). Only matched tests produce results.
- **unmatched** — no case found; nothing is written for them. Check for
  placeholder `:id:` values or missing imports before assuming Jira is wrong.
- **would-create / skipped / failed** — self-explanatory; `failed` counts
  per-item errors, nothing is partially written silently.
- The dry-run issued by the compose job passes `--resolve`, so it does make
  (read-only) RHELTEST queries. A plain local `beteljira test-run` dry-run
  without credentials makes no Jira calls at all — don't read its counts as a
  live coverage statement.

### The rhc coverage caveat

The 2026-12-15 rhc tier1 import created 43 new Test Cases,
[RHELTEST-93645](https://redhat.atlassian.net/browse/RHELTEST-93645) …
[RHELTEST-93687](https://redhat.atlassian.net/browse/RHELTEST-93687), all in
**Draft** pending review. Results are recorded only for matched cases, but a
Draft case is an unreviewed case: until these are reviewed and Activated,
treat rhc RHELTEST reporting as covering the previously matched (Active)
estate only, and review/activate 93645–93687 before relying on the numbers.

## DEBUG fixtures for smoke tests

Reusable fixture for verifying the path end-to-end:

- [RHELTEST-76740](https://redhat.atlassian.net/browse/RHELTEST-76740) —
  DEBUG Test Case (`beteljira-debug-0001`), kept in Draft. Do not transition it.
- [RHELTEST-76741](https://redhat.atlassian.net/browse/RHELTEST-76741) —
  Test Result, PASS, assignee = CSI Client Tools Bugs Bot (created with no
  `BUILD_USER_ID` — demonstrates the bot path).
- [RHELTEST-76744](https://redhat.atlassian.net/browse/RHELTEST-76744) —
  Test Result, PASS, assignee = J.C. Molet (created via UI trigger —
  demonstrates attribution).

## Failure triage

Read the `beteljira test-run` section of the console log first. Two buckets:

**Product/test failures are QE's to debug.** The upload runs regardless; a
red compose does not mean the upload failed. Known signatures:

- **SELinux AVC** (`denied { name_connect }`, `insights_core_t`,
  `test_register_auth_proxy`, `aws_token.json` setattr) — known product/policy
  bucket for insights-client, not the upload path.
- **Lightspeed registration failures** (`rhc connect` fails at the Lightspeed
  step, e.g. org 20008446 / stage reachability) — Lightspeed owner, not
  beteljira.
- **Vault candlepin stage** (`VaultError`, missing keys at the stage candlepin
  path) — infra/Vault, not beteljira.

**Tooling failures go to the beteljira maintainers.** Client crashes, Vault
errors from the upload step itself, HTTP 4xx/5xx from Jira, tracebacks in the
`beteljira` output. File a CCT card or open an issue at
<https://github.com/RedHatQE/beteljira/issues> and attach the build URL plus
the `--report` HTML artifact (or the console-log excerpt of the upload step) —
`--report report.html` writes a self-contained report you can drop into the
ticket. See [CLI reference — self-contained run reports](../cli-reference.md#self-contained-run-reports-with-report).

| Symptom | Bucket | Contact |
|---|---|---|
| Tests red, upload step green | product/test | QE team |
| `VaultError` / Vault 403 from the upload step | infra / Vault | Vault/CCT-CI owner |
| SELinux AVC in junit | product/policy | product/SELinux owner |
| Lightspeed step of `rhc connect` fails | infra/stage or Lightspeed | Lightspeed owner |
| `HTTP 400` / traceback from beteljira | tooling | beteljira maintainers (CCT card or GitHub issue) |
| `matched=0` on a suite that should match | lookup | check `:id:` vs `customfield_10591`; then beteljira maintainers |

## Links

- Docs site: <https://redhatqe.github.io/beteljira/>
- Repository: <https://github.com/RedHatQE/beteljira> (issues live here)
- [Recipe: RHELTEST](rheltest.md) — CLI usage, field mapping, troubleshooting
- `vars/uploadJiraReport.groovy` in `RHSM-QE/rhsm-jobs` (rhsm-jobs) — the
  compose-job step; parameters are declared in `src/jobs/cctBaseJob.groovy`.
  Reference only; you should not need to read it to trigger a run.
- Key RHELTEST issues: [RHELTEST-76740](https://redhat.atlassian.net/browse/RHELTEST-76740)
  (DEBUG case), [RHELTEST-76741](https://redhat.atlassian.net/browse/RHELTEST-76741) /
  [RHELTEST-76744](https://redhat.atlassian.net/browse/RHELTEST-76744) (proof runs),
  [RHELTEST-93645](https://redhat.atlassian.net/browse/RHELTEST-93645)–[RHELTEST-93687](https://redhat.atlassian.net/browse/RHELTEST-93687)
  (rhc import, Draft)
- Tracking: CCT-3276 (epic, "Post Test Results for csi-client-tool components
  to Jira RHELTEST")
