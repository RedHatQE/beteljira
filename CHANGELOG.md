# Changelog

All notable changes to this project will be documented in this file.

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); semver.

## [0.1.0] — unreleased

### Added
- Initial public release.
- `beteljira validate` — docstring lint (required fields, unique `:id:`, `--strict` for unknown fields, `--format json` for CI).
- `beteljira test-case create` — create/update Jira Test Case issues from betelgeuse-style docstrings (upsert; idempotent).
- `beteljira test-run` — record jUnit results as Jira Test Result issues (upsert; one per fixVersion × architecture × parameters).
- Profiles: `basic` (vanilla Jira — Task/Sub-task, standard fields, label lookup) and `rheltest` (Red Hat RHELTEST project).
- Jira REST v3 client: Basic (email+API token), Bearer PAT, OAuth 2.0 client-credentials auth.
- Dry-run by default everywhere; `--execute` required to write.

### Changed
- **Parser is drop-in compatible** with betelgeuse's docstring grammar, with fixes: single-paragraph fields with leading inline markup no longer evaluate to `None`; empty fields normalize to `''`; files read as UTF-8.
