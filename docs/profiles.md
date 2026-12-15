# Profiles

A **profile** is a TOML file that tells beteljira how to map your docstrings
into Jira issues. Everything site-specific lives in the profile — the core has
no custom fields, issue types, or workflows hardwired.

## Built-in profiles

| Name | Target | Use |
|---|---|---|
| `basic` | Any Jira (Cloud or DC) | Tasks/Sub-tasks, standard fields only. Good starting point. |
| `rheltest` | RHELTEST project | Red Hat's Test Case/Test Result issue types and custom fields. |

Select one with `--profile rheltest`, or point at your own file with
`--profile ./my-profile.toml`.

## Annotated example

```toml
[project]
key = "RHELTEST"
test_case = "Test Case"       # issue type name (or numeric id: 10239)
test_result = "Test Result"   # issue type name (or id: 10272)

[lookup]
field = "customfield_10591"   # JQL exact-match field used to find the Test Case
from = "id"                   # docstring field holding the key value
# For vanilla Jira: field = "labels", from = "id", label_prefix = "tc-"

[case]
summary = "{title}"
description = "description"                  # docstring field -> ADF paragraph
test_steps = "customfield_11498"             # ADF table of steps/expected results
test_steps_format = "table"                  # "table" = ADF table document; "text" = numbered text;
                                              # "wiki" = legacy wiki-markup (not accepted by RHELTEST)
components = "casecomponent"                 # docstring field -> Jira components (comma/newline split)
labels = ["caseautomation", "caseposneg"]    # docstring fields -> Jira labels (verbatim)
assigned_team_field = "customfield_10606"    # AssignedTeam option field
assigned_team_from = "subsystemteam"         # docstring field supplying the option value
# optional: map docstring team values that are not valid options to the valid one
# assigned_team_aliases = { "rhel-sst-csi-client-tools" = "subs-client-tools-null" }
tier_field = "customfield_11499"             # Tier option; parsed from :tags: 'Tier 1'
external_url_field = "customfield_10766"     # link to the old system (e.g. Polarion)
external_url_from = "reference"
automation_url_field = "customfield_10933"   # source URL (auto-detected blob+line link; see below)
# automation_url_template intentionally unset: beteljira auto-detects a
# blob+line link to the test's def line, pinned to the current commit SHA,
# from the tests' git remote at upload time. Set it (or pass
# --automation-script-format) to force a template.
# Fields allowed to be written on update (bucket A). Everything else is
# preserved on update — labels are union-merged with stored values,
# customfield_10766 is write-once. Empty list = case updates disabled.
# Unset = no restriction (guards above still apply).
update_fields = ["customfield_10933"]

[result]
summary = "{classname}.{name}"               # {classname} = Class or module leaf, {name} = test name
parameter_field = "customfield_11498"        # where "(p1, p2)" is written for parametrized runs
compose_field = "customfield_11500"          # Compose Version — differs per instance:
                                           # 11500 RHELTEST prod, 11501 RHELTEST stage,
                                           # 11178 general prod. Not on the create
                                           # screen: set via post-create PUT (see
                                           # upsert-semantics.md, "Test Results").
fix_version_field = "fixVersions"            # standard field
architecture_field = "customfield_10772"     # option
component_version_field = "customfield_10742"
labels_always = ["Automated"]                # always applied to created results
link = "subtask"                             # v1: result is a subtask of the case
description_template = "run_properties"      # built-in "Test Run Property" ADF table

[transitions]
pass = "3"          # numeric transition id, or a name like "Done"
fail = "4"

[upsert]
match = ["fixVersions", "customfield_10772", "customfield_11498"]  # dimensions identifying a result
ignore_labels = ["CTC1", "CTC2", "CUT", "RC", "RCBaseline", "RCQualification", "0Day"]

```

## Placeholders in templates

Available in any `{...}` in templates:

- Every docstring field (`{title}`, `{id}`, `{description}`, ...)
- `{classname}` — pytest class or module leaf name
- `{name}` — the test function name
- `{signature}` — dotted `module.Class.test_method`
- `{path}` / `{lineno}` — source location (`{path}` is repo-root-relative,
  forward slashes; `{lineno}` is the `def` line)
- `{remote}` / `{ref}` / `{branch}` — upstream repo HTTPS remote (normalized
  from SSH), the commit SHA at upload time (`{ref}`), and the branch name;
  only available for the automation URL template

## AssignedTeam aliases

Single-select option fields reject values that are not defined options
(HTTP 400). When the docstring's team value is not the option's name, map it
with `[case].assigned_team_aliases` (a TOML inline table or `[case.assigned_team_aliases]`
sub-table):

```toml
[case]
assigned_team_aliases = { "rhel-sst-csi-client-tools" = "subs-client-tools-null" }
```

- Applied at payload-build time; matching is exact first, then
  case-insensitive on whitespace-trimmed keys.
- Applied aliases are logged (once per value per process).
- A value with **no** matching alias and an alias map configured is sent
  **verbatim** (Jira will reject it) with a WARN listing the known aliases —
  extend the map instead of working around per-test values.
- With no alias map configured, the docstring value is passed through
  unchanged (vanilla Jira instances are unaffected).

