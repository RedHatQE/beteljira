# SPDX-License-Identifier: GPL-3.0-or-later
"""Build and upsert Test Case issues from collected tests."""

import logging
from dataclasses import dataclass, field

from beteljira.adf import plain_text_document, table_document
from beteljira.diff import canonical_value, diff_fields
from beteljira.fields import (
    docstring_context,
    parse_tier,
    render_template,
    split_list,
    truncate_summary,
    wiki_table,
)
from beteljira.jiraclient import JiraClientError, jql_escape
from beteljira.parser import pair_steps
from beteljira.sourceurl import compute_source_url

logger = logging.getLogger(__name__)

# Alias mappings already logged this process (dedupe noisy per-test warnings).
_alias_notes_logged = set()


def steps_adf_document(pairs):
    """ADF document for the case Test Steps field (customfield_11498 on RHELTEST).

    Same shape as the result-side ADF writes: a document wrapping a single
    table with columns ``# | Step | Expected Result``.
    """

    headers = ["#", "Step", "Expected Result"]
    rows = [
        [str(index + 1), step, result] for index, (step, result) in enumerate(pairs)
    ]
    return table_document(headers, rows)


def apply_assigned_team_alias(team, aliases):
    """Apply the profile's AssignedTeam alias map to ``team``.

    Returns ``(value, note)`` where ``note`` is one of:

    * ``"applied"`` — the value was rewritten via the alias map (exact or
      case-insensitive key match);
    * ``"unknown"`` — an alias map is configured but no entry matches, so the
      docstring value is passed through verbatim (Jira may reject it);
    * ``None`` — no alias map configured (value passed through verbatim).
    """

    normalized = str(team).strip()
    if not aliases:
        return normalized, None
    if normalized in aliases:
        return aliases[normalized], "applied"
    lowered = normalized.lower()
    for key, value in aliases.items():
        if key.strip().lower() == lowered:
            return value, "applied"
    return normalized, "unknown"


@dataclass
class UpsertReport:
    created: list = field(default_factory=list)  # list of (test, issue key or None)
    updated: list = field(default_factory=list)
    skipped: list = field(default_factory=list)  # (test, reason)
    failed: list = field(default_factory=list)  # (test, error message)
    # (test, message) for conservative decisions (e.g. stored value kept unread).
    warnings: list = field(default_factory=list)
    dry_run: bool = True

    @property
    def ok(self):
        return not self.failed


def _split_flags(value):
    if not value:
        return []
    return split_list(value)


