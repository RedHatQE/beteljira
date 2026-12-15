# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-contained run reports (HTML or Markdown) for upsert commands.

``beteljira test-run --report PATH`` / ``beteljira test-case --report PATH``
write a single-file report at the end of the run. The format is inferred
from the file extension:

* ``.html`` — a styled, single-file HTML report (inline CSS, no external
  assets): header block (tool version, project, compose, test cycle,
  architecture, DRY-RUN/EXECUTE banner, UTC timestamp, git ref of the
  tests checkout if known), one table row per item, and a summary footer
  (totals by action and by fixVersion).
* ``.md`` — a Markdown pipe table with headings and the same content.

The report is **informational only** — it is not a record of truth and is
never consulted by beteljira itself. ``displayName``/``accountId`` are the
only identity data interpolated; no other PII is included.

Atomic write: the report is rendered in memory, written to a temporary
file in the same directory as PATH, fsynced, and ``os.replace``-renamed
over PATH. A failure to write (missing directory, permission denied,
disk full, …) raises an exception from :func:`write_report`; callers are
expected to catch it, print a WARN, and carry on — a report failure must
never fail the command or alter its exit code.

All interpolated values are escaped for the target format. A missing or
unsupported extension raises :class:`ReportFormatError`, which callers
turn into a usage error *before* doing any Jira work.
"""

import contextlib
import html
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone

REPORT_ACTIONS = ("created", "updated", "skipped", "failed", "limited")

_JIRA_KEY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]+-\d+)")


class ReportFormatError(ValueError):
    """Raised when the --report path has no (or an unsupported) extension."""


@dataclass
class ReportRow:
    """One report table row (one collected/correlated test)."""

    item: (
        str  # case key, or a plain (http-less) fallback: docstring :id: / module::name
    )
    action: str  # created | updated | skipped | failed | limited
    result: str = ""  # created/updated Test Result key (test-run); empty otherwise
    fix_version: str = ""
    arch: str = ""
    assignee: str = (
        ""  # displayName of the assignee applied to created results, else ""
    )
    compose: str = ""
    detail: str = ""  # skipped reason / failure message / free-text note


@dataclass
class ReportHeader:
    """Run-level metadata rendered into the report header."""

    tool_version: str
    project: str
    mode: str  # "DRY-RUN" | "EXECUTE"
    timestamp: str  # ISO 8601 UTC, e.g. 2026-12-15T12:34:56Z
    compose: str = ""
    cycle: str = ""
    arch: str = ""
    git_ref: str = ""  # upstream SHA/ref of the tests checkout, if detected


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def report_format_for(path: str) -> str:
    """Return "html" or "markdown" for *path* based on its extension.

    Raises :class:`ReportFormatError` when the extension is missing or
    unsupported (callers turn this into a usage error before any work).
    """

    ext = os.path.splitext(path or "")[1].lower()
    if ext == ".html":
        return "html"
    if ext == ".md":
        return "markdown"
    if not ext:
        raise ReportFormatError(
            f"--report path {path!r} has no extension; use .html or .md"
        )
    raise ReportFormatError(
        f"--report path {path!r}: unsupported extension {ext!r}; use .html or .md"
    )


def leading_issue_key(text: str) -> str:
    """Extract a leading Jira issue key (``PROJ-123``) from *text*, else "".

    Skip/failure reasons produced by beteljira embed the key up front
    (e.g. ``RHELTEST-123: no fields differ``) when one is known.
    """

    match = _JIRA_KEY_RE.match((text or "").strip())
    return match.group(1) if match else ""


def _action_counts(rows):
    counts = Counter(row.action for row in rows)
    ordered = [(action, counts[action]) for action in REPORT_ACTIONS if counts[action]]
    ordered += sorted(
        ((action, n) for action, n in counts.items() if action not in REPORT_ACTIONS),
    )
    return ordered


def _fix_version_counts(rows):
    return sorted(Counter(row.fix_version or "(none)" for row in rows).items())


def _any_fix_version(rows) -> bool:
    return any(row.fix_version for row in rows)


def _markdown_cell(value) -> str:
    text = " ".join(str(value or "").split())
    return text.replace("\\", "\\\\").replace("|", "\\|")


def render_markdown(header: ReportHeader, rows) -> str:
    out = ["# beteljira report", ""]
    if header.mode == "DRY-RUN":
        out.append("**Mode:** DRY-RUN — no changes made to Jira")
    else:
        out.append("**Mode:** EXECUTE — changes were written to Jira")
    out.append("")
    out.append(f"- Tool version: {_markdown_cell(header.tool_version)}")
    out.append(f"- Project: {_markdown_cell(header.project)}")
    if header.compose:
        out.append(f"- Compose: {_markdown_cell(header.compose)}")
    if header.cycle:
        out.append(f"- Test Cycle: {_markdown_cell(header.cycle)}")
    if header.arch:
        out.append(f"- Architecture: {_markdown_cell(header.arch)}")
    if header.git_ref:
        out.append(f"- Git ref: {_markdown_cell(header.git_ref)}")
    out.append(f"- Timestamp (UTC): {_markdown_cell(header.timestamp)}")
    out.append("")
    out.append(
        "| Case | Action | Result | Fix Version | Arch | Assignee | Compose | Detail |"
    )
    out.append("|---|---|---|---|---|---|---|---|")
    for row in rows:
        out.append(
            "| "
            + " | ".join(
                _markdown_cell(cell)
                for cell in (
                    row.item,
                    row.action,
                    row.result,
                    row.fix_version,
                    row.arch,
                    row.assignee,
                    row.compose,
                    row.detail,
                )
            )
            + " |"
        )
    out.append("")
    out.append("## Summary")
    out.append("")
    out.append("### Totals by action")
    out.append("")
    action_counts = _action_counts(rows)
    if action_counts:
        for action, count in action_counts:
            out.append(f"- {action}: {count}")
    else:
        out.append("- (no items)")
    if _any_fix_version(rows):
        out.append("")
        out.append("### Totals by fixVersion")
        out.append("")
        for fix_version, count in _fix_version_counts(rows):
            out.append(f"- {_markdown_cell(fix_version)}: {count}")
    out.append("")
    out.append(
        f"*Informational only — not a record of truth. "
        f"Generated by beteljira {_markdown_cell(header.tool_version)}.*"
    )
    out.append("")
    return "\n".join(out)


_HTML_STYLE = """
:root { color-scheme: light; }
body { font-family: -apple-system, "Segoe UI", Helvetica, Arial, sans-serif;
       margin: 2rem auto; max-width: 72rem; padding: 0 1rem; color: #1b1b1b; }
h1 { font-size: 1.5rem; border-bottom: 2px solid #e0e0e0; padding-bottom: .4rem; }
h2 { font-size: 1.1rem; }
.banner { display: inline-block; padding: .4rem .9rem; border-radius: 4px;
          font-weight: 700; letter-spacing: .02em; margin: .5rem 0 1rem; }
.banner-dry-run { background: #fff3cd; color: #856404; border: 1px solid #ffeeba; }
.banner-execute { background: #f8d7da; color: #721c24; border: 1px solid #f5c6cb; }
dl.meta { display: grid; grid-template-columns: max-content 1fr;
          gap: .15rem 1.2rem; margin: 0 0 1rem; }
dl.meta dt { font-weight: 600; color: #444; }
dl.meta dd { margin: 0; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
             font-size: .85rem; }
table { border-collapse: collapse; width: 100%; font-size: .85rem; }
th, td { border: 1px solid #ddd; padding: .35rem .6rem; text-align: left;
         vertical-align: top; }
th { background: #f2f2f2; }
tbody tr:nth-child(even) { background: #fafafa; }
td.action { font-weight: 700; }
.action-created { color: #0a7a2f; }
.action-updated { color: #0b5cad; }
.action-skipped { color: #6b6b6b; }
.action-failed  { color: #b00020; }
.action-limited { color: #8a6d3b; }
.summary { margin-top: 1.5rem; border-top: 2px solid #e0e0e0; padding-top: .5rem; }
.summary ul { margin-top: .2rem; }
.disclaimer { color: #666; font-size: .8rem; margin-top: 1.5rem;
              border-top: 1px solid #eee; padding-top: .5rem; }
"""


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def render_html(header: ReportHeader, rows) -> str:
    dry_run = header.mode == "DRY-RUN"
    banner_class = "banner-dry-run" if dry_run else "banner-execute"
    banner_text = (
        "DRY-RUN — no changes made to Jira"
        if dry_run
        else "EXECUTE — changes were written to Jira"
    )
    meta_rows = [
        ("Tool version", header.tool_version),
        ("Project", header.project),
    ]
    if header.compose:
        meta_rows.append(("Compose", header.compose))
    if header.cycle:
        meta_rows.append(("Test Cycle", header.cycle))
    if header.arch:
        meta_rows.append(("Architecture", header.arch))
    if header.git_ref:
        meta_rows.append(("Git ref", header.git_ref))
    meta_rows.append(("Timestamp (UTC)", header.timestamp))

    parts = [
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n',
        f"<title>beteljira report — {_esc(header.project)} — {_esc(header.timestamp)}</title>\n",
        f"<style>{_HTML_STYLE}</style>\n</head>\n<body>\n",
        "<h1>beteljira report</h1>\n",
        f'<p class="banner {banner_class}">{_esc(banner_text)}</p>\n',
        '<dl class="meta">\n',
    ]
    for label, value in meta_rows:
        parts.append(f"<dt>{_esc(label)}</dt><dd>{_esc(value)}</dd>\n")
    parts.append("</dl>\n")
    parts.append(
        "<table>\n<thead><tr><th>Case</th><th>Action</th><th>Result</th>"
        "<th>Fix Version</th><th>Arch</th><th>Assignee</th><th>Compose</th>"
        "<th>Detail</th></tr></thead>\n<tbody>\n"
    )
    for row in rows:
        action = str(row.action or "")
        action_class = re.sub(r"[^a-z0-9_-]", "", action.lower()) or "unknown"
        parts.append(
            "<tr>"
            f"<td>{_esc(row.item)}</td>"
            f'<td class="action action-{_esc(action_class)}">{_esc(action)}</td>'
            f"<td>{_esc(row.result)}</td>"
            f"<td>{_esc(row.fix_version)}</td>"
            f"<td>{_esc(row.arch)}</td>"
            f"<td>{_esc(row.assignee)}</td>"
            f"<td>{_esc(row.compose)}</td>"
            f"<td>{_esc(row.detail)}</td>"
            "</tr>\n"
        )
    parts.append("</tbody>\n</table>\n")
    parts.append(
        '<section class="summary">\n<h2>Summary</h2>\n<h3>Totals by action</h3>\n<ul>\n'
    )
    action_counts = _action_counts(rows)
    if action_counts:
        for action, count in action_counts:
            parts.append(f"<li>{_esc(action)}: {count}</li>\n")
    else:
        parts.append("<li>(no items)</li>\n")
    parts.append("</ul>\n")
    if _any_fix_version(rows):
        parts.append("<h3>Totals by fixVersion</h3>\n<ul>\n")
        for fix_version, count in _fix_version_counts(rows):
            parts.append(f"<li>{_esc(fix_version)}: {count}</li>\n")
        parts.append("</ul>\n")
    parts.append("</section>\n")
    parts.append(
        f'<p class="disclaimer">Informational only — not a record of truth. '
        f"Generated by beteljira {_esc(header.tool_version)}. "
        f"The only identity data included is the assignee displayName of "
        f"newly created Test Results.</p>\n"
    )
    parts.append("</body>\n</html>\n")
    return "".join(parts)


def render_report(header: ReportHeader, rows, fmt: str) -> str:
    if fmt == "html":
        return render_html(header, rows)
    if fmt == "markdown":
        return render_markdown(header, rows)
    raise ReportFormatError(f"unsupported report format {fmt!r}")


def write_report(path: str, header: ReportHeader, rows) -> None:
    """Render the report and write it to *path* atomically.

    The content is written to a temporary file in the destination
    directory, fsynced, then atomically renamed over *path* — a reader
    never sees a half-written report and a failed write never clobbers a
    previous report. Raises on any failure (missing parent directory,
    permission denied, disk full, ...); callers must catch and warn —
    a report failure never fails the command.
    """

    fmt = report_format_for(path)
    content = render_report(header, rows, fmt)
    directory = os.path.dirname(path) or "."
    ext = os.path.splitext(path)[1].lower()
    fd, tmp_path = tempfile.mkstemp(
        prefix=".beteljira-report-", suffix=ext or ".tmp", dir=directory
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise
