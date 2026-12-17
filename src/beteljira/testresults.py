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


def _stored_account_id(stored):
    """Extract the accountId from a stored ``assignee`` field value.

    Returns ``None`` when the stored value is missing or unparseable — the
    caller treats that as "different" and re-attributes (see ``--reattribute``).
    """
    if not isinstance(stored, dict):
        return None
    account_id = stored.get("accountId")
    if not isinstance(account_id, str):
        return None
    account_id = account_id.strip()
    return account_id or None


def _assignee_label(stored):
    """Human-readable label for a stored assignee (never raises)."""
    if stored is None:
        return "unassigned"
    if not isinstance(stored, dict):
        return "unparseable"
    name = stored.get("displayName") or stored.get("accountId")
    return str(name) if name else "unparseable"


def _reattribute_decision(subtask, resolution):
    """Compare stored vs resolved assignee for an existing result.

    Returns ``(action, old_label, new_label)`` where action is ``"set"``
    (stored missing/unparseable or different — caller should PUT the resolved
    assignee) or ``"unchanged"``. Never raises.
    """
    subtask_fields = (subtask or {}).get("fields", {}) or {}
    stored = subtask_fields.get("assignee")
    stored_id = _stored_account_id(stored)
    old_label = _assignee_label(stored)
    new_label = resolution.display_name or resolution.account_id or "?"
    if stored_id is None:
        # Missing/unparseable stored assignee is treated as "different":
        # re-attribution is allowed (logged at info level by the caller).
        return "set", old_label, new_label
    if stored_id == resolution.account_id:
        return "unchanged", old_label, new_label
    return "set", old_label, new_label


def find_existing_result(client, case_key, fields, requested_labels, profile):
    """Find an existing upsertable Test Result subtask on the parent case.

    Returns the fetched subtask issue dict (its ``key`` is the result key),
    or ``None`` when no existing result matches.
    """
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
            "assignee",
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
            return subtask
    return None


def upsert_results(
    client,
    items,
    profile,
    run,
    *,
    dry_run=True,
    assignee=None,
    limit=None,
    reattribute=False,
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
    result already exists) the assignee is left untouched unless
    ``reattribute`` is set.

    ``reattribute``: opt-in (``--reattribute`` / ``BETELJIRA_REATTRIBUTE``),
    update path only. If the resolved ``assignee`` differs from the assignee
    stored on the existing result, the update PUT carries the new assignee.
    The create path is unchanged. Default off: updates never touch assignee.
    A stored assignee that is missing or unparseable is treated as
    "different" and re-attributed (logged at info level). Resolution misses
    or ambiguity mean no re-attribution and are surfaced on the report as
    warnings — the run never fails because of this. Bot/shared/inactive
    accounts can never be re-attributed onto a result (resolution refuses
    them). Decisions are recorded on ``report.reattributed`` as
    ``(test, action, old, new)`` with action ``"would-set"`` (dry-run),
    ``"set"`` or ``"unchanged"``.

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
                    # Read-only: get_issue + search only, zero writes. One
                    # lookup feeds both the would-update accounting and the
                    # re-attribution check.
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
                        # find_existing_result returns the full issue dict.
                        existing_key = (
                            existing.get("key")
                            if isinstance(existing, dict)
                            else existing
                        )
                        report.updated.append((test, existing_key))
                        if (
                            reattribute
                            and assignee is not None
                            and assignee.resolved
                            and isinstance(existing, dict)
                        ):
                            action, old, new = _reattribute_decision(existing, assignee)
                            if action == "set" and (
                                _stored_account_id(
                                    (existing.get("fields") or {}).get("assignee")
                                )
                                is None
                            ):
                                logger.info(
                                    "existing %s has a missing/unparseable "
                                    "stored assignee; treating as different",
                                    existing_key,
                                )
                            report.reattributed.append(
                                (
                                    test,
                                    "would-set" if action == "set" else action,
                                    old,
                                    new,
                                )
                            )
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
                existing_key = existing.get("key")
                if reattribute and assignee is not None and assignee.resolved:
                    action, old, new = _reattribute_decision(existing, assignee)
                    if action == "set":
                        stored = (existing.get("fields") or {}).get("assignee")
                        if _stored_account_id(stored) is None:
                            logger.info(
                                "existing %s has a missing/unparseable "
                                "stored assignee; treating as different",
                                existing_key,
                            )
                        # Ride on the same update PUT — one write, atomic.
                        fields["assignee"] = {"accountId": assignee.account_id}
                        report.reattributed.append((test, "set", old, new))
                    else:
                        report.reattributed.append((test, "unchanged", old, new))
                # Unresolved assignee ⇒ no re-attribution; the CLI prints
                # a one-line warning. Never fails the run.
                client.update_issue(existing_key, fields)
                report.updated.append((test, existing_key))
                client.transition_issue(existing_key, transition)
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
                        # The compliance gateway can answer 5xx after the write
                        # was applied server-side; read the field back before
                        # reporting failure.
                        try:
                            stored = client.get_issue(key, fields=[field_name])
                            stored_value = (
                                (stored or {}).get("fields", {}).get(field_name)
                            )
                        except Exception:  # noqa: BLE001 — fall back to failure
                            stored_value = None
                        if stored_value == value:
                            logger.info(
                                "follow-up PUT for %s on %s failed (%s) but the write landed — treating as success",
                                field_name,
                                key,
                                exc,
                            )
                            continue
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