def build_case_payload(test, profile, *, automation_script_format=None, repo=None):
    """Build the Jira 'fields' dict for a Test Case from a collected test.

    ``automation_script_format`` overrides the profile's template and the
    auto-detected blob+line link; see :func:`beteljira.sourceurl.compute_source_url`.
    """
    context = docstring_context(test)
    fields = {}

    summary = " ".join(render_template(profile.case_summary_template, context).split())
    fields["summary"] = truncate_summary(summary)

    description_value = context.get(profile.case_description_field)
    if description_value:
        if isinstance(description_value, list):
            description_value = "\n".join(str(item) for item in description_value)
        fields["description"] = plain_text_document(str(description_value))

    steps_text_field = profile.case_test_steps_field
    if steps_text_field:
        steps = context.get("steps")
        expected = context.get("expectedresults")
        pairs = pair_steps(steps, expected)
        if pairs:
            steps_format = profile.case_test_steps_format
            if steps_format == "table":
                fields[steps_text_field] = steps_adf_document(pairs)
            elif steps_format == "wiki":
                fields[steps_text_field] = wiki_table(
                    ["#", "Step", "Expected Result"],
                    [
                        [index + 1, step, result]
                        for index, (step, result) in enumerate(pairs)
                    ],
                )
            else:  # 'text'
                fields[steps_text_field] = "\n".join(
                    f"{i + 1}. {s} => {e}" for i, (s, e) in enumerate(pairs)
                )

    components = split_list(context.get(profile.case_components_from))
    if components:
        fields["components"] = [{"name": name} for name in components]

    labels = []
    for name in profile.case_labels_from:
        value = context.get(name)
        labels.extend(split_list(value))
    if labels:
        fields["labels"] = list(dict.fromkeys(labels))

    if profile.case_assigned_team_field and profile.case_assigned_team_from:
        team = context.get(profile.case_assigned_team_from)
        if team:
            value, note = apply_assigned_team_alias(
                team, profile.case_assigned_team_aliases
            )
            if note == "applied":
                marker = (str(team).strip(), value)
                if marker not in _alias_notes_logged:
                    _alias_notes_logged.add(marker)
                    logger.warning(
                        "assigned_team alias applied: %r -> %r "
                        "(profile [case].assigned_team_aliases)",
                        marker[0],
                        marker[1],
                    )
            elif note == "unknown":
                marker = ("unknown", str(team).strip())
                if marker not in _alias_notes_logged:
                    _alias_notes_logged.add(marker)
                    logger.warning(
                        "AssignedTeam %r is not in [case].assigned_team_aliases "
                        "(known aliases: %s); sending the docstring value "
                        "verbatim — Jira may reject it (HTTP 400). Add an alias "
                        "to the profile.",
                        str(team).strip(),
                        ", ".join(
                            f"{key!r} -> {val!r}"
                            for key, val in sorted(
                                profile.case_assigned_team_aliases.items()
                            )
                        ),
                    )
            fields[profile.case_assigned_team_field] = {"value": value}

    if profile.case_tier_field:
        tier = parse_tier(context.get("tags"))
        if tier:
            fields[profile.case_tier_field] = {"value": tier}

    if profile.case_external_url_field:
        external = context.get(profile.case_external_url_from)
        if external:
            fields[profile.case_external_url_field] = str(external)

    if profile.case_automation_url_field:
        url, _note = compute_source_url(
            test,
            profile,
            automation_script_format=automation_script_format,
            repo=repo,
        )
        if url:
            fields[profile.case_automation_url_field] = url

    issue_type_id = profile.case_type.id
    fields["issuetype"] = (
        {"id": issue_type_id} if issue_type_id else {"name": profile.case_type.name}
    )
    return fields


def case_fetch_fields(profile):
    """Field ids to GET when diffing a stored Test Case against a payload."""

    fields = ["summary", "description", "components", "labels", "issuetype"]
    for candidate in (
        profile.case_test_steps_field,
        profile.case_tier_field,
        profile.case_assigned_team_field,
        profile.case_external_url_field,
        profile.case_automation_url_field,
        profile.lookup_field if profile.lookup_field.startswith("customfield_") else "",
    ):
        if candidate and candidate not in fields:
            fields.append(candidate)
    return fields


def _persist_lookup_key(fields, test, profile):
    """Stamp the created issue with the lookup value so future runs find it."""
    context = docstring_context(test)
    value = context.get(profile.lookup_from)
    if not value:
        return
    if profile.lookup_field == "labels":
        labels = list(
            dict.fromkeys(
                [*fields.get("labels", []), profile.lookup_label_prefix + str(value)]
            )
        )
        fields["labels"] = labels
    else:
        fields[profile.lookup_field] = str(value)


