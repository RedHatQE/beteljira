# SPDX-License-Identifier: GPL-3.0-or-later
"""Build and upsert Test Result issues from jUnit outcomes."""

import logging
import re
from dataclasses import dataclass, field

from beteljira.adf import paragraph, table, text_document, text_node
from beteljira.fields import (
    docstring_context,
    render_template,
    split_list,
    truncate_summary,
)
from beteljira.testcases import UpsertReport, effective_limit

logger = logging.getLogger(__name__)

_FIX_VERSION_RE = re.compile(r"(?i)rhel-?(\d+)\.(\d+)")


def derive_fix_version(compose):
    """Derive 'rhel-X.Y' (or '.z' for -updates) from a compose name like RHEL-10.4-20261125.1."""
    match = _FIX_VERSION_RE.search(compose or "")
    if not match:
        return ""
    suffix = ".z" if "updates" in (compose or "").lower() else ""
    return f"rhel-{match.group(1)}.{match.group(2)}{suffix}"


@dataclass
class RunContext:
    compose: str = ""
    fix_version: str = ""
    architecture: str = ""
    fips_mode: str = ""
    image_mode: str = ""
    package_mode: str = ""
    selinux_mode: str = ""
    cdn: str = ""
    entitlement_server: str = ""
    test_cycle: str = ""
    build_url: str = ""
    report_url: str = ""
    labels: list = field(default_factory=list)
    component_versions: list = field(default_factory=list)
    extra_properties: dict = field(default_factory=dict)

    def effective_fix_version(self):
        return self.fix_version or derive_fix_version(self.compose)


@dataclass
class ResultItem:
    test: object  # TestItem
    outcome: object  # JUnitOutcome
    case_key: str | None = None  # resolved parent Test Case
    dry_run: bool = True


def _always_labels(profile):
    return list(profile.result_labels_always)


def build_result_payload(item, profile, run):
    """Build the Jira 'fields' dict for one Test Result subtask."""
    test, outcome = item.test, item.outcome
    context = docstring_context(test)

    parameters = outcome.parameters
    params_text = f"({parameters})" if parameters else ""

    summary_context = dict(context)
    summary_context["params"] = params_text
    summary = render_template(profile.result_summary_template, summary_context).strip()
    summary = truncate_summary(summary)

    fields = {}
    fields["summary"] = summary

    description_table = build_run_properties_description(run)
    fields["description"] = description_table

    if profile.result_test_steps_field and parameters:
        fields[profile.result_test_steps_field] = (
            "This is the test result of a parametrized test case run with the following parameters.\n"
            f"Parameter Values: ({parameters})"
        )

    if (parameters or (run.fips_mode == "true")) and profile.result_parameter_field:
        # RHELTEST stores customfield_11498 as an ADF document — write ADF.
        params_text = (
            "This is the test result of a parametrized test case run with the following parameters.\n"
            f"Parameter Values: ({parameters})"
            if parameters
            else "fips"
        )
        # FIPS runs must not overwrite the standard cell's Test Result: fold a
        # "fips" marker into the parameter discriminator and match on exact
        # parameter equality (see _subtask_matches), so FIPS and standard
        # cells produce distinct upsert keys in both directions.
        if run.fips_mode == "true" and parameters:
            params_text = f"{params_text}, fips"
        fields[profile.result_parameter_field] = _parameter_adf(params_text)

    fix_version = run.effective_fix_version()
    if fix_version:
        fields[profile.result_fix_version_field] = [{"name": fix_version}]

    if profile.result_compose_field and run.compose:
        fields[profile.result_compose_field] = run.compose

    if profile.result_architecture_field and run.architecture:
        fields[profile.result_architecture_field] = [{"value": run.architecture}]

    if profile.result_component_version_field and run.component_versions:
        fields[profile.result_component_version_field] = ", ".join(
            run.component_versions
        )

    components = split_list(context.get(profile.case_components_from))
    if components:
        fields["components"] = [{"name": name} for name in components]

    labels = list(dict.fromkeys([*run.labels, *_always_labels(profile)]))
    if labels:
        fields["labels"] = labels

    return fields


def build_run_properties_description(run):
    """ADF document for the Test Run Property table (rhsm-qe format)."""
    rows = []
    for label, value in [
        ("Compose: ", f"[{run.compose}]" if run.compose else ""),
        ("Test Cycle: ", run.test_cycle),
        ("Architecture: ", run.architecture),
        ("FIPS Mode: ", run.fips_mode),
        ("Image Mode: ", run.image_mode),
        ("Package Mode: ", run.package_mode),
        ("SELinux Mode: ", run.selinux_mode),
        ("CDN: ", run.cdn),
        ("Entitlement Server: ", run.entitlement_server),
    ]:
        if value:
            rows.append((label, value))
    if run.build_url:
        rows.append(("Jenkins Build*: ", run.build_url))
    if run.report_url:
        rows.append(("Test Report*: ", run.report_url))
    for label, value in run.extra_properties.items():
        if value:
            rows.append((f"{label}: ", value))

    content = []
    if rows:
        content.append(table(["Test Run Property ", "Value "], rows))
    if run.build_url or run.report_url:
        content.append(
            paragraph(text_node("*Jenkins links are available for a limited time."))
        )

    return (
        text_document(*content)
        if content
        else text_document(paragraph(text_node("No run properties recorded.")))
    )


