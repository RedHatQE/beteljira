# SPDX-License-Identifier: GPL-3.0-or-later
"""Command-line interface for beteljira."""

import json
import os
import platform

import click

from beteljira import __version__
from beteljira.activate import (
    activate_drafts,
    load_issue_keys_file,
    parse_issue_keys,
)
from beteljira.buckets import (
    ScopedDiff,
    bucket_for,
    evaluate_update,
    render_scoped,
    warn_unknown_update_fields,
)
from beteljira.collector import collect_tests, flatten_tests
from beteljira.createdlog import created_log_skip, load_created_log
from beteljira.fields import docstring_context
from beteljira.junit import correlate, filter_tests_by_junit, parse_junit
from beteljira.profile import ProfileError, load_profile
from beteljira.report import (
    ReportFormatError,
    ReportHeader,
    ReportRow,
    leading_issue_key,
    report_format_for,
    utcnow_iso,
    write_report,
)
from beteljira.sourceurl import compute_source_url, detect_repo
from beteljira.testcases import (
    UpsertReport,
    build_case_payload,
    case_fetch_fields,
    refresh_automation_url,
    resolve_case_key,
    upsert_cases,
)
from beteljira.testresults import (
    ResultItem,
    RunContext,
    build_result_payload,
    upsert_results,
)
from beteljira.validate import (
    DEFAULT_REQUIRED_FIELDS,
    format_report_json,
    format_report_text,
)


def _resolve_fields_or_die(profile, client, update_fields=None, *, strict=True):
    """Resolve Jira field names → ids on the profile (name→id at run time).

    Only called when a client is configured; offline flows skip resolution
    silently. Also resolves an explicit ``--update-fields`` override list so
    names match the (resolved) payload keys. Returns the resolved
    ``update_fields`` list (or the input unchanged when there is no client).

    ``strict``: when the ``/field`` listing cannot be fetched, raise
    (``ClickException``) instead of returning the tokens unresolved. Callers
    pass ``strict=execute or resolve``: a run that will write (or do a live
    resolve) fails fast before doing any damage; a plain dry-run that only
    happens to have credentials configured warns and proceeds — it writes
    nothing, so an unreachable ``/field`` must not hold it hostage.
    """
    if client is None:
        return update_fields
    from beteljira import fieldmap

    resolver = fieldmap.FieldResolver(client)
    try:
        warnings = fieldmap.resolve_profile_fields(profile, client, resolver=resolver)
        if update_fields is not None:
            resolved, extra = fieldmap.resolve_tokens(update_fields, resolver)
            warnings += [w for w in extra if w not in warnings]
            update_fields = resolved
    except fieldmap.FieldResolutionError as exc:
        if strict:
            raise click.ClickException(
                f"{exc} (or pass --update-fields '' to perform no case updates)"
            ) from exc
        click.echo(
            f"  WARN could not resolve field names (GET /field failed) — "
            f"keeping them as-is: {exc}",
            err=True,
        )
        return update_fields
    for warning in warnings:
        click.echo(f"  WARN {warning}", err=True)
    return update_fields


def _load_profile_or_die(profile_source):
    try:
        return load_profile(profile_source)
    except ProfileError as exc:
        raise click.ClickException(str(exc)) from exc


def _client_or_die(jira_url=None):
    from beteljira.jiraclient import JiraConfigurationError, client_from_env

    env = dict(os.environ)
    if jira_url:
        env["BETELJIRA_JIRA_URL"] = jira_url
    try:
        return client_from_env(env)
    except JiraConfigurationError as exc:
        raise click.ClickException(str(exc)) from exc


def _project_or_die(profile, project_option):
    project = project_option or profile.project or os.environ.get("BETELJIRA_PROJECT")
    if not project:
        raise click.ClickException(
            "Jira project key required: pass --project, set BETELJIRA_PROJECT, or set project.key in the profile"
        )
    return project


def _collect(paths, ignore_paths):
    collected = {}
    for path in paths:
        collected.update(collect_tests(path, ignore_paths=ignore_paths or None))
    return flatten_tests(collected)


def _apply_junit_scope(tests, junit_scope, *, err=False):
    """Restrict the collected corpus to tests present in the jUnit file."""

    if not junit_scope:
        return tests
    kept, filtered_out = filter_tests_by_junit(tests, junit_scope)
    click.echo(
        f"junit filter {junit_scope}: kept {len(kept)} of {len(tests)} "
        f"collected tests ({len(filtered_out)} filtered out)",
        err=err,
    )
    return kept


def _try_client(jira_url):
    """Build a Jira client if credentials are configured, else None (no error)."""

    from beteljira.jiraclient import JiraConfigurationError, client_from_env

    env = dict(os.environ)
    if jira_url:
        env["BETELJIRA_JIRA_URL"] = jira_url
    try:
        return client_from_env(env)
    except JiraConfigurationError:
        return None


def _parse_update_fields(raw):
    """Parse --update-fields: comma-separated; '' → [] (no updates at all).

    None (flag absent) means: use the profile's [case] update_fields.
    """

    if raw is None:
        return None
    fields = [part.strip() for part in raw.split(",")]
    return [part for part in fields if part]


def _echo_limit_summary(report, limit, dry_run, err=False):
    """Echo the ``--limit`` outcome line.

    With ``--execute``: ``limited: applied N of M eligible`` (N = write
    attempts in collection order, M = eligible writes found, including the
    ones skipped because of the limit). In dry-run: a planned-limit note
    (the limit never applies to a dry-run). ``limit`` of 0/None is silent.
    """

    if not limit:
        return
    if dry_run:
        click.echo(f"limit: {limit} planned (dry-run — no writes performed)", err=err)
        return
    applied = getattr(report, "limit_applied", None) or 0
    eligible = getattr(report, "limit_eligible", None) or 0
    click.echo(f"limited: applied {applied} of {eligible} eligible", err=err)


