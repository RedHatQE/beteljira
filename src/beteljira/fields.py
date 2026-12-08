# SPDX-License-Identifier: GPL-3.0-or-later
"""Field mapping helpers: templates, coercion, and profile-aware rendering."""

import re


def truncate_summary(text, limit=255):
    """Truncate a Jira summary to `limit` chars (Jira's hard cap) with an ellipsis."""
    text = str(text)
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


class TemplateError(Exception):
    pass


def render_template(template, context):
    """Render ``{field}`` placeholders with values from ``context``.

    Missing keys render as empty strings (never raises on unknown keys, so
    profiles stay tolerant), but a template referencing an *empty* value is
    rendered verbatim minus the placeholder.
    """

    def replace(match):
        key = match.group(1)
        value = context.get(key)
        return "" if value is None else str(value)

    return re.sub(r"\{([A-Za-z0-9_.-]+)\}", replace, template)


def split_list(value):
    """Split a docstring list value (str or list[str]) into clean items."""
    if value is None:
        return []
    if isinstance(value, list):
        items = [item.strip() for item in value]
    else:
        items = re.split(r"[,\n]", str(value))
    return [item for item in (item.strip() for item in items) if item]


def docstring_context(test):
    """Build the template context for a collected test."""
    fields = dict(test.fields)
    fields.setdefault("name", test.name)
    fields.setdefault("module", test.module)
    import os

    module_leaf = (
        test.module.replace(os.sep, ".")
        .replace("/", ".")
        .removesuffix(".py")
        .split(".")[-1]
    )
    fields.setdefault("classname", test.parent_class or module_leaf)
    fields.setdefault(
        "signature",
        (
            f"{test.module.replace('/', '.').removesuffix('.py')}.{test.parent_class + '.' if test.parent_class else ''}{test.name}"
        ),
    )
    fields.setdefault("lineno", str(test.lineno))
    fields.setdefault("path", test.module)
    return fields


def parse_tier(value):
    """Extract the tier number from a value like 'Tier 1' / 'tier1'."""
    if not value:
        return None
    match = re.search(r"(?i)tier\s*[-=_]?\s*([0-3])\b", str(value))
    return match.group(1) if match else None


def wiki_table(headers, rows):
    """Render a Jira wiki-markup table (string fields)."""
    lines = ["|| " + " || ".join(str(h) for h in headers) + " ||"]
    for row in rows:
        cells = [str(cell).replace("\n", " ") for cell in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)
