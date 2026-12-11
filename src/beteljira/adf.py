# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal Atlassian Document Format (ADF) builders.

Only the node types needed for beteljira descriptions are implemented:
paragraphs, bullet lists, tables, and text marks (strong, code, link).
"""

from typing import Any


def text_node(text, *, strong=False, code=False, href=None):
    node: dict[str, Any] = {"type": "text", "text": str(text)}
    marks = []
    if strong:
        marks.append({"type": "strong"})
    if code:
        marks.append({"type": "code"})
    if href:
        marks.append({"type": "link", "attrs": {"href": href}})
    if marks:
        node["marks"] = marks
    return node


def paragraph(*nodes):
    return {"type": "paragraph", "content": list(nodes)}


def hard_break():
    return {"type": "hardBreak"}


def _inline_nodes(text):
    """Inline nodes for cell/paragraph text: '\\n' becomes a hardBreak node."""

    parts = str(text).split("\n")
    nodes = []
    for index, part in enumerate(parts):
        if index:
            nodes.append(hard_break())
        if part:
            nodes.append(text_node(part))
    if not nodes:
        nodes.append(text_node(" "))
    return nodes


def adf_plain_text(value):
    """Extract the human-readable text from an ADF document (or a plain string)."""

    if value is None:
        return ""
    if isinstance(value, str):
        return value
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


def text_document(*paragraphs):
    return {"version": 1, "type": "doc", "content": list(paragraphs)}


def plain_text_document(text, *, strong=False):
    return text_document(paragraph(text_node(text, strong=strong)))


def bullet_list(items):
    return {
        "type": "bulletList",
        "content": [
            {"type": "listItem", "content": [paragraph(text_node(item))]}
            for item in items
        ],
    }


def table(headers, rows):
    """Build an ADF table from header labels and rows of plain-text cells."""

    def cell(text, header=False):
        cell_type = "tableHeader" if header else "tableCell"
        return {
            "type": cell_type,
            "attrs": {},
            "content": [paragraph(*_inline_nodes(text))],
        }

    content = [
        {
            "type": "tableRow",
            "content": [cell(header, header=True) for header in headers],
        }
    ]
    for row in rows:
        content.append({"type": "tableRow", "content": [cell(value) for value in row]})
    return {
        "type": "table",
        "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
        "content": content,
    }


def table_document(headers, rows):
    """Full ADF document wrapping a single table (for ADF table fields)."""

    return text_document(table(headers, rows))