def _report_format_or_die(report_path):
    """Validate the --report extension up front (usage error, before any work)."""

    if not report_path:
        return None
    try:
        report_format_for(report_path)
    except ReportFormatError as exc:
        raise click.ClickException(str(exc)) from exc
    return report_path


def _test_label(test):
    """Plain (http-less) fallback identifier: docstring :id:, else module::name."""

    try:
        context = docstring_context(test)
        lookup_id = context.get("id")
    except Exception:  # noqa: BLE001 — label is best-effort
        lookup_id = None
    if lookup_id:
        return str(lookup_id)
    return f"{test.module}::{test.name}"


def _report_rows(report, *, case_key_of=None, run=None, resolution=None):
    """Build ReportRows from an UpsertReport.

    ``case_key_of``: optional callable test -> resolved case key (test-run).
    For test-case (``case_key_of=None``) the created/updated key *is* the
    case, and skipped/failed rows take a leading issue key out of the
    reason text when one is embedded.
    """

    rows = []

    def emit(test, action, key, detail):
        case = case_key_of(test) if case_key_of else None
        if action in ("created", "updated"):
            result_key = key or ""
            if case_key_of is None:
                cell = key or _test_label(test)
            else:
                cell = case or _test_label(test)
        else:
            result_key = ""
            cell = case or leading_issue_key(detail) or _test_label(test)
        assignee = ""
        if (
            action == "created"
            and resolution is not None
            and getattr(resolution, "resolved", False)
        ):
            assignee = resolution.display_name or resolution.account_id or ""
        rows.append(
            ReportRow(
                item=cell,
                action=action,
                result=result_key,
                fix_version=run.effective_fix_version() if run else "",
                arch=run.architecture if run else "",
                assignee=assignee,
                compose=run.compose if run else "",
                detail=detail,
            )
        )

    for test, key in report.created:
        emit(test, "created", key, "")
    for test, key in report.updated:
        emit(test, "updated", key, "")
    for test, reason in report.skipped:
        reason = str(reason or "")
        # --limit eligibility overflow ("skipped (limit)") is its own action.
        action = "limited" if reason.startswith("skipped (limit)") else "skipped"
        emit(test, action, None, reason)
    for test, error in report.failed:
        emit(test, "failed", None, str(error or ""))
    return rows


def _write_report_or_warn(
    report_path,
    *,
    repo,
    project,
    execute,
    run,
    report,
    case_key_of=None,
    resolution=None,
):
    """Write the --report file, or warn on any failure (never fails the run)."""

    if not report_path:
        return
    header = ReportHeader(
        tool_version=__version__,
        project=project,
        mode="EXECUTE" if execute else "DRY-RUN",
        timestamp=utcnow_iso(),
        compose=run.compose if run else "",
        cycle=run.test_cycle if run else "",
        arch=run.architecture if run else "",
        git_ref=(repo.ref if repo else ""),
    )
    rows = _report_rows(report, case_key_of=case_key_of, run=run, resolution=resolution)
    try:
        write_report(report_path, header, rows)
    except Exception as exc:  # noqa: BLE001 — report failure must never fail the run
        click.echo(f"  WARN could not write report {report_path}: {exc}", err=True)
    else:
        click.echo(f"  REPORT {report_path}")


def _load_created_log_or_warn(created_log_path):
    """Load the --created-log file (never fails); echo any warnings."""

    if not created_log_path:
        return None
    log = load_created_log(created_log_path)
    for warning in log.warnings:
        click.echo(f"  WARN {warning}", err=True)
    return log


def _live_resolve_report(
    client,
    tests,
    profile,
    automation_script_format,
    repo,
    output_format,
    update_fields=None,
    show_all_diffs=False,
    created_log=None,
):
    """Read-only resolve+diff pass: per case create/update/skip/fail.

    Prints one line per case; for updates, the in-scope field-level diff is
    printed below it (``field: old → new``, truncated), followed by
    write-once suppressions and a one-line ``hidden diffs (out of scope)``
    summary. With ``show_all_diffs`` every bucket's diffs are printed, each
    tagged ``[A]``/``[B]``/``[C]`` with its disposition. Makes no writes.
    """

    report = UpsertReport(dry_run=True)
    effective_update_fields = (
        profile.case_update_fields if update_fields is None else update_fields
    )
    warn_unknown_update_fields(effective_update_fields, profile)
    matched = unmatched = 0
    for test in tests:
        label = f"{test.module}::{test.name}"
        if created_log_skip(report, test, created_log, profile):
            if output_format == "text":
                reason = report.skipped[-1][1]
                click.echo(f"  SKIP {label} — {reason}")
            continue
        try:
            fields = build_case_payload(
                test,
                profile,
                automation_script_format=automation_script_format,
                repo=repo,
            )
            key = resolve_case_key(client, test, profile)
        except Exception as exc:  # noqa: BLE001 — collect, continue per test
            report.failed.append((test, str(exc)))
            if output_format == "text":
                click.echo(f"  FAIL {label} — {exc}", err=True)
            continue
        if not key:
            unmatched += 1
            report.created.append((test, None))
            if output_format == "text":
                click.echo(f"  CREATE {label}")
            continue
        matched += 1
        stored = client.get_issue(key, fields=case_fetch_fields(profile)) or {}
        plan = evaluate_update(
            profile,
            fields,
            stored.get("fields") or {},
            effective_update_fields,
        )
        for field_name, reason in plan.kept:
            report.warnings.append((test, f"{key} {field_name}: {reason}"))
            if output_format == "text":
                click.echo(f"  WARN kept {field_name} on {key}: {reason}", err=True)
        if not plan.in_scope:
            if plan.had_changes:
                tail = (
                    f"no in-scope fields differ "
                    f"({plan.hidden_count} hidden diff(s) preserved)"
                )
            else:
                tail = "no fields differ"
            report.skipped.append((test, f"{key}: {tail}"))
            if output_format == "text":
                for scoped in plan.guarded:
                    click.echo(f"      {render_scoped(scoped)}")
                click.echo(f"  SKIP {key} ({label}) — {tail}")
            continue
        report.updated.append((test, key))
        if output_format == "text":
            click.echo(f"  UPDATE {key} ({label})")
            if show_all_diffs:
                scoped = [
                    ScopedDiff(change, bucket_for(change.field, profile), "in scope")
                    for change in plan.in_scope
                ]
                for item in [*scoped, *plan.preserved]:
                    click.echo(f"      {render_scoped(item)}")
            else:
                for change in plan.in_scope:
                    click.echo(f"      {change.render(limit=110)}")
                for scoped in plan.guarded:
                    click.echo(f"      {render_scoped(scoped)}")
                if plan.hidden_count:
                    click.echo(
                        f"      hidden diffs (out of scope): "
                        f"{plan.hidden_count} fields preserved"
                    )
    if output_format == "text":
        click.echo(f"matched={matched} unmatched={unmatched}")
    return report


