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
$ beteljira test-case integration-tests/ --profile rheltest --execute
```

Useful for the initial backfill (virt-who) and for gap-filling (rhc has ~93
tests never tracked).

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
| `:steps:` / `:expectedresults:` | customfield_11498 (wiki table) |
| `:casecomponent:` | components |
| `:caseautomation:` / `:caseposneg:` | labels |
| `:subsystemteam:` | AssignedTeam (customfield_10606) |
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

## One result per fixVersion per case

This is the RHELTEST User Guide rule. Beteljira upserts: re-running a CTC
overwrites the existing result for that fixVersion/architecture/parameter
combination instead of piling up subtasks.

## Troubleshooting

- **"No matching Test Case found"** — the test's `:id:` isn't in
  customfield_10591 on any RHELTEST Test Case. Run `test-case --execute`
  first (or check for placeholder IDs in the docstring).
- **"HTTP 403"** — your bot account can't create issues in RHELTEST. Ask the
  working group to grant Create/Edit + transition permissions, same as the
  subscription-manager integration uses.
- **"ambiguous write"** — a network failure during a write. Check Jira before
  re-running.
