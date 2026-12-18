# SPDX-License-Identifier: GPL-3.0-or-later
"""Activate existing workflow Draft issues (e.g. Test Cases) explicitly.

This module backs the ``test-case-activate`` command: given an *explicit*
selection of issue keys, transition each issue whose status is ``Draft`` to
``Active`` via the issue's own workflow transitions. Anything else is a
no-op:

* issue not found (or unreadable) -> recorded as failed;
* issue not in status ``Draft`` -> skipped (the actual status is reported);
* re-running after activation -> everything skips, exit 0 (idempotent).

Selection is never implicit: the caller must hand in the keys (see
:func:`parse_issue_keys` / :func:`load_issue_keys_file`). The transition is
discovered per issue via the client's transition endpoint and chosen by name
or target status ``Active`` (see :func:`beteljira.testcases.activate_case`) —
no transition id is hardcoded. Dry-run (``dry_run=True``) makes no writes;
it only reads each issue to build the plan.
"""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from beteljira.testcases import activate_case

logger = logging.getLogger(__name__)

# Jira issue keys: project key (leading letter, then letters/digits/underscore) - number.
_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*-\d+$")

STATUS_DRAFT = "draft"
STATUS_ACTIVE = "active"


@dataclass
class ActivateReport:
    """Outcome of one activation run.

    ``activated``: keys that were transitioned (execute) or would be
    transitioned (dry-run). ``skipped``: ``(key, reason)`` — non-Draft
    issues and anything that produced no write. ``failed``: ``(key,
    error)`` — missing issues, unreadable status, or a transition that
    could not be applied / verified. ``warnings``: ``(key, message)``.
    """

    activated: list = field(default_factory=list)  # keys
    skipped: list = field(default_factory=list)  # (key, reason)
    failed: list = field(default_factory=list)  # (key, error)
    warnings: list = field(default_factory=list)  # (key, message)
    dry_run: bool = True

    @property
    def ok(self):
        return not self.failed


def parse_issue_keys(tokens):
    """Normalize ``--issue`` tokens into a deduped key list (order preserved).

    Each token may itself be comma-separated (``--issue A-1,B-2``). Surrounding
    whitespace is stripped; empty tokens are dropped. Malformed keys are kept
    and reported by the caller as failures — this function does not raise.
    """

    keys = []
    seen = set()
    for token in tokens:
        for part in str(token).split(","):
            key = part.strip()
            if not key or key in seen:
                continue
            seen.add(key)
            keys.append(key)
    return keys


def load_issue_keys_file(path):
    """Read one key per line from ``path``.

    Blank lines and lines starting with ``#`` are ignored; commas per line are
    also tolerated and split. Returns the deduped key list (order preserved).
    Raises ``OSError`` on unreadable files (callers turn that into a usage
    error).
    """

    raw_lines = Path(path).read_text(encoding="utf-8").splitlines()
    tokens = [
        line.strip()
        for line in raw_lines
        if line.strip() and not line.strip().startswith("#")
    ]
    return parse_issue_keys(tokens)


def _issue_status(issue):
    """Extract the status name from a get_issue response, or None."""

    if not isinstance(issue, dict):
        return None
    status = (issue.get("fields") or {}).get("status")
    if isinstance(status, dict):
        name = status.get("name")
        return str(name).strip() if name else None
    return None


def _confirm_active(client, key):
    """Best-effort re-read: is the issue's status Active right now?"""

    try:
        issue = client.get_issue(key, fields=["status"])
    except Exception:  # noqa: BLE001 — verification is best-effort
        return False
    status = _issue_status(issue)
    return status is not None and status.lower() == STATUS_ACTIVE


def activate_drafts(client, keys, *, dry_run=True, verify=True):
    """Transition every explicitly selected Draft issue to Active.

    Per key: fetch the issue; missing/unreadable -> failed; status other
    than Draft -> skipped (actual status reported); Draft -> transition to
    Active via the issue's workflow transitions (name/target Active; see
    :func:`beteljira.testcases.activate_case`). After each execute-time
    transition, when ``verify`` is on, the issue is re-fetched and must read
    back as Active — a mismatch is recorded as failed. ``dry_run=True``
    makes no writes and no transition calls; it only reads issues.
    """

    report = ActivateReport(dry_run=dry_run)
    for key in keys:
        if not _KEY_RE.match(key):
            report.failed.append((key, "malformed issue key"))
            continue
        try:
            issue = client.get_issue(key, fields=["status"])
        except Exception as exc:  # noqa: BLE001 — collect, continue per key
            report.failed.append((key, f"could not fetch issue: {exc}"))
            continue
        status = _issue_status(issue)
        if issue is None or status is None:
            report.failed.append((key, "issue not found or status unreadable"))
            continue
        if status.lower() != STATUS_DRAFT:
            report.skipped.append((key, f"status is {status}"))
            continue
        if dry_run:
            report.activated.append(key)
            continue
        try:
            ok, note = activate_case(client, key)
        except Exception as exc:  # noqa: BLE001 — never wedge the batch
            ok, note = False, str(exc)
        if not ok:
            # A mutating call may have landed despite the error (see
            # JiraWriteError). When verify is on, read the issue back
            # before concluding anything.
            if verify and _confirm_active(client, key):
                logger.warning(
                    "transition of %s reported an error (%s) but the issue "
                    "reads Active — treating as activated",
                    key,
                    note,
                )
                report.warnings.append(
                    (
                        key,
                        f"transition reported an error ({note}) but the issue reads Active",
                    )
                )
                report.activated.append(key)
                continue
            report.failed.append((key, f"not activated — kept Draft ({note})"))
            continue
        if verify:
            try:
                check = client.get_issue(key, fields=["status"])
            except Exception as exc:  # noqa: BLE001 — report, continue
                report.failed.append((key, f"post-verify re-fetch failed: {exc}"))
                continue
            confirmed = _issue_status(check)
            if confirmed is None or confirmed.lower() != STATUS_ACTIVE:
                report.failed.append(
                    (
                        key,
                        f"post-verify mismatch: status is {confirmed or 'unreadable'}, expected Active",
                    )
                )
                continue
        report.activated.append(key)
    return report
