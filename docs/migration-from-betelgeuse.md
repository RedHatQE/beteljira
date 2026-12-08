# Migrating from betelgeuse

beteljira is a drop-in replacement for the betelgeuse workflows used for
Polarion. The docstrings stay; the CI commands change.

## Side-by-side

| betelgeuse | beteljira |
|---|---|
| `betelgeuse --config-module custom_betelgeuse_config test-case --dry-run tests/ PROJ out.xml` | `beteljira validate tests/` |
| `betelgeuse test-case tests/ RHELSS test-cases.xml` | `beteljira test-case create tests/ --profile rheltest --execute` |
| `betelgeuse test-run junit.xml tests/ user PROJ out.xml --custom-fields … && curl … /import/xunit` | `beteljira test-run junit.xml tests/ --profile rheltest --execute` |

Everything else betelgeuse did is either unsupported (XML generation,
Polarion plans) or folded into the two write commands.

## What changed in the docstrings

**Nothing.** Keep your `:id:`, `:title:`, `:steps:`, `:expectedresults:`,
`:tags:` — beteljira parses the same grammar.

`:parametrized: yes` is now ignored (parametrization is read from jUnit).

## Field mapping

| betelgeuse custom field (Polarion) | beteljira |
|---|---|
| `casecomponent` | `casecomponent` → Jira components (RHELTEST profile) |
| `caseautomation` | label (verbatim value) |
| `caseposneg` | label |
| `subsystemteam` | AssignedTeam option |
| `requirement` | optional `:requirement:` field; link via a profile later |
| `markers` | preserved in collected data; labels via `labels = [...]` if wanted |
| `upstream` | ignored (Polarion-specific) |
| `tcmscaseid` | ignored |

## jUnit matching

Same rules as betelgeuse: the match is `{classname}.{name}` with any
`[parametrize-id]` suffix stripped, against the dotted module/class/function
name as pytest reports it.

Run `pytest --junitxml=results.xml` from the same directory `beteljira
test-run` will be given as `source_path` (typically the repo root or the
tests directory), so the dotted names line up.

## Step-by-step migration (GitHub Actions example)

**Before** (`.github/workflows/betelgeuse_dry-run.yml`):

```yaml
- run: pip install betelgeuse
- run: PYTHONPATH=integration-tests/ betelgeuse --config-module custom_betelgeuse_config test-case --dry-run integration-tests/ PROJECT out.xml
```

**After**:

```yaml
- run: pip install beteljira
- run: beteljira validate integration-tests/
```

For result upload (in Jenkins/CI after the test run):

```yaml
- run: pytest --junitxml=results.xml integration-tests/
- run: beteljira test-run results.xml integration-tests/ --profile rheltest --fix-version rhel-10.4 --compose RHEL-10.4-20261125.1 --test-cycle CTC1 --execute
```