def _normalize_labels(labels):
    return {str(label).lower() for label in labels or []}


def _parameter_discriminator(value) -> str:
    """Comparison key for parameter discriminator values.

    RHELTEST stores customfield_11498 as an ADF document (extracted here);
    plain strings are also accepted. Comparison uses only the text from
    "Parameter Values:" onward so the human-readable boilerplate sentence
    is free to evolve without breaking upsert re-matching. Values without
    the marker (e.g. a bare "fips") compare as their full normalized text.
    """
    text = " ".join(_adf_text(value).split())
    idx = text.lower().find("parameter values:")
    return text[idx:] if idx != -1 else text


def _adf_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return str(value)
    out = []

    def walk(node):
        if not isinstance(node, dict):
            return
        if node.get("type") == "hardBreak":
            out.append("\n")
        text = node.get("text")
        if isinstance(text, str):
            out.append(text)
        for child in node.get("content") or []:
            walk(child)

    walk(value)
    return "".join(out)


def _parameter_adf(text: str) -> dict:
    """ADF document for the parameter discriminator (paragraph + optional hardBreak)."""
    first, sep, rest = text.partition("\n")
    nodes = [text_node(first)]
    if sep:
        nodes.append({"type": "hardBreak"})
        nodes.append(text_node(rest))
    return text_document(paragraph(*nodes))


def _label_match(sub_labels, requested_labels, ignore_labels):
    """Set-equality on labels with cycle labels ignored, empty = match everything."""
    requested = _normalize_labels(requested_labels) - _normalize_labels(ignore_labels)
    if not requested:
        return True
    return requested == (
        _normalize_labels(sub_labels) - _normalize_labels(ignore_labels)
    )


def _subtask_matches(subtask, fields, requested_labels, profile):
    sub_fields = subtask.get("fields", {})

    for match_field in profile.upsert_match:
        if match_field in ("fixVersions", profile.result_fix_version_field):
            want = (fields.get("fixVersions") or [{}])[0].get("name")
            have = {v.get("name") for v in sub_fields.get("fixVersions") or []}
            if want and want not in have:
                return False
        elif match_field == profile.result_architecture_field:
            want_arch = {
                v["value"] for v in fields.get(profile.result_architecture_field) or []
            }
            have_arch = {
                v.get("value", "") if isinstance(v, dict) else str(v)
                for v in sub_fields.get(profile.result_architecture_field) or []
            }
            if want_arch and not (want_arch & have_arch):
                return False
        elif match_field == profile.result_parameter_field:
            # Symmetric exact match: standard (empty) never matches a FIPS
            # subtask ("fips" / "…, fips") and vice versa.
            want_params = _parameter_discriminator(fields.get(match_field))
            have_params = _parameter_discriminator(sub_fields.get(match_field))
            if want_params != have_params:
                return False
        elif match_field == "labels" and not _label_match(
            sub_fields.get("labels"), requested_labels, profile.ignore_labels
        ):
            return False

    return True


def find_existing_result(client, case_key, fields, requested_labels, profile):
    """Find an existing upsertable Test Result subtask on the parent case."""
    parent = client.get_issue(case_key, fields=["subtasks"])
    subtasks = parent.get("fields", {}).get("subtasks", []) if parent else []

    result_type_name = profile.result_type.name
    result_type_id = profile.result_type.id
    fetch_fields = [
        field
        for field in {
            profile.result_parameter_field,
            profile.result_architecture_field,
            profile.result_fix_version_field,
            "labels",
            "fixVersions",
        }
        if field
    ]

    for subtask_stub in subtasks:
        subtask_stub_fields = subtask_stub.get("fields", {})
        issue_type = (
            subtask_stub_fields.get("issuetype", {})
            if subtask_stub_fields.get("issuetype")
            else {}
        )
        type_id = issue_type.get("id")
        type_name = issue_type.get("name")
        if result_type_id and type_id != result_type_id:
            continue
        if result_type_name and (type_name or "").lower() != result_type_name.lower():
            continue
        subtask = client.get_issue(subtask_stub["key"], fields=fetch_fields)
        if _subtask_matches(subtask, fields, requested_labels, profile):
            return subtask.get("key")
    return None


