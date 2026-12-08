# Contributing

Thanks for contributing to beteljira. This project is a public, open-source
(GPLv3) tool for publishing pytest test results to Jira.

## Before you start

- Be respectful; see [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
- For substantial changes, open an issue first so we can discuss the design.
- For bugs, include the exact command you ran, the output, and — ideally — a
  minimal docstring/reproducer.

## Development setup

```console
$ python3 -m venv .venv && source .venv/bin/activate
$ pip install -e '.[test,docs]'
$ pytest          # must be green
$ mkdocs build --strict
```

## Workflow

1. Fork, branch from `main`.
2. Keep patches focused — one logical change per PR.
3. Add or update tests for any behavior change.
4. Update docs when you change user-facing behavior (`docs/`, `README.md`).
5. Run the checks below; everything must pass.

## Checks

```console
$ pytest                  # unit tests
$ ruff check src tests    # lint
$ ruff format src tests   # format
$ mkdocs build --strict   # docs build
```

## Commit style

Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
Keep commits logically atomic; avoid "fix everything" commits.

## Licensing

By contributing you agree your contributions are licensed under the same
terms (GPL-3.0-or-later). New source files should carry an SPDX copyright
header.

Do not include employer-confidential material (internal URLs, customer data,
operational details of Red Hat's infrastructure beyond what's public).
Profiles that encode site-specific mappings (Red Hat's RHELTEST profile) live
in `src/beteljira/profiles/` — additions should be generic enough to share.

## Reporting security issues

See [SECURITY.md](SECURITY.md). Do not open public issues for security
reports.
