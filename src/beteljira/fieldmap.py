# SPDX-License-Identifier: GPL-3.0-or-later
"""Runtime resolution of Jira field *names* to customfield ids.

Profiles may spell any Jira field slot as:

* a field id — ``customfield_11498`` (case-insensitive, passed through with
  canonical casing), or
* a known system field — ``summary``, ``description``, ``components``,
  ``labels``, ``fixVersions``, ``assignee``, ``issuetype``, ``parent``,
  ``reporter``, ``project``, ``status`` (case-insensitive, spelled with
  canonical casing), or
* a human-readable field **name** as shown in the Jira UI
  (``"Test Steps"``, ``"Tier"``) — resolved at run time.

Names are site-specific, so resolution happens against the live instance via
a single ``GET /rest/api/3/field`` call (a flat list of every field visible
to the client), memoized per invocation. Matching is an exact,
case-insensitive comparison of the (whitespace-trimmed) name. Outcomes:

* exactly one match → the slot is rewritten to the matching field id;
* zero matches → the original token is kept and a warning lists similarly
  named candidates (best-effort substring match, capped);
* more than one match → the first match is kept and a warning lists the
  matches (capped).

The ``/field`` endpoint is only called when at least one profile slot needs
resolving; profiles written entirely in field ids (like the built-ins) never
trigger a request. Pure offline flows (no client configured) skip resolution
silently: tokens are passed through unchanged.

Resolution rewrites the *field* mapping only. Field **values** — e.g.
AssignedTeam / Tier option values, ``assigned_team_aliases`` — are never
resolved; they are sent verbatim as before.
"""

import logging
import re

logger = logging.getLogger(__name__)

CUSTOMFIELD_RE = re.compile(r"customfield_[0-9]+\Z", re.IGNORECASE)

_SYSTEM_FIELD_CANONICAL = {
    "summary": "summary",
    "description": "description",
    "components": "components",
    "labels": "labels",
    "fixversions": "fixVersions",
    "assignee": "assignee",
    "issuetype": "issuetype",
    "parent": "parent",
    "reporter": "reporter",
    "project": "project",
    "status": "status",
}

SYSTEM_FIELDS = frozenset(_SYSTEM_FIELD_CANONICAL)

# Profile attributes holding a single Jira field id/name.
_SINGLE_FIELD_ATTRS = (
    "lookup_field",
    "case_test_steps_field",
    "case_assigned_team_field",
    "case_tier_field",
    "case_external_url_field",
    "case_automation_url_field",
    "result_parameter_field",
    "result_compose_field",
    "result_fix_version_field",
    "result_architecture_field",
    "result_component_version_field",
    "result_test_steps_field",
)

# Profile attributes holding a list of Jira field ids/names.
_LIST_FIELD_ATTRS = (
    "case_update_fields",
    "upsert_match",
)

_MAX_CANDIDATES = 8


class FieldResolutionError(RuntimeError):
    """The /field listing could not be fetched; names cannot be resolved."""


def passthrough_canonical(value):
    """Canonical spelling of a field id / known system field, or None.

    ``customfield_11498`` and system fields are recognized case-insensitively;
    the returned token uses the canonical casing (a ``customfield_NNNNN`` id
    lowercased, system fields spelled as Jira expects them, e.g.
    ``fixVersions``), so a profile that "works" in JQL also round-trips as a
    REST payload key.
    """
    token = str(value).strip()
    if CUSTOMFIELD_RE.fullmatch(token):
        return token.lower()
    return _SYSTEM_FIELD_CANONICAL.get(token.lower())


def is_passthrough_token(value):
    """True when `value` is already a field id or a known system field."""
    return passthrough_canonical(value) is not None


