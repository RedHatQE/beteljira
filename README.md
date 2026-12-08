# beteljira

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

## Status

🚧 Early development. See the [documentation](docs/index.md). Do not push to
`main` until the maintainers say so.

## Quick start

```console
$ pip install git+https://github.com/RedHatQE/beteljira.git
$ beteljira validate tests/          # lint docstrings
$ beteljira test-case create tests/  # dry-run: show what would be created/updated (default)
$ pytest --junitxml=results.xml
$ beteljira test-run results.xml tests/  # dry-run: show what results would be recorded
$ beteljira test-case create tests/ --execute   # actually writes to Jira
```

Dry-run by default; nothing is written to Jira until `--execute` is passed.

## Documentation

- [Docs site](docs/index.md) — quickstart, docstring reference, profile authoring, migration guide
- [Examples](examples/) — a demo pytest project and ready-made profiles

## License

GPL-3.0-or-later. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
