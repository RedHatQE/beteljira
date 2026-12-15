# SPDX-License-Identifier: GPL-3.0-or-later
"""Field buckets for update scoping on the Test Case update path.

The docstring is the source of truth for *case content*, but RHELTEST also
carries Polarion-migration lineage that beteljira must not trample (see
docs/upsert-semantics.md for the full doctrine):

* **Bucket A** — beteljira-owned, refreshed on update: the source/automation
  URL field (``case.automation_url_field``, e.g. RHELTEST ``customfield_10933``).
* **Bucket B** — RHELTEST/migration lineage, preserved:
    * ``labels`` — written on update as the *union* of stored and built; a
      write never drops a stored label (Polarion imported e.g. ``Positive``).
    * the external/reference URL field (``case.external_url_field``, e.g.
      RHELTEST ``customfield_10766``) — *write-once*: never overwritten on
      update, even if the docstring carries ``:reference:``; filled from the
      docstring only on create.
* **Bucket C** — content mirror (summary/description/steps/AssignedTeam/Tier/
  components/...): docstring-authored but **not** written on update unless the
  profile's ``[case] update_fields`` (or ``--update-fields``) opts in.

This module is pure logic: it takes the freshly built payload, the stored
issue's fields, and the effective ``update_fields`` list, and returns an
:class:`UpdatePlan` describing exactly what would be PUT and what is
preserved (and why). Both the execute path (``upsert_cases``) and the live
read-only resolve printout consume it, so what you see is what would be
written.
"""

import logging
from dataclasses import dataclass, field

from beteljira.diff import FieldDiff, diff_fields

logger = logging.getLogger(__name__)

# Unknown names already warned about this process (dedupe).
_unknown_warned = set()

BUCKET_A = "A"
BUCKET_B = "B"
BUCKET_C = "C"

NOTE_UNION = "preserved (union: never drop stored)"
NOTE_WRITE_ONCE = "preserved (write-once)"
NOTE_OUT_OF_SCOPE = "preserved (out of scope)"


def bucket_for(field_name, profile):
    """Assign a field to bucket A/B/C based on the profile's field mapping."""

    if field_name and field_name == profile.case_automation_url_field:
        return BUCKET_A
    if field_name == "labels" or (
        field_name and field_name == profile.case_external_url_field
    ):
        return BUCKET_B
    return BUCKET_C


@dataclass
class ScopedDiff:
    """A would-be change that is NOT written, with bucket and reason."""

    change: FieldDiff
    bucket: str
    note: str = NOTE_OUT_OF_SCOPE


@dataclass
class UpdatePlan:
    """What an update would write, and what it would preserve.

    * ``in_scope`` — fields to PUT (changed ∩ ``update_fields``, guards applied).
    * ``preserved`` — would-be changes not written (out of scope or guarded),
      each tagged with bucket and note.
    * ``kept`` — fields whose stored value cannot be canonicalized; never written.
    * ``write_fields`` — the exact dict to PUT (empty ⇒ skip the write).
    * ``had_changes`` — True when anything at all differed (for SKIP wording).
    """

    in_scope: list = field(default_factory=list)  # list[FieldDiff]
    preserved: list = field(default_factory=list)  # list[ScopedDiff]
    kept: list = field(default_factory=list)  # list[(field, reason)]
    write_fields: dict = field(default_factory=dict)
    had_changes: bool = False

    @property
    def hidden_count(self):
        """Preserved fields NOT already printed individually in default output.

        Write-once suppressions are always printed explicitly, so they are
        not counted here either.
        """

        return sum(1 for p in self.preserved if NOTE_WRITE_ONCE not in p.note)

    @property
    def guarded(self):
        return [p for p in self.preserved if NOTE_WRITE_ONCE in p.note]


def union_labels(built, stored):
    """Union of built and stored labels — never drops a stored label.

    Stored labels keep their order; new built labels are appended in built
    order. Falls back to ``built`` when either side is not a list.
    """

    if not isinstance(built, list) or not isinstance(stored, list):
        return built
    union = list(stored)
    for label in built:
        if label not in union:
            union.append(label)
    return union