## Automation / source URL

`case.automation_url_field` (e.g. RHELTEST's `customfield_10933`, "URL") is
refreshed on **every** upload with a best-attempt link to the test's source:

- Default: auto-detect from the tests' git checkout
  (`git -C <source path> remote get-url origin`), normalize SSH → HTTPS, and
  emit `{remote}/blob/{ref}/{path}#L{lineno}` (GitHub),
  `{remote}/-/blob/{ref}/{path}#L{lineno}` (GitLab), or the GitHub shape for
  unknown hosts (with a NOTE). `{ref}` is the current commit SHA — an
  immutable best-attempt link at time of upload — falling back to the
  branch name if the SHA cannot be detected.
- Override: `--automation-script-format` (flag) or
  `case.automation_url_template` (profile) wins over auto-detection and is
  used verbatim, with `{remote}`, `{ref}`, `{branch}`, `{path}`, `{lineno}`,
  `{id}` available as placeholders. The flag wins over the profile key.
- `test-run --execute` PUTs the case's automation URL field only when the
  stored value differs (it does one read per resolved case to compare).
  `test-run` dry-run never touches Jira; it prints the computed URL per
  matched test instead. `test-case` rebuilds the payload (and refreshes the
  field) on every run.
- If no git repo can be detected in auto mode, the field is left unset —
  a broken relative link is never written.

## Update scoping: `[case] update_fields`

By default (RHELTEST-oriented), beteljira treats the docstring as the source
of truth for case *content* but refuses to trample Polarion-migration
lineage on update. `[case] update_fields` lists the only field names that
may be written when an existing Test Case is updated:

```toml
[case]
update_fields = ["customfield_10933"]
```

- The outgoing PUT carries `changed ∩ update_fields`, minus the write-once
  external/reference URL field (never written on update; see
  [upsert semantics — field buckets](upsert-semantics.md#field-buckets-update-scoping)).
- Built labels are always union-merged with the stored set before diffing —
  writes never drop stored labels.
- `update_fields = []` disables case updates entirely (creates still happen).
- Unknown names are ignored with a WARN at startup — check for typos; the
  WARN lists the known field names.
- The key may be omitted (vanilla profiles): no restriction, guards still
  apply. `--update-fields a,b` overrides the profile; `--update-fields ""`
  empties it.
- Bucket C (summary/description/steps/components/AssignedTeam/Tier) is off
  on update by default; list those fields explicitly here only when you
  deliberately want docstring content to win on existing cases.

## Field names vs. field ids

Every field slot in a profile (`assigned_team_field`, `tier_field`,
`test_steps`, `parameter_field`, `fix_version_field`, `upsert.match`,
`[case] update_fields`, `lookup.field`, ...) accepts either:

- a **field id** — `customfield_11498` (passed through with canonical
  casing), or
- a **known system field** — `summary`, `description`, `components`, `labels`,
  `fixVersions`, `assignee`, `issuetype`, `parent`, `reporter`, `project`,
  `status` (case-insensitive, normalized to the canonical spelling), or
- a human-readable **field name** as shown in the Jira UI — `"Tier"`,
  `"Test Steps"`.

Names are site-specific, so they are resolved at run time against the Jira
instance via a single `GET /rest/api/3/field` call (a flat list of every
field visible to you), memoized per run. Matching is an exact,
case-insensitive comparison of the name. The built-in profiles use ids
exclusively and never trigger a request; resolution only happens when a
client is configured (`--execute`, or a live dry-run with credentials) and at
least one slot actually needs resolving.

- Exactly one match → the slot is transparently rewritten to the
  `customfield_NNNNN` id.
- Zero matches → the token is kept as-is and a WARN lists similarly named
  candidates (best-effort substring match, capped at 8). JQL and payloads will
  likely fail against Jira — fix the name or use the id.
- More than one match → the first match (in `/field` order) is kept and a
  WARN lists the matches (capped at 8).
- If the `/field` call itself fails: a run that will write (or do a live
  `--resolve`) aborts with a clear error before doing any work (fix Jira
  access, spell the slot as an id, or pass `--update-fields ''` to perform no
  case updates). A plain dry-run writes nothing, so it warns and keeps the
  names as-is instead of aborting.
- Offline flows (no credentials, validation, dry-run without a client) skip
  resolution silently; unresolved names are sent verbatim.

Only field *names* are resolved — never field *values*. Option values for
AssignedTeam / Tier, `[case].assigned_team_aliases`, labels, and transition
ids/names are untouched.

## Lookup strategies

| Strategy | profile | Behavior |
|---|---|---|
| Custom field | `customfield_10591` | `cf[10591] = "<:id:>"` exact match (RHELTEST) |
| Labels | `labels` + `label_prefix = "tc-"` | `labels = "tc-<:id:>"` exact match (vanilla Jira) |

## Writing your own

1. Start from `basic` and copy `examples/profiles/basic.toml`.
2. Fill in your project key, issue type names/ids, and the fields your Jira uses.
3. For option fields, the docstring value must match a defined option.
4. Validate with `beteljira test-case tests/ --profile my.toml --format json` —
   inspect the payloads before ever passing `--execute`.
