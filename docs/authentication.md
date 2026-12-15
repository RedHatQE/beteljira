# Authentication

Beteljira authenticates with Jira via environment variables (recommended) or
CLI flags. Never commit tokens.

Required for every command that touches Jira:

- `BETELJIRA_JIRA_URL` — e.g. `https://your-instance.atlassian.net` (or your
  Jira Data Center base URL)

Pick **one** auth mode:

## Jira Cloud: email + API token

```console
$ export BETELJIRA_EMAIL=me@example.com
$ export BETELJIRA_API_TOKEN=$(cat ~/.atlassian-token)   # Atlassian API token
```

## Jira Data Center: personal access token (Bearer)

```console
$ export BETELJIRA_TOKEN=$PAT
```

## Jira Cloud: OAuth 2.0 client-credentials

For CI/bot accounts (e.g. Red Hat's "CSI Client Tools Bugs Bot" on
redhat.atlassian.net):

```console
$ export BETELJIRA_OAUTH_CLIENT_ID=...
$ export BETELJIRA_OAUTH_CLIENT_SECRET=...
$ export BETELJIRA_OAUTH_CLOUD_ID=...      # optional; discovered from /_edge/tenant_info
```

## Project selection

The profile's `project.key` is the default. Override with
`BETELJIRA_PROJECT` or `--project KEY`.

## Notes

- TLS verification is never disabled. If you need a private CA, set
  `REQUESTS_CA_BUNDLE=/path/to/ca.pem`.
- When writes fail with a network error, beteljira raises an *ambiguous write*
  error and refuses to blindly retry. Check Jira before re-running.

## Result attribution

For **manually triggered** `test-run` uploads (e.g. a Jenkins job started by a
human), the created Test Results can be attributed to the triggering person.
Our Jenkins library passes `BUILD_USER_ID` via this flag **only** on manual
triggers — scheduled/unattended runs stay unassigned.

```console
$ beteljira test-run junit.xml tests/ --profile rheltest \
      --assignee "$BUILD_USER_ID" --execute
```

- Precedence: `--assignee` flag > `BETELJIRA_ASSIGNEE` env var.
- The value is an SSO login id (`jmolet`), resolved via exact emailAddress
  match on `<id>@redhat.com`; an `@`-containing value is used as the
  emailAddress; a value shaped like an Atlassian `accountId`
  (`<digits>:<uuid>`) is looked up directly.
- Resolution is **read-only** against Jira user search. Exactly one match
  wins; zero or several matches (dual personal/alias accounts exist per
  person) leave the result **unassigned**. Bot/shared/inactive accounts are
  never assigned. Lookup failures never fail the upload.
- Only **created** Test Results carry the assignee. Test Cases are never
  assigned, and existing Test Results keep their assignee on update (a later
  manual re-run does not re-attribute an existing result) — unless you opt in
  to re-attribution (see below).
- `--reattribute` (env `BETELJIRA_REATTRIBUTE`; default off) lifts the
  update-path restriction: if the resolved assignee differs from the assignee
  stored on the existing result, the update PUT carries the new assignee. Same
  resolution rules, same bot/inactive refusal, same never-fail semantics; an
  unresolvable assignee means no re-attribution plus a one-line warning. A
  missing or unparseable stored assignee is treated as "different" and
  re-attributed.
  **CTC caution:** a manual re-run with `--reattribute` moves attribution of
  every existing result it updates onto the re-runner (i.e. whatever
  `--assignee` resolves to). Leave the flag unset for CTC re-runs unless you
  intend attribution to move — it is opt-in precisely because attribution
  would otherwise stay with the original creator. Dry-run prints `ASSIGNEE-reattribute would set <name> from
  <old> to <new>` (or `ASSIGNEE-reattribute skips: unchanged`) and writes
  nothing (needs `--resolve`).
- Dry-run: `--resolve` prints the resolved displayName/accountId (or the
  reason for leaving unassigned) per matched case without writing to Jira.
- Attribution logs only displayName/accountId — raw email addresses are
  never logged.
