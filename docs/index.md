# beteljira

**beteljira** records Python/pytest test cases and test results in **Jira**.

Betelgeuse was the tool that Red Hat QE projects used to upload pytest tests
to Polarion. Polarion is retired, and betelgeuse is unmaintained. beteljira is
the successor — same docstring grammar, but Jira instead of Polarion, and
generic instead of Red Hat-specific.

## What it does

| Command | Purpose |
|---|---|
| `beteljira validate` | Lint test docstrings (required fields, unique `:id:`, no unknown fields with `--strict`). No Jira access needed. |
| `beteljira test-case create` | Create or update Jira "Test Case" issues from docstrings (upsert — idempotent). |
| `beteljira test-run` | Record jUnit results as Jira "Test Result" issues (upsert). |

Everything is **dry-run by default**: nothing is written to Jira until you pass
`--execute`.

## Install

beteljira is not on PyPI yet — install from source:

```console
$ pip install git+https://github.com/RedHatQE/beteljira.git
```

## Design principles

- **Generic core** — nothing Red Hat-specific in the codebase. Issue types,
  custom fields, workflow transitions, and upsert dimensions are all defined in
  **profiles** (TOML files).
- **Betelgeuse-compatible docstrings** — existing `:id:` / `:title:` / `:steps:`
  annotations keep working.
- **jUnit XML in** — no changes required to how your tests run.
- **Upserts everywhere** — re-running any command is safe and idempotent.

## How profiles work

A profile is a TOML file mapping docstring fields to Jira fields. Two profiles
ship with the tool:

- **`basic`** — works against any Jira (Cloud or Data Center) using only
  standard fields: `Task` for test cases, `Sub-task` for results, label-based
  lookup. A smoke test for newcomers.
- **`rheltest`** — Red Hat's RHELTEST project (Test Case / Test Result
  issue types, custom fields, CTC workflow). See
  [Recipe: RHELTEST](recipes/rheltest.md).

## Where to next

- [Quickstart](quickstart.md) — from `pip install` to a green dry-run in five minutes
- [Docstring reference](docstring-reference.md)
- [Profiles](profiles.md) — write your own
- [Migrating from betelgeuse](migration-from-betelgeuse.md)