def _detect_repo(paths):
    """Detect the upstream repo once (rooted at the first source path)."""
    if not paths:
        return None
    return detect_repo(paths[0])


def _print_report(report, dry_run, limit=None):
    if dry_run:
        click.echo("DRY-RUN: no changes made to Jira")
        for test, _ in report.created:
            click.echo(f"  WOULD CREATE {test.module}::{test.name}")
        for test, key in report.updated:
            key = key.get("key") if isinstance(key, dict) else key
            click.echo(f"  WOULD UPDATE {key} ({test.module}::{test.name})")
    else:
        for test, key in report.created:
            click.echo(f"  CREATED {key} ({test.module}::{test.name})")
        for test, key in report.updated:
            key = key.get("key") if isinstance(key, dict) else key
            click.echo(f"  UPDATED {key} ({test.module}::{test.name})")
    for test, reason in report.skipped:
        click.echo(f"  SKIP {test.module}::{test.name} — {reason}")
    for test, action, old, new in getattr(report, "reattributed", []):
        name = f"{test.module}::{test.name}"
        if action == "would-set":
            click.echo(f"  ASSIGNEE-reattribute would set {name} from {old} to {new}")
        elif action == "set":
            click.echo(f"  ASSIGNEE-reattribute set {name} from {old} to {new}")
        elif action == "unchanged":
            click.echo(f"  ASSIGNEE-reattribute skips: unchanged ({name})")
    for test, message in report.warnings:
        click.echo(f"  WARN {test.module}::{test.name} — {message}", err=True)
    for test, error in report.failed:
        click.echo(f"  FAIL {test.module}::{test.name} — {error}", err=True)
    click.echo(
        f"{len(report.created)} to create, {len(report.updated)} to update, "
        f"{len(report.skipped)} skipped, {len(report.failed)} failed"
    )
    _echo_limit_summary(report, limit, dry_run)


def _print_activate_report(report, dry_run):
    if dry_run:
        click.echo("DRY-RUN: no changes made to Jira")
    for key in report.activated:
        click.echo(f"  ACTIVATE {key} (Draft -> Active)")
    for key, reason in report.skipped:
        click.echo(f"  SKIP {key} — {reason}")
    for key, message in report.warnings:
        click.echo(f"  WARN {key} — {message}", err=True)
    for key, error in report.failed:
        click.echo(f"  FAIL {key} — {error}", err=True)
    if dry_run:
        click.echo(
            f"{len(report.activated)} to activate, {len(report.skipped)} skipped, "
            f"{len(report.failed)} failed"
        )
    else:
        click.echo(
            f"{len(report.activated)} activated, {len(report.skipped)} skipped, "
            f"{len(report.failed)} failed"
        )


@click.group()
@click.version_option(version=__version__, prog_name="beteljira")
def main() -> None:
    """Record pytest test cases and results in Jira.

    Beteljira reads Betelgeuse-style docstrings in your pytest suite and
    creates/updates test issues in Jira. Profiles (TOML files) define how
    docstring fields map to Jira issues. See `beteljira <command> --help`.
    """


@main.command(name="validate")
@click.argument(
    "source_path", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=True)
)
@click.option(
    "--require",
    "requirements",
    multiple=True,
    help="Required docstring field (repeatable). Defaults: "
    + ", ".join(DEFAULT_REQUIRED_FIELDS),
)
@click.option(
    "--strict",
    is_flag=True,
    default=False,
    help="Treat unknown docstring fields as errors.",
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"], case_sensitive=False),
    default="text",
)
@click.option("--ignore-path", "ignore_paths", multiple=True)
def validate(source_path, requirements, strict, output_format, ignore_paths):
    """Validate docstrings in a pytest suite (no Jira access needed)."""
    from beteljira.validate import validate_source as _validate

    if requirements:
        required = tuple(
            field.strip()
            for req in requirements
            for field in req.split(",")
            if field.strip()
        )
    else:
        required = DEFAULT_REQUIRED_FIELDS
    violations = []
    for path in source_path:
        report = _validate(
            path,
            required_fields=required,
            strict=strict,
            ignore_paths=ignore_paths or None,
        )
        violations.extend(report.violations)

    class _Report:
        pass

    report = _Report()
    report.violations = violations
    if output_format == "json":
        click.echo(format_report_json(report))
    else:
        rendered = format_report_text(report)
        if rendered:
            click.echo(rendered)
    if report.violations:
        raise SystemExit(1)


