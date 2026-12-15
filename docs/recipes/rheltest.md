# Recipe: RHELTEST (Red Hat)

How CCT teams record test results in Red Hat's **RHELTEST** Jira project.

## Context

RHELTEST uses two issue types:

- **Test Case** — one per automated test, migrated from the RHELSS Polarion
  project on 2026-09-11
- **Test Result** — a subtask of a Test Case; one per (fixVersion,
  architecture, parameters)

Existing migrated Test Cases carry their docstring `:id:` in
`customfield_10591` ("id"), so beteljira can find parents with exact-match
JQL — no mapping file.

## 1. Point at your Jira

```console
$ export BETELJIRA_JIRA_URL=https://redhat.atlassian.net
$ export BETELJIRA_OAUTH_CLIENT_ID=...        # or BETELJIRA_EMAIL + BETELJIRA_API_TOKEN
$ export BETELJIRA_OAUTH_CLIENT_SECRET=...
$ export BETELJIRA_PROJECT=RHELTEST           # optional; rheltest profile defaults to this
```

## 2. Validate docstrings

```console
$ beteljira validate integration-tests/
```

## 3. Create/update Test Cases (idempotent)

```console
$ beteljira test-case integration-tests/ --profile rheltest            # dry-run: live resolve+diff (read-only)
$ beteljira test-case integration-tests/ --profile rheltest --execute  # targeted writes only
```

Useful for the initial backfill (virt-who) and for gap-filling (rhc has ~93
tests never tracked).

- Dry-run with credentials prints per case `CREATE`/`UPDATE`/`SKIP`/`FAIL`;
  for updates the field-level diff (`field: old → new`) is printed. Zero
  writes are made. Without credentials, an offline estimate is printed and
  clearly labelled (nothing is checked against Jira).
- Updates PUT only the fields that differ against the stored case — steps are
  written as an ADF table document, and the AssignedTeam docstring value is
  remapped through `[case].assigned_team_aliases` when it is not a valid
  RHELTEST option.
- **Scoped upload**: pass `--junit <junit.xml>` (env `BETELJIRA_JUNIT`) to
  restrict the corpus to the tests present in that jUnit — e.g. the tier1
  junit from the compose — instead of "the whole suite" or marker tricks.
- **Activation is opt-in**: created Test Cases stay Draft by default. Pass
  `--activate` (env `BETELJIRA_ACTIVATE=1`) to transition each newly created
  case to Active via the RHELTEST workflow (transition whose target is
  "Active"; update path never transitions; failure keeps the case in Draft
  with a WARN and never fails the run).

```console
$ beteljira test-case integration-tests/ --profile rheltest \
    --junit /path/to/junit-x86_64.xml --execute
```

## 4. Record results after a test run

```console
$ pytest --junitxml=junit.xml integration-tests/
$ beteljira test-run junit.xml integration-tests/ --profile rheltest \
      --compose RHEL-10.4-20261125.1 --test-cycle CTC1 --arch x86_64 \
      --build-url "$BUILD_URL" --report-url "$BUILD_URL/TestResultsReport/" \
      --component-version rpm-name-1.2.3-4.el10 --execute
```

- fixVersion is derived from `--compose` (RHEL-10.4-… → `rhel-10.4`; `-updates`
  composes → `.z`). Override with `--fix-version`.
- `--junit /path/to/junit.xml` restricts the source corpus to the tests that
  jUnit contains (same as the file passed as `JUNIT_PATH`) — upload only the
  tests a run would select.
- The final summary line prints `matched=N unmatched=M` (plus `would-create=K`
  or `created=K`; `would-update=U` is appended in dry-run when the live
  `--resolve` path finds existing results).
- With `--resolve`, a dry-run makes live **read-only** Jira calls: outcomes
  whose Test Case does not resolve are printed as
  `SKIP … — no matching Test Case found` (and excluded from the
  would-create count), and an outcome matching an existing Test Result
  prints `WOULD UPDATE <key>` instead of `WOULD CREATE`. Zero writes.
  Without `--resolve`, a plain dry-run prints an `OFFLINE ESTIMATE`
  banner — nothing is checked against Jira (even with credentials
  configured), and counts are not lookups.
- Architecture defaults to the host arch.
- `--test-cycle` records the CTC label; `--label` adds more (e.g. `FIPS_MODE`).
- `--component-version` records the NVR under test.

## 5. What gets written

**Test Case** (via `test-case`):

| Docstring | Jira field |
|---|---|
| `:id:` | customfield_10591 |
| `:title:` | summary |
| `:description:` | description (ADF) |
| `:steps:` / `:expectedresults:` | customfield_11498 (ADF table) |
| `:casecomponent:` | components |
| `:caseautomation:` / `:caseposneg:` | labels |
| `:subsystemteam:` | AssignedTeam (customfield_10606) — docstring values that are not valid options are remapped via `[case].assigned_team_aliases` (e.g. `rhel-sst-csi-client-tools` → `subs-client-tools-null`) |
| `:tags: Tier N` | Tier (customfield_11499) |
| `:reference:` | External issue URL (customfield_10766) |
| source blob+line link (auto-detected at upload time) | automation URL (customfield_10933) |

**Test Result** (via `test-run`):

| Input | Jira field |
|---|---|
| compose | customfield_11500 |
| fixVersion (derived) | fixVersions |
| architecture | customfield_10772 (option) |
| packages NVR | customfield_10742 |
| parameters | customfield_11498 |
| run context | description (ADF table) |
| outcome | workflow transition (PASS=3 / FAIL=4 / BLOCKED=5) |

Compose Version (customfield_11500) and Component Fix Version(s)
(customfield_10742) are **not on the Test Result create screen** — beteljira
sets them via a follow-up PUT right after creating the result (the same
create→edit pattern both prior-art uploaders use). If that PUT fails, the
created result is kept and the failure is reported as
`created <key> but setting <field> failed: <err>`; the run is not aborted.

## One result per fixVersion per case

This is the RHELTEST User Guide rule. Beteljira upserts: re-running a CTC
overwrites the existing result for that fixVersion/architecture/parameter
combination instead of piling up subtasks.

## Troubleshooting

- **"No matching Test Case found"** — the test's `:id:` isn't in
  customfield_10591 on any RHELTEST Test Case. Run `test-case --resolve`
  first to see the per-case outcome (and the exact diff that would be
  written) before `--execute` (or check for placeholder IDs in the docstring).
- **"HTTP 403"** — your bot account can't create issues in RHELTEST. Ask the
  working group to grant Create/Edit + transition permissions, same as the
  subscription-manager integration uses.
- **"ambiguous write"** — a network failure during a write. Check Jira before
  re-running.
