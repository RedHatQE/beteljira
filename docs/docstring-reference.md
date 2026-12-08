# Docstring reference

Beteljira reads **Betelgeuse-style RST field-list docstrings**. If your tests
already carry `:id:`/`:title:`/`:steps:`/`:expectedresults:`, they work
unchanged.

## Field list syntax

```
:field: value                    # single-line value
:field:
    indented block               # multi-line value
    1. a numbered list           # lists become real lists
    - a bulleted list            # bullets are supported too
```

- Field names are case-insensitive and lowercased.
- Duplicate fields: last one wins.
- Blank lines inside a numbered list are ignored (items may wrap).
- Inline markup — double-backtick literals (``rhc connect``), `*emphasis*` —
  is stripped to plain text.
- Empty fields normalize to empty strings.

## Standard fields

| Field | Type | Notes |
|---|---|---|
| `:id:` | string | **Unique identifier.** Used as the Test Case lookup key. Defaults to the junit id (`module.Class.test_method`) when absent. |
| `:title:` | string | Test Case summary (first line used). |
| `:description:` | string | Test Case description, plain text. |
| `:steps:` | list | Numbered list of steps. |
| `:expectedresults:` | list | Numbered list of expected results; pairs 1:1 with `:steps:` when both are numbered lists. |
| `:tags:` | string | Free text; `:tags: Tier N` sets the Tier custom field under the RHELTEST profile. |
| `:parametrized:` | enum | Ignored. Parametrization is read from the jUnit name suffix automatically. |

## Red Hat / conventional fields (consumed by the RHELTEST profile)

| Field | Type | Maps to |
|---|---|---|
| `:casecomponent:` | string | Jira component name |
| `:caseautomation:` | string | Label (verbatim value) |
| `:caseposneg:` | string | Label |
| `:subsystemteam:` | string | AssignedTeam option |
| `:reference:` | URL | External issue URL custom field |
| `:bug:` | URL | (same as `:reference:` — mapped by profile) |

## Requirements

For `beteljira validate` and CI, the following are required by default:

- `:id:`, `:title:`

Override with `--require FIELD` (repeatable, comma-separated values also
accepted), or pass no `--require` to use the defaults. Opt into the strict set
with `--require id,title,description,steps,expectedresults` or
`--require id --require title --require description --require steps --require expectedresults`.

Unknown fields are ignored by default (with a warning under `--strict` they
become errors).

## Module and class docstrings

Fields are merged with later-overriding-earlier precedence:

```
package __init__.py < module < class < function
```

So a `:casecomponent: rhc` in the module docstring applies to every test in
the file; a per-test `:casecomponent:` overrides it for that test only.

## Notes

- Docstrings written as f-strings (`f""":id: ..."""`) are not parsed as
  docstrings and the tests will be flagged for missing fields. Use plain
  docstrings.
- Async test functions are not collected (matching Betelgeuse and typical
  pytest usage).
