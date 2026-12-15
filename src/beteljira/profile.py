# SPDX-License-Identifier: GPL-3.0-or-later
"""Profile loading and validation.

A profile is a TOML file describing how docstring fields map to Jira fields,
which issue types to use, and how results are upserted. Profiles make the
tool site-agnostic: nothing in beteljira is specific to Red Hat's RHELTEST
project or to any custom field scheme.
"""

from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib


DEFAULT_BASIC_PROFILE = "basic"

_BUILTIN_PROFILES_DIR = Path(__file__).resolve().parent / "profiles"


class ProfileError(Exception):
    """Raised when a profile cannot be loaded or is invalid."""


@dataclass
class IssueTypeMapping:
    name: str = ""  # issue type name, e.g. "Test Case"
    id: str = ""  # or issue type id

    @classmethod
    def from_value(cls, value, what):
        if isinstance(value, dict):
            return cls(name=value.get("name", ""), id=value.get("id", ""))
        if value is None:
            return cls()
        value = str(value)
        # Bare ids are quoted in TOML, so a pure-digit string is an id.
        if value.isdigit():
            return cls(id=value)
        return cls(name=value)


@dataclass
class Profile:
    name: str = "custom"
    project: str = ""

    case_type: IssueTypeMapping = field(default_factory=IssueTypeMapping)
    result_type: IssueTypeMapping = field(default_factory=IssueTypeMapping)

    lookup_field: str = "labels"  # JQL field used to find the test case
    lookup_from: str = "id"  # docstring field to use as lookup value
    lookup_label_prefix: str = "tc-"  # used when lookup_field == 'labels'

    # Test case field mappings
    case_summary_template: str = "{title}"
    case_description_field: str = (
        "description"  # docstring field, plain text ADF paragraph
    )
    case_test_steps_field: str = ""  # e.g. customfield_11498 (empty = skip)
    # 'table' (ADF table document) | 'text' (numbered text) | 'wiki' (legacy wiki-markup table)
    case_test_steps_format: str = "table"
    case_components_from: str = (
        ""  # docstring field whose (\n, or ,)-separated values become components
    )
    case_labels_from: list = field(
        default_factory=list
    )  # docstring fields copied to labels (split on comma)
    case_assigned_team_field: str = ""
    case_assigned_team_from: str = ""
    # Alias map applied at payload-build time to the AssignedTeam value,
    # e.g. {"rhel-sst-csi-client-tools" = "subs-client-tools-null"} when the
    # docstring carries a team name that is not a valid AssignedTeam option.
    case_assigned_team_aliases: dict = field(default_factory=dict)
    case_tier_field: str = ""
    case_external_url_field: str = ""
    case_external_url_from: str = "reference"
    case_automation_url_field: str = ""
    # Empty means: auto-detect a blob+line link from the test's git repo at
    # upload time. Set explicitly to force a template ({remote}, {ref},
    # {branch}, {path}, {lineno}, {id} placeholders).
    case_automation_url_template: str = ""
    # Fields that may be written on update (bucket A — beteljira-owned).
    # None = no restriction (guards still apply); [] = case updates write
    # nothing at all. See docs/upsert-semantics.md ("Field buckets").
    case_update_fields: list | None = None

    # Test result field mappings
    result_summary_template: str = "{classname}.{name}"
    result_parameter_field: str = ""  # writes "(p1, p2)" for parametrized tests
    result_compose_field: str = ""
    result_fix_version_field: str = "fixVersions"
    result_architecture_field: str = ""
    result_component_version_field: str = ""
    result_test_steps_field: str = ""
    result_test_steps_format: str = "parameters"
    result_link: str = "subtask"  # 'subtask' (v1)

    # Transitions
    transition_pass: str = "3"
    transition_fail: str = "4"

    # Upsert semantics
    upsert_match: list = field(
        default_factory=list
    )  # list of field ids/aliases to match on
    ignore_labels: list = field(default_factory=list)

    # Description building
    description_template: str = "run_properties"

    # Labels that are always applied to created results (e.g. RHELTEST's "Automated")
    result_labels_always: list = field(default_factory=list)

    # Misc
    strict: bool = True


def _issue_type(value, what):
    try:
        return IssueTypeMapping.from_value(value, what)
    except Exception as exc:
        raise ProfileError(f"{what}: {exc}") from exc


def load_profile(source):
    """Load a profile from a filesystem path or a built-in name (e.g. 'rheltest')."""
    path = Path(source)
    if not path.exists():
        candidate = _BUILTIN_PROFILES_DIR / f"{source}.toml"
        if candidate.exists():
            path = candidate
    if not path.exists():
        raise ProfileError(
            f"Profile not found: {source!r} (built-in profiles live in {_BUILTIN_PROFILES_DIR})"
        )

    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except Exception as exc:
        raise ProfileError(f"Cannot parse profile {path}: {exc}") from exc

    return _build_profile(path.stem, data)


def load_builtin_profile(name):
    return load_profile(_BUILTIN_PROFILES_DIR / f"{name}.toml")