@main.command(name="test-case")
@click.argument(
    "source_path", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=True)
)
@click.option(
    "--profile",
    "profile_source",
    default="basic",
    help="Built-in profile name or path to a TOML profile (default: basic).",
)
@click.option(
    "--project",
    "project_option",
    default=None,
    help="Jira project key (overrides profile and BETELJIRA_PROJECT).",
)
@click.option(
    "--jira-url",
    "jira_url",
    default=None,
    help="Jira base URL (overrides BETELJIRA_JIRA_URL).",
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"], case_sensitive=False),
    default="text",
)
@click.option(
    "--automation-script-format",
    "automation_script_format",
    default=None,
    help="URL template for the automation script field. Default: auto-detect a "
    "blob+line link from the tests' git remote (commit SHA ref). Placeholders: "
    "{remote}, {ref}, {branch}, {path}, {lineno}, {id}.",
)
@click.option(
    "--junit",
    "junit_scope",
    default=None,
    envvar="BETELJIRA_JUNIT",
    type=click.Path(exists=True, dir_okay=False),
    help="Restrict the collected corpus to tests whose (module, function) appear "
    "in this jUnit XML — e.g. the file produced by the run you want to mirror, "
    "so only the tests that would be selected for a run are uploaded. Matching "
    "is by base_id exactly as jUnit↔source correlation works (classname.name "
    "with the [parametrize-id] suffix stripped); the jUnit must come from the "
    "same relative invocation path as SOURCE_PATH. Env: BETELJIRA_JUNIT.",
)
@click.option(
    "--resolve",
    "resolve",
    is_flag=True,
    default=False,
    help="Resolve Test Case keys and print the field-level diff that WOULD be "
    "written (read-only; Jira credentials required). Zero writes are made.",
)
@click.option(
    "--update-fields",
    "update_fields",
    default=None,
    metavar="FIELDS",
    help="Comma-separated list of case fields allowed to be written on update "
    "(overrides the profile's [case] update_fields). Pass an empty string "
    "(--update-fields '') to perform no case updates at all. Default: the "
    "profile's [case] update_fields (rheltest: customfield_10933 only). "
    "Labels are always union-merged with the stored set and the "
    "external/reference URL field is write-once on update, regardless of "
    "this list.",
)
@click.option(
    "--show-all-diffs",
    "show_all_diffs",
    is_flag=True,
    default=False,
    help="Print every would-be field diff, tagged by bucket ([A] = "
    "beteljira-owned, [B] = preserved lineage, [C] = content mirror) with "
    "its disposition (in scope / preserved), instead of only the in-scope "
    "diffs plus a one-line 'hidden diffs (out of scope)' summary.",
)
@click.option(
    "--activate",
    "activate",
    is_flag=True,
    default=False,
    envvar="BETELJIRA_ACTIVATE",
    help="Transition NEWLY CREATED Test Cases to Active via the workflow "
    "(opt-in; env BETELJIRA_ACTIVATE). Default off: created cases stay in "
    "their initial status (e.g. Draft). Applies to the create path only — "
    "existing cases are never transitioned. If the workflow exposes no "
    "unambiguous transition to Active, the case is kept in its current "
    "status and a WARN is printed; this never fails the command.",
)
@click.option(
    "--report",
    "report_path",
    default=None,
    metavar="PATH",
    help="Write a self-contained run report to PATH at the end of the run. "
    "Format is inferred from the extension: .html = styled single-file table "
    "(inline CSS, no external assets); .md = Markdown pipe table. Written "
    "atomically (temporary file + rename in the same directory). Failure to "
    "write warns and never fails the command or alters its exit code. "
    "Informational only.",
)
@click.option(
    "--created-log",
    "created_log_path",
    default=None,
    envvar="BETELJIRA_CREATED_LOG",
    metavar="PATH",
    type=click.Path(dir_okay=False),
    help="Belt-and-braces dedup for repeated identical batch applies on one "
    "host. When set, every created Test Case appends a '<unixtime><TAB>"
    "<issue_key><TAB><docstring-id>' line to PATH, and on later runs any "
    ":id: already present is reported as skipped 'created-log' (never "
    "failed) BEFORE the cf[10591] lookup — no Jira call is made for it. "
    "Default off: zero behavior change. NOTE: cf[10591] remains the "
    "PRIMARY dedup; this log goes stale across machines, branches, and "
    "out-of-band Jira edits — rotate or delete it freely. Malformed lines "
    "are warned about and ignored; a log >100 MiB is refused with a "
    "warning. Env: BETELJIRA_CREATED_LOG.",
)
@click.option(
    "--execute",
    "execute",
    is_flag=True,
    default=False,
    help="Write to Jira. Without this flag, only a dry-run is performed.",
)
@click.option(
    "--limit",
    "limit",
    default=None,
    envvar="BETELJIRA_LIMIT",
    type=click.IntRange(min=0),
    help="Apply at most N writes (creates and updates both count) with "
    "--execute. Resolve/diff still covers every test; eligible writes beyond "
    "the limit are reported as 'skipped (limit)' and a final "
    "'limited: applied N of M eligible' line is printed. Writes are applied "
    "in collection order (sorted file path, then docstring order); a failing "
    "write still consumes a slot. 0 disables the limit (default: unset); "
    "negative values are rejected. No effect in dry-run. "
    "Env: BETELJIRA_LIMIT.",
)
def test_case(
    source_path,
    profile_source,
    project_option,
    jira_url,
    output_format,
    automation_script_format,
    junit_scope,
    resolve,
    update_fields,
    show_all_diffs,
    activate,
    report_path,
    created_log_path,
    execute,
    limit,
):
    """Create or update Test Cases from docstrings (upsert; idempotent).

    Dry-run (default): when Jira credentials are configured, each collected
    test is resolved against Jira and the field-level diff that would be
    written is printed (read-only). Without credentials, an offline estimate
    is printed instead (every collected test counts as "to create") and is
    clearly labelled as such. With --execute, only the fields that differ
    and are in scope are pushed per case (never a blanket full-payload
    PUT).

    Update scoping (buckets, see docs/upsert-semantics.md): the profile's
    [case] update_fields lists the fields allowed to be written on update
    (rheltest: customfield_10933 only); --update-fields overrides it
    (empty string disables case updates). Labels are union-merged with the
    stored set; the external/reference URL field is write-once on update.

    --activate (env BETELJIRA_ACTIVATE): on the create path only, transition
    each newly created case to Active via its workflow. Default off —
    created cases stay in their initial status (e.g. Draft). Failure never
    fails the command; the case is kept in its current status with a WARN.

    --limit N caps the number of writes applied with --execute (creates and
    updates both count, in collection order) — the first N eligible writes
    are applied, the rest are reported as skipped (limit). Resolve/diff
    still covers everything; ignored in dry-run.

    --report PATH: write a self-contained run report at the end (.html =
    styled single-file table; .md = Markdown pipe table; format inferred
    from the extension). Written atomically; failure to write warns and
    never fails the command. Informational only.

    --created-log PATH (env BETELJIRA_CREATED_LOG), default DISABLED:
    append one '<unixtime><TAB><key><TAB><docstring-id>' line per created
    Test Case; on later runs any :id: already present is skipped as
    'created-log' (never failed) before the cf[10591] lookup. cf[10591]
    remains the PRIMARY dedup — the log goes stale across machines and
    branches. See docs/upsert-semantics.md.
    """
    profile = _load_profile_or_die(profile_source)
    project = _project_or_die(profile, project_option)
    report_path = _report_format_or_die(report_path)
    created_log = _load_created_log_or_warn(created_log_path)
    profile.project = project
    parsed_update_fields = _parse_update_fields(update_fields)
    raw_update_fields = (
        profile.case_update_fields
        if parsed_update_fields is None
        else parsed_update_fields
    )
    tests = _collect(source_path, ())
    tests = _apply_junit_scope(tests, junit_scope, err=(output_format == "json"))
    repo = _detect_repo(source_path)

    client = _client_or_die(jira_url) if execute or resolve else _try_client(jira_url)
    effective_update_fields = _resolve_fields_or_die(
        profile, client, raw_update_fields, strict=execute or resolve
    )
    live_resolve = client is not None and not execute
    unknown = warn_unknown_update_fields(effective_update_fields, profile)
    if unknown:
        click.echo(
            f"  WARN update_fields lists unknown field name(s): {', '.join(unknown)} "
            "(never written; check [case] update_fields)",
            err=True,
        )

    if execute:
        try:
            report = upsert_cases(
                client,
                tests,
                profile,
                dry_run=False,
                automation_script_format=automation_script_format,
                repo=repo,
                update_fields=effective_update_fields,
                activate=activate,
                limit=limit,
                created_log=created_log,
            )
        finally:
            client.close()
    elif client is not None:
        # Live, read-only resolve+diff (the default dry-run when Jira
        # credentials are configured, and always with --resolve).
        try:
            if output_format == "text":
                click.echo("DRY-RUN (live, read-only): no changes made to Jira")
            report = _live_resolve_report(
                client,
                tests,
                profile,
                automation_script_format,
                repo,
                output_format,
                update_fields=effective_update_fields,
                show_all_diffs=show_all_diffs,
                created_log=created_log,
            )
        finally:
            client.close()
    else:
        if resolve:
            raise click.ClickException(
                "--resolve requires Jira credentials (BETELJIRA_JIRA_URL and an "
                "auth mode; see docs/authentication.md)"
            )
        banner = (
            "OFFLINE ESTIMATE (no Jira credentials configured): counts are NOT "
            "lookups — nothing was checked against Jira; every collected test is "
            "counted as to-create. Set BETELJIRA_* (or pass --resolve) for a "
            "live, read-only resolve+diff."
        )
        click.echo(banner, err=(output_format == "json"))
        report = UpsertReport(dry_run=True)
        for test in tests:
            if created_log_skip(report, test, created_log, profile):
                continue
            report.created.append((test, None))

    _write_report_or_warn(
        report_path,
        repo=repo,
        project=project,
        execute=execute,
        run=None,
        report=report,
    )

    if output_format == "json":
        payloads = [
            build_case_payload(
                t,
                profile,
                automation_script_format=automation_script_format,
                repo=repo,
            )
            for t in tests
        ]
        _echo_limit_summary(report, limit, dry_run=not execute, err=True)
        click.echo(json.dumps(payloads, indent=2))
        if not report.ok:
            raise SystemExit(1)
        return

    if not execute and live_resolve:
        # Live resolve path already printed per-case lines and warnings;
        # only the summary line remains.
        click.echo(
            f"{len(report.created)} to create, {len(report.updated)} to update, "
            f"{len(report.skipped)} skipped, {len(report.failed)} failed"
        )
        _echo_limit_summary(report, limit, dry_run=True)
    else:
        _print_report(report, dry_run=not execute, limit=limit)
    if not report.ok:
        raise SystemExit(1)


