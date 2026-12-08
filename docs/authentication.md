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