def upsert_results(
    client, items, profile, run, *, dry_run=True, assignee=None, limit=None
):
    """Create or update Test Result subtasks; returns an UpsertReport.

    ``items``: list of ResultItem with ``case_key`` resolved (or left None in
    dry-run mode when only payload checking is needed).

    In dry-run mode with ``client`` passed (i.e. ``--resolve``), outcome
    accounting mirrors execute mode read-only: outcomes with no resolved
    Test Case are reported as ``skipped ("no matching Test Case found")``,
    and each remaining outcome is checked against the parent case via
    :func:`find_existing_result` so ``report.updated`` (would-update) and
    ``report.created`` (would-create) reflect reality. Zero writes. With
    ``client=None`` (plain dry-run), every non-skipped outcome is reported
    as would-create.

    ``assignee``: optional resolved AssigneeResolution (see beteljira.assignee).
    Applied to *newly created* Test Results only. On the update path (the
    result already exists) the assignee is left untouched — attribution stays
    with whoever the result was created for.

    ``limit`` caps the number of writes attempted in a real apply (creates
    and updates both count), in collection order. Outcomes that produce no
    write (skipped tests, no matching Test Case) are not eligible and do not
    consume the budget. Eligible writes beyond the limit are reported as
    skipped with reason ``"skipped (limit)"``. A failing write still consumes
    a slot. ``None``/``0`` disables the limit. Ignored in dry-run mode.
    """
    report = UpsertReport(dry_run=dry_run)
    limit = effective_limit(limit)
    report.limit = limit
    applied = 0
    eligible = 0

    for item in items:
        test, outcome = item.test, item.outcome
        fields = build_result_payload(item, profile, run)
        item.dry_run = dry_run

        if outcome.status == "skipped":
            report.skipped.append((test, "skipped tests do not produce results"))
            continue

        transition = (
            profile.transition_fail
            if outcome.status in ("failure", "error")
            else profile.transition_pass
        )
        if profile.result_link == "subtask" and item.case_key:
            fields["parent"] = {"key": item.case_key}

        try:
            if dry_run:
                fields["issuetype"] = (
                    {"id": profile.result_type.id}
                    if profile.result_type.id
                    else {"name": profile.result_type.name}
                )
                if assignee is not None and assignee.resolved:
                    fields["assignee"] = {"accountId": assignee.account_id}
                if client is not None:
                    # Live read-only resolve happened (``--resolve``):
                    # mirror execute-mode accounting so the dry-run does not
                    # count outcomes that would be skipped at apply time.
                    # Read-only: get_issue + search only, zero writes.
                    if not item.case_key:
                        report.skipped.append((test, "no matching Test Case found"))
                        continue
                    existing = find_existing_result(
                        client,
                        item.case_key,
                        fields,
                        fields.get("labels") or [],
                        profile,
                    )
                    if existing:
                        # find_existing_result returns the result key, or —
                        # after #9 — the full issue dict. Normalize so the
                        # report and WOULD UPDATE line always carry the key.
                        existing_key = (
                            existing.get("key")
                            if isinstance(existing, dict)
                            else existing
                        )
                        report.updated.append((test, existing_key))
                    else:
                        report.created.append((test, None))
                    continue
                report.created.append((test, None))
                continue
            if not item.case_key:
                report.skipped.append((test, "no matching Test Case found"))
                continue

            fields["issuetype"] = (
                {"id": profile.result_type.id}
                if profile.result_type.id
                else {"name": profile.result_type.name}
            )
            fields["project"] = {"key": profile.project}

            existing = find_existing_result(
                client, item.case_key, fields, fields.get("labels") or [], profile
            )
            eligible += 1
            if limit is not None and applied >= limit:
                report.skipped.append((test, "skipped (limit)"))
                continue
            applied += 1
            if existing:
                # Update path: leave assignee untouched (attribution stays
                # with the result's creator; a later manual re-run does not
                # re-attribute an existing result).
                client.update_issue(existing, fields)
                report.updated.append((test, existing))
                client.transition_issue(existing, transition)
            else:
                create_fields = dict(fields)
                if assignee is not None and assignee.resolved:
                    create_fields["assignee"] = {"accountId": assignee.account_id}
                key = client.create_issue(create_fields)
                client.transition_issue(key, transition)
                # RHELTEST does not carry Compose Version (and Component Fix
                # Version(s)) on the create screen; like the prior-art
                # uploaders, set them via a follow-up PUT. A PUT failure never
                # rolls back the created issue and never aborts the run — it is
                # logged and reported as a failure naming the created key.
                post_create = []
                if profile.result_compose_field and run.compose:
                    post_create.append((profile.result_compose_field, run.compose))
                if profile.result_component_version_field and run.component_versions:
                    post_create.append(
                        (
                            profile.result_component_version_field,
                            ", ".join(run.component_versions),
                        )
                    )
                for field_name, value in post_create:
                    try:
                        client.update_issue(key, {field_name: value})
                    except Exception as exc:  # noqa: BLE001 — report, continue
                        logger.error(
                            "created %s but setting %s failed: %s",
                            key,
                            field_name,
                            exc,
                        )
                        report.failed.append(
                            (
                                test,
                                f"created {key} but setting {field_name} failed: {exc}",
                            )
                        )
                report.created.append((test, key))
        except Exception as exc:  # noqa: BLE001 — collect and continue
            report.failed.append((test, str(exc)))

    report.limit_applied = applied
    report.limit_eligible = eligible
    return report
