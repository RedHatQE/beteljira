# SPDX-License-Identifier: GPL-3.0-or-later
"""Parsers for Betelgeuse-style RST docstrings.

Adapted from Betelgeuse (https://github.com/SatelliteQE/betelgeuse),
originally Copyright (C) 2017-2021 Red Hat, Inc., licensed under GPL-3.0.

This parser intentionally supports the *common subset* of RST field lists
used by test-case docstrings:

    :field: value                    (single-line value)
    :field:
        continued value              (indented block)
        1. a numbered list item      (lists become real Python lists)

Values are returned as plain text: inline markup (double-backtick literals,
`*emphasis*`, role references) is stripped. Numbered (``N.`` / ``N)``) and
bulleted (``-``, ``*``) lists become ``list[str]``; everything else is a
single string.

Anything fancier (directives, roles, escaped markup) is *not* special-cased;
such constructs survive verbatim in the text. If you need full RST, keep a
custom parser behind this module's API.
"""

import re

FIELD_RE = re.compile(r"^:([A-Za-z0-9_.-]+):[ \t]*(.*)$")
LIST_ITEM_RE = re.compile(r"^\s*(?:\d+[.)]|#[.)]?|[-*+])\s+(.*)$")
_EMPHASIS_RES = [
    (re.compile(r"``([^`]+)``"), r"\1"),  # ``literal``
    (re.compile(r"`([^`]+)`"), r"\1"),  # `reference` text
    (re.compile(r"\*\*([^*]+)\*\*"), r"\1"),
    (re.compile(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])"), r"\1"),
    (re.compile(r"(?<![\w_])_([^_\n]+)_(?![\w_])"), r"\1"),
]


def _strip_inline_markup(text):
    for pattern, repl in _EMPHASIS_RES:
        text = pattern.sub(repl, text)
    return text


def _dedent(lines):
    """Remove the common leading indent of a block of lines (ignoring empties)."""
    indents = [len(line) - len(line.lstrip()) for line in lines if line.strip()]
    if not indents:
        return list(lines)
    margin = min(indents)
    return [line[margin:] if line.strip() else "" for line in lines]


def _parse_body(lines):
    """Parse a field body block into a value.

    Returns a list[str] when the body is a numbered/bulleted list, otherwise
    the joined paragraph text.
    """
    lines = _dedent(lines)

    # Decide up front whether this body is a list.
    if any(LIST_ITEM_RE.match(line) for line in lines):
        items = []
        current = None
        for line in lines:
            match = LIST_ITEM_RE.match(line)
            if match:
                if current is not None:
                    items.append(current)
                current = [match.group(1).strip()]
            else:
                stripped = line.strip()
                if stripped and current is not None:
                    current.append(stripped)
        if current is not None:
            items.append(current)
        return [_strip_inline_markup(" ".join(item)).strip() for item in items]

    text = "\n".join(line.rstrip() for line in lines)
    return _strip_inline_markup(" ".join(text.split()))


def parse_docstring(docstring):
    """Parse a test docstring into a dictionary of ``{field: value}``.

    Values are ``str`` for paragraph fields and ``list[str]`` for list
    fields. Field names are lowercased. Later duplicates override earlier
    ones (matching Betelgeuse).
    """
    if not docstring:
        return {}

    fields = {}
    current_name = None
    current_body = []

    def flush():
        nonlocal current_name, current_body
        if current_name is not None:
            fields[current_name] = _parse_body(current_body)
        current_name = None
        current_body = []

    for raw_line in docstring.expandtabs(8).splitlines():
        stripped = raw_line.strip()
        match = FIELD_RE.match(stripped)
        if match:
            flush()
            current_name = match.group(1).lower()
            same_line = match.group(2).strip()
            if same_line:
                current_body = [same_line]
            continue
        if current_name is not None:
            # Preserve blank lines inside the block to keep paragraph breaks.
            current_body.append(raw_line.rstrip())

    flush()
    return fields


MARKER_PATTERN = re.compile(r"(?:pytest\.mark\.)?([^(\s()]+)(?=\s*\(|\s*$)")


def parse_markers(all_markers, ignore_patterns=None):
    """Collapse a [[module, class], [function, ...]] marker list into a string."""
    flattened = [marker for marker_list in all_markers for marker in marker_list]
    markers = []
    for marker in flattened:
        match = MARKER_PATTERN.search(marker)
        if match:
            markers.append(match.group(1))
    if ignore_patterns:
        ignore_res = [re.compile(pattern) for pattern in ignore_patterns]
        markers = [
            m for m in markers if not any(regex.fullmatch(m) for regex in ignore_res)
        ]
    return ", ".join(markers)


def pair_steps(steps, expected_results):
    """Pair up ``:steps:`` and ``:expectedresults:`` values.

    Values may be lists (numbered/bulleted lists in the docstring) or plain
    strings. Returns a list of ``(step, expected_result)`` pairs; when the
    structures don't align, a single pair with the full text is returned.
    """
    if not steps or not expected_results:
        return []
    if isinstance(steps, list) and isinstance(expected_results, list):
        if len(steps) == len(expected_results):
            return list(zip(steps, expected_results, strict=False))
        return [("\n".join(steps), "\n".join(expected_results))]

    def text(v):
        return "\n".join(v) if isinstance(v, list) else v

    return [(text(steps), text(expected_results))]