class FieldResolver:
    """Resolves field-name tokens against one Jira instance (memoized)."""

    def __init__(self, client):
        self.client = client
        self._by_name = None  # lower(name) -> [(id, name), ...]
        self._all_fields = None  # [(id, name), ...] in server order
        self._resolved = {}  # token -> (replacement, warning | None)

    def _ensure_loaded(self):
        if self._by_name is not None:
            return
        try:
            fields = self.client.list_fields()
        except Exception as exc:
            raise FieldResolutionError(
                f"could not list Jira fields (GET /field): {exc}. "
                "Use customfield_NNNNN ids in the profile, or fix Jira access."
            ) from exc
        if not isinstance(fields, list):
            raise FieldResolutionError(
                f"GET /field returned {type(fields).__name__}, expected a list "
                "of field objects. Use customfield_NNNNN ids in the profile, "
                "or fix Jira access."
            )
        by_name: dict[str, list[tuple[str, str]]] = {}
        all_fields = []
        for entry in fields or []:
            if not isinstance(entry, dict):
                continue
            fid, name = entry.get("id"), entry.get("name")
            if not fid or not name:
                continue
            pair = (str(fid), str(name))
            all_fields.append(pair)
            by_name.setdefault(pair[1].strip().lower(), []).append(pair)
        self._by_name = by_name
        self._all_fields = all_fields

    def _candidates(self, token):
        needle = token.strip().lower()
        hits = [
            (fid, name)
            for fid, name in self._all_fields
            if needle in name.strip().lower() or name.strip().lower() in needle
        ]
        return hits[:_MAX_CANDIDATES]

    def resolve(self, value):
        """Resolve one token → (replacement_token, warning | None).

        Never raises for a miss/ambiguity (warns and keeps a token instead);
        raises :class:`FieldResolutionError` only when the /field listing
        itself cannot be fetched.
        """
        token = str(value).strip()
        canonical = passthrough_canonical(token)
        if canonical is not None:
            return canonical, None
        if not token:
            return token, (
                "empty field token in the profile; keeping it as-is. "
                "Remove it or give the slot a field id or name."
            )
        cached = self._resolved.get(token)
        if cached is not None:
            return cached
        self._ensure_loaded()
        matches = self._by_name.get(token.lower(), [])
        if len(matches) == 1:
            result = (matches[0][0], None)
        elif not matches:
            suggestions = self._candidates(token)
            if suggestions:
                hint = (
                    "Did you mean: "
                    + ", ".join(f'"{name}" ({fid})' for fid, name in suggestions)
                    + "?"
                )
            else:
                hint = "no similarly named fields found."
            result = (
                token,
                f"Jira field {token!r} not found by name (exact, "
                f"case-insensitive match against GET /field); keeping it "
                f"as-is. {hint}",
            )
        else:
            listing = ", ".join(
                f'"{name}" ({fid})' for fid, name in matches[:_MAX_CANDIDATES]
            )
            extra = len(matches) - _MAX_CANDIDATES
            if extra > 0:
                listing += f", +{extra} more"
            result = (
                matches[0][0],
                f"Jira field {token!r} matched {len(matches)} fields by name "
                f"({listing}); using the first: {matches[0][0]}.",
            )
        self._resolved[token] = result
        return result


def resolve_tokens(tokens, resolver):
    """Resolve a raw list of field tokens with an existing resolver.

    Returns ``(resolved_list, warnings)``. Field ids and known system fields
    pass through (with canonical casing); names are resolved (or kept with a
    warning).
    """
    out, warnings = [], []
    for item in tokens:
        replacement, warning = resolver.resolve(item)
        out.append(replacement)
        if warning and warning not in warnings:
            warnings.append(warning)
    return out, warnings


def resolve_profile_fields(profile, client, resolver=None):
    """Rewrite field-name slots on `profile` in place to customfield ids.

    Returns the list of warnings (empty when everything resolved cleanly or
    nothing needed resolving). With ``client=None`` this is a silent
    pass-through — offline flows keep the historical behaviour.

    Raises :class:`FieldResolutionError` when a name needs resolving but the
    /field listing cannot be fetched.
    """
    if client is None:
        return []
    if resolver is None:
        resolver = FieldResolver(client)
    warnings = []

    def note(warning):
        if warning and warning not in warnings:
            warnings.append(warning)

    for attr in _SINGLE_FIELD_ATTRS:
        value = getattr(profile, attr, "") or ""
        if not value:
            continue
        replacement, warning = resolver.resolve(value)
        if replacement != value:
            setattr(profile, attr, replacement)
        note(warning)

    for attr in _LIST_FIELD_ATTRS:
        values = getattr(profile, attr, None)
        if values is None:
            continue
        resolved, extra = resolve_tokens(values, resolver)
        if resolved != list(values):
            setattr(profile, attr, resolved)
        for warning in extra:
            note(warning)

    for warning in warnings:
        logger.warning("%s", warning)
    return warnings
