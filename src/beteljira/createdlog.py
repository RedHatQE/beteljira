# SPDX-License-Identifier: GPL-3.0-or-later
"""Append-only "created" log — belt-and-braces dedup for case creation.

.. warning::

   **``cf[10591]`` (the profile lookup field) remains the primary dedup.**
   This log is a *best-effort, host-local* backstop for repeated identical
   batch applies on one machine. It goes stale across machines, across
   branches, and whenever Jira is edited out-of-band — do not treat it as a
   source of truth. Rotate or delete it freely; the next run falls back to
   the ``cf[10591]`` lookup alone.

When enabled (``--created-log PATH`` / ``BETELJIRA_CREATED_LOG``), every
newly **created** Test Case appends one tab-separated line::

    <unixtime>\t<issue_key>\t<docstring-id>

On later runs — *before* the ``cf[10591]`` lookup — any test whose
docstring ``:id:`` appears in the log is reported as
``SKIP … created-log`` (never as failed) and no Jira call is made for it.
This protects against duplicate creation when the lookup cannot see a
freshly created issue yet (e.g. Jira search indexing lag right after a
batch apply).

Format and robustness rules:

* One line per create; tab-separated ``<unixtime>``, ``<issue_key>``,
  ``<docstring-id>``.
* Blank lines are ignored. Lines that do not parse (wrong field count,
  non-numeric timestamp, empty key/id) are counted as *malformed* — the
  caller warns and they are ignored; a corrupt log never aborts a run and
  never crashes the loader.
* If the file exceeds 100 MiB it is refused: a warning is emitted, the log
  is not read or appended, and the run proceeds using only the
  ``cf[10591]`` lookup. Rotate or truncate the file to re-enable it.
* The default is **disabled** (no flag, no env var): zero behavior change,
  nothing is read, written, or warned.
* Any I/O failure while reading or appending is reported as a warning —
  never a failure. The log is advisory; Jira is the system of record.
"""

import os
import time
from dataclasses import dataclass, field

from beteljira.fields import docstring_context

MAX_LOG_BYTES = 100 * 1024 * 1024  # 100 MiB — refuse anything larger, with a warning

LINE_FORMAT = "{ts}\t{key}\t{docstring_id}\n"


@dataclass
class CreatedLog:
    """Loaded state of a created log (or a refused/unusable one)."""

    path: str
    ids: set = field(default_factory=set)
    malformed: int = 0
    unusable: bool = False  # refused (oversize / unreadable) — no dedup, no appends
    warnings: list = field(default_factory=list)

    def contains(self, docstring_id) -> bool:
        if self.unusable:
            return False
        return str(docstring_id) in self.ids

    def record(self, issue_key, docstring_id) -> None:
        """Append one line for a freshly created issue; adds the id to the set.

        Raises OSError on write failure — callers decide how to report it
        (the CLI warns and continues; the run is never failed by this).
        """

        if self.unusable:
            return
        line = LINE_FORMAT.format(
            ts=int(time.time()), key=issue_key, docstring_id=docstring_id
        )
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(line)
        self.ids.add(str(docstring_id))


def created_log_skip(report, test, created_log, profile) -> bool:
    """Record ``test`` as skipped when its :id: is already in the log.

    Returns True (and appends the ``created-log`` skip to *report*) when the
    test must not be looked up/created; False otherwise. Shared by the CLI's
    resolve paths and by :func:`beteljira.testcases.upsert_cases` so the
    skip reason is identical everywhere.
    """

    if created_log is None:
        return False
    lookup_id = docstring_context(test).get(profile.lookup_from)
    if lookup_id and created_log.contains(lookup_id):
        report.skipped.append(
            (
                test,
                f"created-log: :id: {lookup_id} already recorded "
                "(cf[10591] remains the primary dedup)",
            )
        )
        return True
    return False


def parse_line(line: str):
    """Parse one log line → ``(unixtime, issue_key, docstring_id)`` or None.

    Blank lines and malformed lines return None; anything else raises
    nothing — callers tolerate None by counting and skipping.
    """

    text = line.rstrip("\n")
    if not text.strip():
        return None
    parts = text.split("\t")
    if len(parts) != 3:
        return None
    ts_raw, key, docstring_id = (part.strip() for part in parts)
    if not ts_raw.isdigit():
        return None
    if not key or not docstring_id:
        return None
    return int(ts_raw), key, docstring_id


def load_created_log(path: str) -> CreatedLog:
    """Load the created log at *path*; never raises.

    A missing file is an empty (usable) log. An oversize (>100 MiB) or
    unreadable file is returned with ``unusable=True`` and a human-readable
    warning attached — the caller decides how loudly to surface it.
    """

    log = CreatedLog(path=path)
    try:
        size = os.stat(path).st_size
    except FileNotFoundError:
        return log
    except OSError as exc:
        log.unusable = True
        log.warnings.append(
            f"created-log {path}: cannot stat ({exc}); ignoring the log for this run "
            "(cf[10591] lookup still applies)"
        )
        return log
    if size > MAX_LOG_BYTES:
        log.unusable = True
        log.warnings.append(
            f"created-log {path}: file is {size / (1024 * 1024):.1f} MiB "
            f"(> {MAX_LOG_BYTES // (1024 * 1024)} MiB limit); refusing to read or "
            "append to it for this run. Rotate or truncate the log to re-enable it "
            "(cf[10591] lookup still applies)"
        )
        return log
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError as exc:
        log.unusable = True
        log.warnings.append(
            f"created-log {path}: cannot read ({exc}); ignoring the log for this run "
            "(cf[10591] lookup still applies)"
        )
        return log
    for line in lines:
        parsed = parse_line(line)
        if parsed is None:
            if line.strip():
                log.malformed += 1
            continue
        log.ids.add(parsed[2])
    if log.malformed:
        log.warnings.append(
            f"created-log {path}: ignored {log.malformed} malformed line(s) "
            "(expected '<unixtime>\\t<issue_key>\\t<docstring-id>')"
        )
    return log