@main.command(name="test-run")
@click.argument("junit_path", type=click.Path(exists=True, dir_okay=False))
@click.argument(
    "source_path", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=True)
)
@click.option(
    "--profile",
    "profile_source",
    default="basic",
    help="Built-in profile name or path to a TOML profile (default: basic).",
)
@click.option(
    "--project",
    "project_option",
    default=None,
    help="Jira project key (overrides profile and BETELJIRA_PROJECT).",
)
@click.option(
    "--jira-url",
    "jira_url",
    default=None,
    help="Jira base URL (overrides BETELJIRA_JIRA_URL).",
)
@click.option(
    "--compose",
    default="",
    help="Compose/build under test (e.g. RHEL-10.4-20261125.1).",
)
@click.option(
    "--fix-version",
    default="",
    help="Jira version name to record (e.g. rhel-10.4). Derived from --compose if unset.",
)
@click.option(
    "--arch",
    "architecture",
    default="",
    help="Architecture (default: host architecture).",
)
@click.option(
    "--component-version",
    "component_versions",
    multiple=True,
    help="NVR of the component under test (repeatable).",
)
@click.option("--test-cycle", default="", help="Test cycle label (e.g. CTC1).")
@click.option("--fips / --no-fips", "fips", default=None, help="FIPS mode.")
@click.option("--image-mode", "image_mode", default="", help="Image mode.")
@click.option("--package-mode", "package_mode", default="", help="Package mode.")
@click.option("--selinux-mode", "selinux_mode", default="", help="SELinux mode.")
@click.option("--cdn", default="", help="CDN endpoint.")
@click.option(
    "--entitlement-server",
    "entitlement_server",
    default="",
    help="Entitlement server URL/hostname.",
)
@click.option(
    "--build-url", default="", help="CI build URL to include in the result description."
)
@click.option(
    "--report-url",
    default="",
    help="Test report URL to include in the result description.",
)
@click.option(
    "--assignee",
    "assignee",
    default=None,
    envvar="BETELJIRA_ASSIGNEE",
    help="Assignee for CREATED Test Results (e.g. the Jenkins BUILD_USER_ID on "
    "manually triggered runs). Accepts an SSO login id (resolved via "
    "<id>@redhat.com exact-email match), an emailAddress, or an Atlassian "
    "accountId. If resolution fails or is ambiguous, results are created "
    "unassigned (this never fails the upload). Precedence: --assignee > "
    "BETELJIRA_ASSIGNEE. Test Cases are never assigned; existing Test Results "
    "keep their assignee on update unless --reattribute is given.",
)
@click.option(
    "--reattribute",
    "reattribute",
    is_flag=True,
    default=False,
    envvar="BETELJIRA_REATTRIBUTE",
    help="Opt-in, update path only: when the result already exists, PUT the "
    "resolved --assignee onto it if it differs from the stored assignee "
    "(default: updates never touch the assignee). The create path is "
    "unchanged. Requires --assignee; an unresolvable assignee means no "
    "re-attribution (one-line warning, never fails the run). A missing or "
    "unparseable stored assignee is treated as different and re-attributed. "
    "Bot/shared/inactive accounts are never assigned. Dry-run prints "
    "'ASSIGNEE-reattribute would set ...' / 'ASSIGNEE-reattribute skips: "
    "unchanged' and writes nothing (needs --resolve to read the stored "
    "assignee). Env: BETELJIRA_REATTRIBUTE.",
)
@click.option(
    "--junit",
    "junit_scope",
    default=None,
    envvar="BETELJIRA_JUNIT",
    type=click.Path(exists=True, dir_okay=False),
    help="Restrict the collected source corpus to tests whose (module, function) "
    "appear in this jUnit XML — so only the tests that would be selected for "
    "a run are processed (typically the same file passed as JUNIT_PATH). "
    "Matching is by base_id exactly as jUnit↔source correlation works "
    "(classname.name with the [parametrize-id] suffix stripped); the jUnit "
    "must come from the same relative invocation path as SOURCE_PATH. "
    "Env: BETELJIRA_JUNIT.",
)
@click.option(
    "--label", "labels", multiple=True, help="Extra label(s) for results (repeatable)."
)
@click.option(
    "--extra-property",
    "extra_properties",
    multiple=True,
    help="Extra 'Key=Value' row for the result description table (repeatable).",
)
@click.option(
    "--automation-script-format",
    "automation_script_format",
    default=None,
    help="URL template for the case's automation script field (refreshed on the "
    "Test Case at upload time). Default: auto-detect a blob+line link from the "
    "tests' git remote (commit SHA ref). Placeholders: {remote}, {ref}, {branch}, "
    "{path}, {lineno}, {id}.",
)
@click.option(
    "--resolve",
    "resolve",
    is_flag=True,
    default=False,
    help="Resolve Test Case keys (read-only) even in dry-run mode.",
)
@click.option(
    "--report",
    "report_path",
    default=None,
    metavar="PATH",
    help="Write a self-contained run report to PATH at the end of the run. "
    "Format is inferred from the extension: .html = styled single-file table "
    "(inline CSS, no external assets); .md = Markdown pipe table. Written "
    "atomically (temporary file + rename in the same directory). Failure to "
    "write warns and never fails the command or alters its exit code. "
    "Informational only.",
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"], case_sensitive=False),
    default="text",
)
@click.option(
    "--execute",
    "execute",
    is_flag=True,
    default=False,
    help="Write to Jira. Without this flag, only a dry-run is performed.",
)
@click.option(
    "--limit",
    "limit",
    default=None,
    envvar="BETELJIRA_LIMIT",
    type=click.IntRange(min=0),
    help="Apply at most N writes (creates and updates both count) with "
    "--execute. Resolve still covers every matched outcome; eligible writes "
    "beyond the limit are reported as 'skipped (limit)' and a final "
    "'limited: applied N of M eligible' line is printed. Writes are applied "
    "in collection order (sorted file path, then docstring order); a failing "
    "write still consumes a slot. Outcomes that produce no write are not "
    "eligible. 0 disables the limit (default: unset); negative values are "
    "rejected. No effect in dry-run. Env: BETELJIRA_LIMIT.",
)
def test_run(
    junit_path,
    source_path,
    profile_source,
    project_option,
    jira_url,
    compose,
    fix_version,
    architecture,
    component_versions,
    test_cycle,
    fips,
    image_mode,
    package_mode,
    selinux_mode,
    cdn,
    entitlement_server,
    build_url,
    report_url,
    assignee,
    reattribute,
    labels,
    extra_properties,
    resolve,
    automation_script_format,
    output_format,
    execute,
    junit_scope,
    limit,
    report_path,
):
    """Record jUnit results as Jira Test Results (upsert; idempotent).

    --limit N caps the number of writes applied with --execute (creates and
    updates both count, in collection order) — the first N eligible writes
    are applied, the rest are reported as skipped (limit). Outcomes that
    produce no write (skipped tests, no matching Test Case) are not
    eligible. Ignored in dry-run.

    --report PATH: write a self-contained run report at the end (.html =
    styled single-file table; .md = Markdown pipe table; format inferred
    from the extension). Written atomically; failure to write warns and
    never fails the command. Informational only.

    --reattribute (env BETELJIRA_REATTRIBUTE): opt-in, update path only.
    Re-assign an existing Test Result to the resolved --assignee when it
    differs from the stored assignee (default: updates never touch the
    assignee). Unresolvable assignee means no re-attribution (one-line
    warning, never fails the run). Dry-run prints what would change and
    writes nothing.
    """
    profile = _load_profile_or_die(profile_source)
    project = _project_or_die(profile, project_option)
    report_path = _report_format_or_die(report_path)
    profile.project = project

    run = RunContext(
        compose=compose,
        fix_version=fix_version,
        architecture=architecture or platform.machine(),
        fips_mode="" if fips is None else str(bool(fips)).lower(),
        image_mode=image_mode,
        package_mode=package_mode,
        selinux_mode=selinux_mode,
        cdn=cdn,
        entitlement_server=entitlement_server,
        test_cycle=test_cycle,
        build_url=build_url,
        report_url=report_url,
        labels=list(labels),
        component_versions=list(component_versions),
        extra_properties=dict(
            item.split("=", 1) for item in extra_properties if "=" in item
        ),
    )

    tests = _collect(source_path, ())
    tests = _apply_junit_scope(tests, junit_scope, err=(output_format == "json"))
    repo = _detect_repo(source_path)
    outcomes = parse_junit(junit_path)
    matched, unmatched = correlate(outcomes, tests)
    if unmatched:
        for outcome in unmatched:
            click.echo(
                f"  WARN {outcome.base_id}: present in jUnit but not collected from source — skipped",
                err=True,
            )
    if not matched and unmatched and tests:
        click.echo(
            "  HINT: matched 0 tests. The jUnit classnames look like "
            f"{unmatched[0].base_id!r} but collected ids look like "
            f"{tests[0].junit_id!r} — pass the same relative source_path as used to run pytest",
            err=True,
        )

    client = None
    if execute or resolve:
        client = _client_or_die(jira_url)
    else:
        # Plain dry-run: never touch Jira. Say so up front — every
        # non-skipped outcome counts as would-create without any lookup,
        # mirroring test-case's OFFLINE ESTIMATE banner.
        click.echo(
            "OFFLINE ESTIMATE (no Jira contact): counts are NOT lookups — "
            "nothing was checked against Jira; every non-skipped outcome is "
            "counted as would-create. Pass --resolve for a live, read-only "
            "accounting.",
            err=(output_format == "json"),
        )
    _resolve_fields_or_die(profile, client, strict=execute or resolve)

    # Assignee resolution (read-only). Only possible when we may talk to
    # Jira (--execute, or dry-run with --resolve). Never fails the run.
    assignee_value = (assignee or "").strip() or None
    resolution = None
    if assignee_value:
        if client is not None:
            from beteljira.assignee import resolve_assignee

            resolution = resolve_assignee(client, assignee_value)
            if resolution.resolved:
                who = f"{resolution.display_name or '?'} ({resolution.account_id})"
            else:
                who = None
            for _outcome, test in matched:
                if who:
                    click.echo(f"  ASSIGNEE {test.module}::{test.name} -> {who}")
                else:
                    click.echo(
                        f"  ASSIGNEE {test.module}::{test.name} -> "
                        f"unassigned ({resolution.reason})"
                    )
            if not resolution.resolved:
                click.echo(
                    f"  WARN --assignee not applied: {resolution.reason}", err=True
                )
        else:
            click.echo(
                "  NOTE --assignee is set but dry-run does not contact Jira "
                "without --resolve; assignee not resolved or applied",
                err=True,
            )

    items = []
    try:
        for outcome, test in matched:
            item = ResultItem(test=test, outcome=outcome)
            if client is not None:
                item.case_key = resolve_case_key(client, test, profile)
            items.append(item)

        seen_notes = set()
        if execute:
            # Best-attempt refresh of the Test Case source URL field
            # (cf[10933]-style): PUT only when the stored value differs.
            for item in items:
                if not item.case_key:
                    continue
                status, url, note = refresh_automation_url(
                    client,
                    item.case_key,
                    item.test,
                    profile,
                    automation_script_format=automation_script_format,
                    repo=repo,
                )
                if note and note not in seen_notes:
                    seen_notes.add(note)
                    click.echo(f"  NOTE {note}", err=True)
                if status == "updated":
                    click.echo(
                        f"  URL REFRESHED {item.case_key} "
                        f"({item.test.module}::{item.test.name}) -> {url}"
                    )
                elif status == "unavailable":
                    click.echo(
                        f"  WARN could not compute source URL for "
                        f"{item.test.module}::{item.test.name}; case URL field left unchanged",
                        err=True,
                    )
        elif output_format == "text":
            # Dry-run: never touch Jira, but show the computed link per
            # matched case to aid review.
            for item in items:
                url, note = compute_source_url(
                    item.test,
                    profile,
                    automation_script_format=automation_script_format,
                    repo=repo,
                )
                click.echo(
                    f"  URL {item.test.module}::{item.test.name} -> {url or '<unavailable>'}"
                )
                if note and note not in seen_notes:
                    seen_notes.add(note)
                    click.echo(f"  NOTE {note}", err=True)

        if execute:
            report = upsert_results(
                client,
                items,
                profile,
                run,
                dry_run=False,
                assignee=resolution,
                limit=limit,
                reattribute=reattribute,
            )
        else:
            report = upsert_results(
                client,
                items,
                profile,
                run,
                dry_run=True,
                assignee=resolution,
                limit=limit,
                reattribute=reattribute,
            )
    finally:
        if client is not None:
            client.close()

    if reattribute:
        if not assignee_value:
            click.echo(
                "  WARN --reattribute has no effect without --assignee", err=True
            )
        elif resolution is None:
            click.echo(
                "  NOTE --reattribute is set but dry-run does not contact Jira "
                "without --resolve; stored assignee not checked",
                err=True,
            )
        elif not resolution.resolved:
            click.echo(
                f"  WARN --reattribute not applied: {resolution.reason}", err=True
            )
    elif resolution is not None and resolution.resolved and report.updated:
        click.echo(
            "  NOTE assignee applies to newly created Test Results only; "
            f"{len(report.updated)} existing result(s) kept their current assignee",
            err=True,
        )

    case_key_by_test = {id(item.test): item.case_key for item in items}
    _write_report_or_warn(
        report_path,
        repo=repo,
        project=project,
        execute=execute,
        run=run,
        report=report,
        case_key_of=lambda test: case_key_by_test.get(id(test)),
        resolution=resolution,
    )

    if output_format == "json":
        payloads = [
            build_result_payload(item, profile, run)
            for item in items
            if item.outcome.status != "skipped"
        ]
        assignee_json = None
        if assignee_value:
            if resolution is not None and resolution.resolved:
                assignee_json = {
                    "accountId": resolution.account_id,
                    "displayName": resolution.display_name,
                }
            elif resolution is not None:
                assignee_json = {"accountId": None, "reason": resolution.reason}
            else:
                assignee_json = {
                    "accountId": None,
                    "reason": "not resolved (dry-run without --resolve)",
                }
        _echo_limit_summary(report, limit, dry_run=not execute, err=True)
        click.echo(
            json.dumps(
                {
                    "execute": execute,
                    "ok": report.ok,
                    "assignee": assignee_json,
                    "counts": {
                        # created/updated are would-counts in dry-run
                        "created": len(report.created),
                        "updated": len(report.updated),
                        "skipped": len(report.skipped),
                        "failed": len(report.failed),
                    },
                    "payloads": payloads,
                },
                indent=2,
            )
        )
        if not report.ok:
            raise SystemExit(1)
        return

    _print_report(report, dry_run=not execute, limit=limit)
    if output_format == "text":
        matched_summary = f"matched={len(matched)} unmatched={len(unmatched)}"
        if execute:
            matched_summary += f" created={len(report.created)}"
        else:
            matched_summary += f" would-create={len(report.created)}"
            if report.updated:
                matched_summary += f" would-update={len(report.updated)}"
        click.echo(matched_summary)
    if not report.ok:
        raise SystemExit(1)


