# SPDX-License-Identifier: GPL-3.0-or-later
"""Client-side field canonicalization and diffing for targeted writes.

beteljira never pushes a blanket full-payload PUT on update. Instead, the
freshly built payload is compared field-by-field against the stored issue,
and only the differing fields are (a) listed in dry-run/resolve output and
(b) sent in ``PUT /issue/{key}``.

Comparison rules (canonical form):

* **ADF documents** compare *structurally* after normalization: node types,
  text (whitespace-collapsed), marks (link ``href`` kept, other mark attrs
  dropped) and content order are significant; node-level ``attrs``
  (table/cell layout hints Jira may rewrite) and the top-level ``version``
  key are ignored. Two ADF docs with the same semantic content therefore
  compare equal even if Jira re-serialized the document.
* **Strings** compare with all runs of whitespace collapsed.
* **Lists** compare as sets (order-insensitive), each item canonicalized.
* **Option objects** (``{"value": ...}``) compare on ``value`` only (Tier,
  AssignedTeam, Architecture, ...).
* **Component/version-like objects** (``{"name": ...}``) compare on ``name``.
* **Issue types** compare on the lower-cased ``name`` when present (Jira
  echoes id and name together; beteljira payloads typically carry the name),
  else on ``id``.
* Everything else falls back to a deterministic JSON rendering.

When the stored value cannot be canonicalized (unexpected shape — e.g. an
ADF node that is not an object), the stored value is **kept**, the field is
not written, and the field is reported via ``DiffResult.kept`` with a reason.
"""

import json
from dataclasses import dataclass, field

from beteljira.adf import adf_plain_text


class _Unset:
    """Sentinel: a value could not be canonicalized."""

    _instance = None

    def __repr__(self):
        return "UNSET"


UNSET = _Unset()

_WHITESPACE_STRIP = True  # documentation aid: strings always compare ws-collapsed


def _ws(value):
    return " ".join(str(value).split())


def normalize_adf(node):
    """Return the canonical structural form of an ADF node (nested dict).

    Raises ValueError on shapes that are not ADF objects.
    """

    if not isinstance(node, dict):
        raise ValueError(f"ADF node is not an object: {type(node).__name__}")
    node_type = node.get("type")
    if not isinstance(node_type, str) or not node_type:
        raise ValueError("ADF node missing a string 'type'")
    out = {"type": node_type}
    text = node.get("text")
    if text is not None:
        if not isinstance(text, str):
            raise ValueError("ADF text node has a non-string 'text'")
        collapsed = _ws(text)
        if collapsed:
            out["text"] = collapsed
    marks = node.get("marks")
    if marks is not None:
        if not isinstance(marks, list):
            raise ValueError("ADF 'marks' is not a list")
        normalized_marks = []
        for mark in marks:
            if not isinstance(mark, dict):
                raise ValueError("ADF mark is not an object")
            mark_out = {"type": mark.get("type")}
            if mark.get("type") == "link":
                href = (mark.get("attrs") or {}).get("href")
                mark_out["attrs"] = {"href": href}
            normalized_marks.append(mark_out)
        out["marks"] = sorted(
            normalized_marks, key=lambda m: json.dumps(m, sort_keys=True)
        )
    content = node.get("content")
    if content is not None:
        if not isinstance(content, list):
            raise ValueError("ADF 'content' is not a list")
        out["content"] = [normalize_adf(child) for child in content]
    return out


