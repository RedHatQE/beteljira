# Changelog

All notable changes to this project will be documented in this file.

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); semver.

## [0.1.0] — unreleased

### Added
- Initial public release.
- `beteljira validate` — docstring lint (required fields, unique `:id:`, `--strict` for unknown fields, `--format json` for CI).
- `beteljira test-case` — create/update Jira Test Case issues from betelgeuse-style docstrings (upsert; idempotent).
- `beteljira test-run` — record jUnit results as Jira Test Result issues (upsert; one per fixVersion × architecture × parameters).
- Profiles: `basic` (vanilla Jira — Task/Sub-task, standard fields, label lookup) and `rheltest` (Red Hat RHELTEST project).
- Jira REST v3 client: Basic (email+API token), Bearer PAT, OAuth 2.0 client-credentials auth.
- Dry-run by default everywhere; `--execute` required to write.
- **`test-case` dry-run now performs a live, read-only resolve+diff when Jira credentials are configured.** Per case it prints `CREATE`/`UPDATE`/`SKIP`/`FAIL`; updates print the field-level diff that would be written (`field: old → new`, truncated). Zero writes. `--resolve` forces the live path and fails clearly without credentials. Without credentials a clearly-labelled offline estimate is printed instead (every collected test counted as to-create; no Jira contact).
- **`--junit <path>` (env `BETELJIRA_JUNIT`) on `test-case` and `test-run`** — restrict the collected corpus to tests whose `(module, function)` pair appears in the given jUnit XML. Matching is by `base_id` (classname.name with the `[parametrize-id]` suffix stripped), identical to jUnit↔source correlation, so the tests that would be selected for a run (e.g. CI's tier1 junit) can be uploaded without duplicating marker logic. Prints how many tests were kept/filtered out.
- **`[case].assigned_team_aliases`** (profile TOML) — map docstring `:subsystemteam:` values that are not valid AssignedTeam options to the valid option at payload-build time (e.g. `rhel-sst-csi-client-tools` → `subs-client-tools-null` in the built-in `rheltest` profile). Matching is exact, then case-insensitive. Aliases applied are logged (once per value per process); values with no matching alias are sent verbatim with a WARN listing the known aliases. Alias maps must be string→string tables (validated at profile load).
- `test-run` prints a final `matched=N unmatched=M` summary line (plus `would-create=K` in dry-run, `created=K` with `--execute`).
- `test-case --resolve`: see above (new flag on `test-case`).
- Case update writes are now targeted — see Changed.
- `beteljira test-run --assignee SSO|EMAIL|accountId` (env: `BETELJIRA_ASSIGNEE`; flag wins) — set the Jira accountId as assignee on **created** Test Results, for manually triggered runs (e.g. Jenkins `BUILD_USER_ID`). Resolution is read-only: SSO ids go through `<id>@redhat.com` exact-emailAddress match (case-insensitive), `@`-values are used as emailAddress, `<digits>:<uuid>` values that exist are used directly. Zero/ambiguous matches, non-human (bot/shared) or inactive accounts, or any lookup error ⇒ result created **unassigned** (never fails the upload). Test Cases are never assigned; existing Test Results keep their assignee on update (a later manual re-run does not re-attribute an existing result — trade-off: re-attribution requires deleting/re-creating the result or a manual assign). Bots are never assigned. Raw email addresses are never logged. Dry-run `--resolve` prints the resolved displayName/accountId (or the reason for unassigned) per matched case and writes nothing.

### Changed
- **Case updates now PUT only the fields that differ — never a blanket full-payload PUT.** The stored issue is fetched and compared field-by-field client-side (`beteljira.diff`): ADF documents compare structurally after normalization (node type/text whitespace/marks content/order significant; node-level attrs and top-level `version` ignored), strings compare whitespace-collapsed, lists as sets, option objects on `value`, issue types on the lower-cased `name` (else `id`). Cases with no differences are skipped without any write. Fields whose stored value cannot be canonicalized are kept (never overwritten) and reported via warnings. `test-run`'s automation-URL refresh (cf[10933]) routes through the same comparison helper. See docs/upsert-semantics.md.
- **`[case] test_steps_format = "table"` now writes an ADF table document** (was: wiki-markup string). `"wiki"` is available for the legacy wiki-markup string (rejected by RHELTEST); `"text"` is unchanged. See Fixed.
- **Parser is drop-in compatible** with betelgeuse's docstring grammar, with fixes: single-paragraph fields with leading inline markup no longer evaluate to `None`; empty fields normalize to `''`; files read as UTF-8; wrapped paragraph lines join with single spaces.
- **`validate`'s default required fields are now `id` and `title`** (previously the CCT-tuned `id, title, description, steps, expectedresults`). Pass `--require` (repeatable / comma-separated) to re-enable stricter checks.

### Fixed
- Jira client: `search_jql` uses the live `/rest/api/3/search/jql` endpoint (the old `POST /rest/api/3/search` returns 410 Gone on Cloud) with `nextPageToken` pagination; `_sanitize_error_body` no longer crashes on non-dict JSON bodies; name-based transitions resolve to numeric ids via `GET /transitions` (Cloud rejects `{"transition": {"name": ...}}`).
- Created Test Cases now carry the lookup key (`tc-<id>` label for basic, `customfield_10591` for rheltest), making `test-case` idempotent on reruns.
- Lookup key lookups are JQL-escaped (`jql_escape`); ambiguous exact matches now raise instead of silently picking one.
- Collector: `async def` tests are collected; a single unparseable file no longer aborts the run; `.venv`/`node_modules`/`tmp`/`build`/`dist` are skipped.
- JSON output honors write failures (exits non-zero) in both `test-case --execute` and `test-run --execute`.
- **Test Result upsert match on the parameter field is now exact and symmetric** (was substring-in / skip-when-empty), so a standard cell can no longer match or overwrite the FIPS cell's subtask (or vice versa), including parametrized runs.
- **Test Result parameter field is now written and matched as ADF.** RHELTEST stores `customfield_11498` as an Atlassian Document Format document; beteljira previously wrote a plain string (rejected/lossy on live Jira) and compared the stored ADF dict against plain strings (never matched, duplicating subtasks on every rerun). The payload is now ADF, and matching normalizes both plain strings and ADF (whitespace-collapsed).
- Parameter-field comparison uses only the text from `Parameter Values:` onward ("parameter discriminator"), so boilerplate prose may change without breaking upsert re-matching, and RHELTEST subtasks written by the Java harness (same tail) now re-match instead of duplicating.
- **Case Test Steps (`customfield_11498`) are now written as an ADF table document.** RHELTEST requires ADF on this field and rejected beteljira's wiki-markup string with HTTP 400 (both create and update). beteljira's case path never had the result path's ADF treatment. Steps are a `# | Step | Expected Result` table; multi-line cell text uses hardBreaks.
- **AssignedTeam `rhel-sst-csi-client-tools` no longer rejected (HTTP 400) on RHELTEST.** The built-in rheltest profile aliases it to `subs-client-tools-null` via `[case].assigned_team_aliases` (the imported cases' team). Other sites: configure the map (or leave it unset to pass docstring values verbatim).
