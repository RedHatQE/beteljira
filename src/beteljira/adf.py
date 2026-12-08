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
            "content": [paragraph(text_node(text))],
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