def known_case_update_fields(profile):
    """Field names that ``[case] update_fields`` may legitimately mention.

    Used only to warn about typos/unknown names in ``update_fields`` — an
    unknown name simply never matches anything in the payload diff.
    """

    known = {"summary", "description", "components", "labels", "issuetype"}
    for candidate in (
        profile.case_test_steps_field,
        profile.case_tier_field,
        profile.case_assigned_team_field,
        profile.case_external_url_field,
        profile.case_automation_url_field,
        profile.lookup_field,
    ):
        if candidate:
            known.add(candidate)
    return known


def unknown_update_fields(update_fields, profile):
    """The subset of ``update_fields`` that no configured mapping produces."""

    if update_fields is None:
        return []
    known = known_case_update_fields(profile)
    return [name for name in update_fields if name not in known]


def warn_unknown_update_fields(update_fields, profile):
    """Log once per process about unknown ``update_fields`` names.

    Unknown names are harmless (they can never match a payload field) but
    usually indicate a typo, so surface them. Returns the unknown list.
    """

    unknown = unknown_update_fields(update_fields, profile)
    if not unknown:
        return []
    key = tuple(sorted(unknown))
    if key not in _unknown_warned:
        _unknown_warned.add(key)
        logger.warning(
            "update_fields lists unknown field name(s): %s (no configured "
            "[case] mapping produces them; they will never be written). "
            "Known: %s",
            ", ".join(unknown),
            ", ".join(sorted(known_case_update_fields(profile))),
        )
    return unknown


def evaluate_update(profile, fields, stored, update_fields):
    """Diff a built payload against stored values for the update path.

    Applies, in order:

    1. **Labels union** — the payload's labels are replaced by the union of
       stored and built labels before diffing, so a write can never drop a
       stored label. (If the built labels would have dropped stored labels,
       the raw would-be diff is reported as preserved with
       ``NOTE_UNION``.)
    2. **Write-once guard** — a change to the external/reference URL field
       (``case.external_url_field``) is *never* written on the update path,
       even if the field is explicitly listed in ``update_fields``. It is
       reported as ``NOTE_WRITE_ONCE``.
    3. **update_fields intersection** — remaining changed fields are kept
       only if present in ``update_fields`` (``None`` ⇒ no restriction,
       i.e. profiles without the key behave as before the scoping existed,
       with guards still applied). ``[]`` ⇒ nothing is written at all.

    Returns an :class:`UpdatePlan`.
    """

    stored = stored or {}

    # 1. Labels union (write side only; the raw diff is kept for honesty).
    raw_diff = diff_fields(fields, stored)
    write_fields = dict(fields)
    if "labels" in fields:
        write_fields["labels"] = union_labels(fields["labels"], stored.get("labels"))
    diff = diff_fields(write_fields, stored)

    preserved = []

    # 2. Write-once guard on the external/reference URL field.
    ext_url = profile.case_external_url_field
    remaining = []
    for change in diff.changes:
        if ext_url and change.field == ext_url:
            preserved.append(ScopedDiff(change, BUCKET_B, NOTE_WRITE_ONCE))
        else:
            remaining.append(change)

    # Note a labels drop that the union absorbed (would-be diff, never written).
    raw_labels = next((c for c in raw_diff.changes if c.field == "labels"), None)
    eff_labels = next((c for c in diff.changes if c.field == "labels"), None)
    if raw_labels is not None and eff_labels is None:
        preserved.append(ScopedDiff(raw_labels, BUCKET_B, NOTE_UNION))

    # 3. update_fields intersection.
    if update_fields is None:
        in_scope = remaining
    else:
        scope = set(update_fields)
        in_scope = [c for c in remaining if c.field in scope]
        for change in remaining:
            if change.field not in scope:
                preserved.append(
                    ScopedDiff(
                        change,
                        bucket_for(change.field, profile),
                        NOTE_OUT_OF_SCOPE,
                    )
                )

    write = {c.field: write_fields[c.field] for c in in_scope}
    had_changes = bool(in_scope or preserved)
    return UpdatePlan(
        in_scope=in_scope,
        preserved=preserved,
        kept=diff.kept,
        write_fields=write,
        had_changes=had_changes,
    )


def render_scoped(scoped, limit=110):
    """One-line rendering of a preserved change with bucket and note."""

    return f"{scoped.change.render(limit)}   [{scoped.bucket}] {scoped.note}"