def _canon_generic(value):
    if isinstance(value, dict):
        return {str(key): _canon_generic(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_canon_generic(item) for item in value]
    if isinstance(value, str):
        return _ws(value)
    return value


def _canon(field_name, value):
    if value is None:
        return "empty:"
    if isinstance(value, bool):
        return "b:1" if value else "b:0"
    if isinstance(value, (int, float)):
        return f"n:{value}"
    if isinstance(value, str):
        return "s:" + _ws(value)
    if isinstance(value, dict):
        if value.get("type") == "doc":
            return "adf:" + json.dumps(
                normalize_adf(value), sort_keys=True, separators=(",", ":")
            )
        if "value" in value:
            inner = value["value"]
            if isinstance(inner, (dict, list)):
                return "opt:" + _canon(field_name, inner)
            return "opt:" + _ws(inner)
        if field_name == "issuetype":
            # Jira echoes the full issue-type object (id AND name); beteljira
            # payloads carry only one of them. Compare on the lower-cased name
            # when present (stable across id-less profiles), else on the id.
            if value.get("name"):
                return "itype:" + _ws(value["name"]).lower()
            return f"itype:{value.get('id')}"
        if isinstance(value.get("name"), str):
            # Component/version-like object: identity is the name.
            return "name:" + _ws(value["name"])
        # Deterministic fallback for shapes we do not model explicitly.
        return "json:" + json.dumps(_canon_generic(value), sort_keys=True)
    if isinstance(value, list):
        items = sorted(_canon(field_name, item) for item in value)
        return "set:" + json.dumps(items, sort_keys=True)
    raise ValueError(
        f"unsupported value type for {field_name!r}: {type(value).__name__}"
    )


def canonical_value(field_name, value):
    """Canonical comparison string, or the UNSET sentinel on failure."""

    try:
        return _canon(field_name, value)
    except Exception:
        return UNSET


def _display_item(value):
    if value is None:
        return "(absent)"
    if isinstance(value, dict):
        if value.get("type") == "doc":
            return "ADF: " + _ws(adf_plain_text(value))
        if "value" in value:
            return str(value["value"])
        if value.get("name"):
            return str(value["name"])
        if value.get("id"):
            return str(value.get("name") or value["id"])
        return json.dumps(_canon_generic(value), sort_keys=True)
    return _ws(value) if isinstance(value, str) else str(value)


def display_value(value, limit=120):
    """Human-readable one-line rendering of a field value, truncated to ``limit``."""

    if value is None:
        rendered = "(absent)"
    elif isinstance(value, dict) and value.get("type") == "doc":
        rendered = "ADF: " + (_ws(adf_plain_text(value)) or "(empty)")
    elif isinstance(value, list):
        rendered = "[" + ", ".join(_display_item(item) for item in value) + "]"
    else:
        rendered = _display_item(value)
    rendered = rendered.replace("\n", " ")
    if len(rendered) > limit:
        return rendered[: limit - 1] + "…"
    return rendered


@dataclass
class FieldDiff:
    field: str
    old: object
    new: object

    def render(self, limit=120):
        return f"{self.field}: {display_value(self.old, limit)} → {display_value(self.new, limit)}"


@dataclass
class DiffResult:
    changes: list = field(default_factory=list)  # list[FieldDiff]
    kept: list = field(default_factory=list)  # list of (field, reason)

    @property
    def changed_fields(self):
        return [change.field for change in self.changes]

    def payload_subset(self, payload):
        """The slice of ``payload`` holding only the fields that differ."""

        return {name: payload[name] for name in self.changed_fields if name in payload}


def diff_fields(payload, stored):
    """Compare a freshly built payload against the stored issue's fields.

    ``stored`` may be missing/None (unknown issue content): every payload
    field is then treated as different, except fields whose canonicalization
    fails (those are kept + reported). Fields absent from the payload are
    never written, by definition of this function.
    """

    changes = []
    kept = []
    stored = stored or {}
    for field_name, new_value in payload.items():
        old_value = stored.get(field_name)
        new_canon = canonical_value(field_name, new_value)
        old_canon = canonical_value(field_name, old_value)
        if new_canon is UNSET or old_canon is UNSET:
            side = "payload" if new_canon is UNSET else "stored"
            kept.append(
                (
                    field_name,
                    f"could not canonicalize the {side} value; stored value kept",
                )
            )
            continue
        if new_canon != old_canon:
            changes.append(FieldDiff(field_name, old_value, new_value))
    return DiffResult(changes, kept)