@main.command(name="test-case-activate")
@click.option(
    "--issue",
    "issue_opts",
    multiple=True,
    metavar="KEY",
    help="Issue key to activate (repeatable; comma-separated values are "
    "accepted, e.g. --issue RHELTEST-1,RHELTEST-2). Explicit selection is "
    "required — there is no 'activate every Draft' mode. Keys are deduplicated.",
)
@click.option(
    "--from-file",
    "from_file",
    default=None,
    metavar="PATH",
    type=click.Path(exists=True, dir_okay=False),
    help="Read issue keys from PATH, one key per line. Blank lines and lines "
    "starting with '#' are ignored; commas per line are tolerated.",
)
@click.option(
    "--jira-url",
    "jira_url",
    default=None,
    help="Jira base URL (overrides BETELJIRA_JIRA_URL).",
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"], case_sensitive=False),
    default="text",
)
@click.option(
    "--verify/--no-verify",
    "verify",
    default=True,
    help="After each executed transition, re-fetch the issue and confirm its "
    "status reads Active; a mismatch is reported as FAIL (default: on). "
    "Ignored in dry-run. If a transition errors but the issue reads Active "
    "on re-check, it is treated as activated with a WARN.",
)
@click.option(
    "--execute",
    "execute",
    is_flag=True,
    default=False,
    help="Transition the selected Draft issues to Active. Without this flag, "
    "only a dry-run plan is printed (read-only status checks; nothing is "
    "written).",
)
def test_case_activate(
    issue_opts,
    from_file,
    jira_url,
    output_format,
    verify,
    execute,
):
    """Transition existing Draft Test Cases to Active.

    Explicit selection only: pass --issue KEY (repeatable, comma-separated
    allowed) and/or --from-file PATH (one key per line). Refuses to run
    without a selector — beteljira never scans Jira for Draft issues on its
    own.

    Per key: the issue is fetched; a missing issue is FAIL, an issue whose
    status is not Draft is SKIP (the actual status is reported), and a
    Draft issue is transitioned to Active via its own workflow transitions
    (the transition whose target status is Active is picked; no transition
    id is hardcoded; ambiguous or missing Active transitions keep the issue
    in Draft and are reported as FAIL). Re-running after activation is a
    no-op: everything reports SKIP and the exit code is 0.

    Dry-run (default) prints the plan and writes nothing. With --execute
    each transition is applied and (unless --no-verify) the issue is
    re-fetched to confirm status Active; mismatches are reported as FAIL.
    Exit code is 1 if any key failed, else 0.
    """

    keys = parse_issue_keys(issue_opts)
    if from_file:
        try:
            file_keys = load_issue_keys_file(from_file)
        except OSError as exc:
            raise click.ClickException(
                f"could not read --from-file {from_file}: {exc}"
            ) from exc
        seen = set(keys)
        keys.extend(key for key in file_keys if key not in seen)
    if not keys:
        raise click.ClickException(
            "explicit selection required: pass --issue KEY (repeatable, "
            "comma-separated allowed) and/or --from-file PATH (one key per "
            "line). beteljira never activates Draft issues without a selector."
        )
    # Credentials are required even for the dry-run plan: the whole point is
    # to check each issue's status and skip what is not Draft.
    client = _client_or_die(jira_url)
    try:
        report = activate_drafts(client, keys, dry_run=not execute, verify=verify)
    finally:
        client.close()

    if output_format == "json":
        click.echo(
            json.dumps(
                {
                    "execute": execute,
                    "ok": report.ok,
                    "counts": {
                        "activated": len(report.activated),
                        "skipped": len(report.skipped),
                        "failed": len(report.failed),
                    },
                    "activated": list(report.activated),
                    "skipped": [
                        {"key": key, "reason": reason} for key, reason in report.skipped
                    ],
                    "failed": [
                        {"key": key, "error": error} for key, error in report.failed
                    ],
                    "warnings": [
                        {"key": key, "message": message}
                        for key, message in report.warnings
                    ],
                },
                indent=2,
            )
        )
        if not report.ok:
            raise SystemExit(1)
        return

    _print_activate_report(report, dry_run=not execute)
    if not report.ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