def _build_profile(name, data):
    project = data.get("project", {})
    case = data.get("case", {})
    result = data.get("result", {})
    upsert = data.get("upsert", {})
    transitions = data.get("transitions", {})

    unknown_top = set(data) - {
        "project",
        "lookup",
        "case",
        "result",
        "upsert",
        "transitions",
    }
    if unknown_top:
        raise ProfileError(f"Unknown profile sections: {sorted(unknown_top)}")

    profile = Profile(name=name)
    profile.project = project.get("key", "")
    profile.case_type = _issue_type(project.get("test_case"), "test_case type")
    profile.result_type = _issue_type(project.get("test_result"), "test_result type")

    lookup = data.get("lookup", case.get("lookup", {}))
    if isinstance(lookup, str):
        profile.lookup_field = lookup
    else:
        profile.lookup_field = lookup.get("field", profile.lookup_field)
        profile.lookup_from = lookup.get("from", profile.lookup_from)
        profile.lookup_label_prefix = lookup.get(
            "label_prefix", profile.lookup_label_prefix
        )

    profile.case_summary_template = case.get("summary", profile.case_summary_template)
    profile.case_description_field = case.get(
        "description", profile.case_description_field
    )
    profile.case_test_steps_field = case.get(
        "test_steps", profile.case_test_steps_field
    )
    profile.case_test_steps_format = case.get(
        "test_steps_format", profile.case_test_steps_format
    )
    if profile.case_test_steps_format not in ("table", "text", "wiki"):
        raise ProfileError(
            "[case].test_steps_format must be one of 'table' (ADF table document), "
            f"'text' (numbered text) or 'wiki' (legacy wiki-markup table); "
            f"got {profile.case_test_steps_format!r}"
        )
    profile.case_components_from = case.get("components", profile.case_components_from)
    profile.case_labels_from = list(case.get("labels", profile.case_labels_from))
    profile.case_assigned_team_field = case.get("assigned_team_field", "")
    profile.case_assigned_team_from = case.get("assigned_team_from", "")
    aliases = case.get("assigned_team_aliases", {}) or {}
    if not isinstance(aliases, dict):
        raise ProfileError(
            f"[case].assigned_team_aliases must be a table of string = string, "
            f"got {type(aliases).__name__}"
        )
    for alias_key, alias_value in aliases.items():
        if not isinstance(alias_key, str) or not isinstance(alias_value, str):
            raise ProfileError(
                "[case].assigned_team_aliases keys and values must be strings "
                f"(got {alias_key!r} = {alias_value!r})"
            )
    profile.case_assigned_team_aliases = dict(aliases)
    profile.case_tier_field = case.get("tier_field", "")
    profile.case_external_url_field = case.get("external_url_field", "")
    profile.case_external_url_from = case.get("external_url_from", "reference")
    profile.case_automation_url_field = case.get("automation_url_field", "")
    profile.case_automation_url_template = case.get("automation_url_template", "")
    update_fields = case.get("update_fields")
    if update_fields is not None:
        if not isinstance(update_fields, list):
            raise ProfileError(
                f"[case].update_fields must be a list of field names, "
                f"got {type(update_fields).__name__}"
            )
        cleaned = []
        for entry in update_fields:
            if not isinstance(entry, str) or not entry.strip():
                raise ProfileError(
                    f"[case].update_fields entries must be non-empty strings, "
                    f"got {entry!r}"
                )
            name = entry.strip()
            if name not in cleaned:
                cleaned.append(name)
        profile.case_update_fields = cleaned

    profile.result_summary_template = result.get(
        "summary", profile.result_summary_template
    )
    profile.result_parameter_field = result.get("parameter_field", "")
    profile.result_compose_field = result.get("compose_field", "")
    profile.result_fix_version_field = result.get("fix_version_field", "fixVersions")
    profile.result_architecture_field = result.get("architecture_field", "")
    profile.result_component_version_field = result.get("component_version_field", "")
    profile.result_test_steps_field = result.get("test_steps_field", "")
    profile.result_test_steps_format = result.get("test_steps_format", "parameters")
    profile.result_link = result.get("link", "subtask")
    profile.description_template = result.get("description_template", "run_properties")
    profile.result_labels_always = list(
        result.get("labels_always", profile.result_labels_always)
    )

    profile.transition_pass = str(transitions.get("pass", "3"))
    profile.transition_fail = str(transitions.get("fail", "4"))

    profile.upsert_match = list(upsert.get("match", profile.upsert_match))
    profile.ignore_labels = list(upsert.get("ignore_labels", profile.ignore_labels))

    # Validation
    problems = []
    if not profile.case_type.name and not profile.case_type.id:
        problems.append("project.test_case is required (name or id)")
    if not profile.result_type.name and not profile.result_type.id:
        problems.append("project.test_result is required (name or id)")
    if profile.result_link != "subtask":
        problems.append(
            f"result.link must be 'subtask' (only supported mode in v1), got {profile.result_link!r}"
        )
    if problems:
        raise ProfileError(f"Invalid profile {name}: " + "; ".join(problems))

    return profile
