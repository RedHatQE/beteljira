# beteljira

[![CI](https://img.shields.io/github/actions/workflow/status/RedHatQE/beteljira/ci.yml?branch=main)](https://github.com/RedHatQE/beteljira/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/github/actions/workflow/status/RedHatQE/beteljira/docs.yml?branch=main)](https://redhatqe.github.io/beteljira/)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

**beteljira** is a command-line tool that reads pytest test cases annotated with
[Betelgeuse-style](https://github.com/SatelliteQE/betelgeuse) docstrings and
records test cases and test results in **Jira**.

Betelgeuse was the test-management front-end used by many Red Hat QE projects to
upload test cases and results to Polarion. Polarion is being retired, and
betelgeuse is unmaintained. **beteljira is its successor for Jira.**

- **Generic by design** — works against any Jira (Cloud or Data Center) and any
  custom field scheme. Site-specific mappings (issue types, custom fields,
  workflow transitions) live in *profiles*, not in the core.
- **Betelgeuse-compatible docstrings** — existing `:id:`, `:title:`, `:steps:`,
  `:expectedresults:` annotations keep working unchanged.
- **Reads jUnit XML** — no changes required to how your tests run.

`main` is the default branch; the current release is **0.1.0**.

## Install

beteljira is **not on PyPI yet** — install it from the `main` branch:

```console
$ pip install git+https://github.com/RedHatQE/beteljira@main
```

## Quickstart

```console
$ beteljira validate tests/                    # lint docstrings (no Jira access needed)
$ beteljira test-case --resolve tests/         # read-only: resolve + diff against Jira
$ beteljira test-run --resolve results.xml tests/   # read-only: resolve results against Jira
```

Everything is dry-run by default; nothing is written to Jira until you pass
`--execute`. See the [documentation](https://redhatqe.github.io/beteljira/) for
the full quickstart, docstring reference, profiles and migration guide.

## Documentation

- [Docs site](https://redhatqe.github.io/beteljira/) — quickstart, docstring
  reference, profile authoring, migration guide, upsert semantics
- [Examples](examples/) — a demo pytest project and ready-made profiles

## Development

Pull requests target `main`. See [CONTRIBUTING.md](CONTRIBUTING.md) for the
development setup (`pip install -e '.[test,docs]'`, `pytest`,
`mkdocs build --strict`).

Design notes live in the docs: [docs/upsert-semantics.md](docs/upsert-semantics.md)
covers the upsert/idempotency model, targeted field-level writes and dry-run
behavior. Releases are tracked in [CHANGELOG.md](CHANGELOG.md).

## Repository shape

- `src/beteljira/` — the package (CLI, collector, docstring parser, Jira client, profiles)
- `tests/` — unit tests (pytest)
- `docs/` — documentation sources (MkDocs Material; published to GitHub Pages)
- `examples/` — demo pytest project and ready-made profiles
- `scripts/` — development utilities (e.g. betelgeuse parity checks)

## License

GPL-3.0-or-later. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