def resolve_case_key(client, test, profile):
    """Find the Jira Test Case key for a collected test, or None."""
    context = docstring_context(test)
    key_value = context.get(profile.lookup_from)
    if not key_value:
        return None
    type_name = profile.case_type.name or profile.case_type.id
    escaped = jql_escape(key_value)
    if profile.lookup_field == "labels":
        jql = f'labels = "{profile.lookup_label_prefix}{escaped}" AND issuetype = "{jql_escape(type_name)}"'
    elif profile.lookup_field.startswith("customfield_"):
        jql = f'{jql_escape(profile.lookup_field)} = "{escaped}" AND issuetype = "{jql_escape(type_name)}"'
    else:
        jql = f'"{jql_escape(profile.lookup_field)}" ~ "{escaped}" AND issuetype = "{jql_escape(type_name)}"'
    issues = client.search_jql(jql, fields=["id", "key"], max_results=5)
    if len(issues) > 1:
        keys = ", ".join(str(i.get("key")) for i in issues)
        raise JiraClientError(
            f"Ambiguous Test Case lookup for :id: {key_value!r}: matched {len(issues)} issues ({keys}). "
            "Fix duplicate :id: values or disambiguate in Jira."
        )
    if issues:
        return issues[0].get("key")
    return None


def upsert_cases(
    client,
    tests,
    profile,
    *,
    dry_run=True,
    automation_script_format=None,
    repo=None,
):
    """Create or update Test Cases for collected tests.

    If ``client`` is None and ``dry_run`` is True, no Jira calls are made —
    payloads are returned for inspection. The automation/source URL field is
    rebuilt on every call, so an update re-points it at the best link known
    at time of upload.

    On the update path the stored issue is fetched and compared field-by-field
    (see :mod:`beteljira.diff`); only the fields that differ are PUT. When no
    field differs the case is reported as skipped ("no fields differ") and not
    written at all. Fields whose stored value cannot be canonicalized are kept
    (never overwritten) and reported via ``report.warnings``.
    """
    report = UpsertReport(dry_run=dry_run)

    for test in tests:
        fields = build_case_payload(
            test,
            profile,
            automation_script_format=automation_script_format,
            repo=repo,
        )
        try:
            if dry_run:
                report.created.append((test, None))
                continue
            key = resolve_case_key(client, test, profile)
            if key:
                stored = client.get_issue(key, fields=case_fetch_fields(profile)) or {}
                diff = diff_fields(fields, stored.get("fields") or {})
                for field_name, reason in diff.kept:
                    logger.warning(
                        "keeping stored value for %s on %s: %s",
                        field_name,
                        key,
                        reason,
                    )
                    report.warnings.append((test, f"{key} {field_name}: {reason}"))
                if not diff.changes:
                    report.skipped.append((test, f"{key}: no fields differ"))
                    continue
                client.update_issue(key, diff.payload_subset(fields))
                report.updated.append((test, key))
            else:
                _persist_lookup_key(fields, test, profile)
                fields["project"] = {"key": profile.project}
                key = client.create_issue(fields)
                report.created.append((test, key))
        except Exception as exc:  # noqa: BLE001 — collect, continue per test
            report.failed.append((test, str(exc)))

    return report


def refresh_automation_url(
    client,
    case_key,
    test,
    profile,
    *,
    automation_script_format=None,
    repo=None,
):
    """Best-attempt refresh of the case's automation/source URL field.

    PUTs ``{customfield_N: url}`` only when the stored value differs from the
    freshly computed one ("only changed fields" discipline). Returns
    ``(status, url, note)`` with status one of ``updated``, ``unchanged``,
    ``skipped`` (field not configured) or ``unavailable`` (no URL could be
    computed — Jira is not touched in that case). ``note`` carries a
    human-readable remark (e.g. unknown forge host) or None.
    """
    field = profile.case_automation_url_field
    if not field:
        return "skipped", None, None
    url, note = compute_source_url(
        test,
        profile,
        automation_script_format=automation_script_format,
        repo=repo,
    )
    if not url:
        return "unavailable", None, note
    issue = client.get_issue(case_key, fields=[field]) or {}
    current = (issue.get("fields") or {}).get(field)
    stored_text = current if isinstance(current, str) else str(current or "")
    if canonical_value(field, stored_text) == canonical_value(field, url):
        return "unchanged", url, note
    client.update_issue(case_key, {field: url})
    return "updated", url, note
