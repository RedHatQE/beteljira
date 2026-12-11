"""Unit tests for beteljira.diff — canonicalization and field-level diffing."""

import json

from beteljira.adf import paragraph, table_document, text_document, text_node
from beteljira.diff import (
    UNSET,
    canonical_value,
    diff_fields,
    display_value,
    normalize_adf,
)


def test_strings_compare_whitespace_collapsed():
    assert canonical_value("summary", "a  b\n c") == canonical_value("summary", "a b c")
    assert canonical_value("summary", "a b") != canonical_value("summary", "a c")


def test_adf_compares_structurally():
    doc = text_document(paragraph(text_node("hello   world")))
    same = text_document(paragraph(text_node(" hello  world")))
    other = text_document(paragraph(text_node("hello world!")))
    assert canonical_value("description", doc) == canonical_value("description", same)
    assert canonical_value("description", doc) != canonical_value("description", other)


def test_adf_ignores_presentational_attrs_and_version():
    table = table_document(["#", "Step"], [["1", "do it"]])
    echoed = json.loads(json.dumps(table))
    echoed["version"] = 2  # Jira re-serializes; version is not significant
    echoed["content"][0]["attrs"] = {"layout": "wide", "isNumberColumnEnabled": True}
    assert canonical_value("customfield_11498", table) == canonical_value(
        "customfield_11498", echoed
    )


def test_adf_link_href_is_significant():
    one = text_document(paragraph(text_node("x", href="https://a.test/1")))
    two = text_document(paragraph(text_node("x", href="https://a.test/2")))
    assert canonical_value("description", one) != canonical_value("description", two)


def test_adf_hardbreak_text_differs_from_table():
    """Imported (hardBreak paragraphs) steps vs beteljira table steps differ."""
    imported = text_document(
        paragraph(text_node("1. step one"), text_node("\n"), text_node("2. step two"))
    )
    table = table_document(["#", "Step"], [["1", "step one"], ["2", "step two"]])
    assert canonical_value("customfield_11498", imported) != canonical_value(
        "customfield_11498", table
    )


def test_lists_compare_as_sets():
    assert canonical_value("labels", ["a", "b", "c"]) == canonical_value(
        "labels", ["c", "a", "b"]
    )
    assert canonical_value("labels", ["a", "b"]) != canonical_value(
        "labels", ["a", "b", "c"]
    )


def test_components_compare_on_name_ignoring_jira_extras():
    stored = [
        {
            "self": "https://x",
            "id": "100",
            "name": "rhc",
            "description": "d",
            "style": "",
        }
    ]
    mine = [{"name": "rhc"}]
    assert canonical_value("components", stored) == canonical_value("components", mine)


def test_option_objects_compare_on_value():
    stored = {"self": "https://x", "id": "13597", "value": "subs-client-tools-null"}
    mine = {"value": "subs-client-tools-null"}
    assert canonical_value("customfield_10606", stored) == canonical_value(
        "customfield_10606", mine
    )
    assert canonical_value("customfield_10606", stored) != canonical_value(
        "customfield_10606", {"value": "other-team"}
    )


def test_issuetype_compares_on_name_when_present():
    stored = {
        "self": "https://x",
        "id": "10239",
        "name": "Test Case",
        "subtask": False,
    }
    # beteljira name-only payload vs full stored object: equal
    assert canonical_value("issuetype", stored) == canonical_value(
        "issuetype", {"name": "Test Case"}
    )
    # case-insensitive name comparison
    assert canonical_value("issuetype", stored) == canonical_value(
        "issuetype", {"name": "test case"}
    )
    # different type differs
    assert canonical_value("issuetype", stored) != canonical_value(
        "issuetype", {"name": "Test Result"}
    )
    # id-only sides still compare on id
    assert canonical_value("issuetype", {"id": "10239"}) == canonical_value(
        "issuetype", {"id": "10239"}
    )


def test_missing_and_empty_compare_equal():
    assert canonical_value("customfield_10766", None) == canonical_value(
        "customfield_10766", None
    )


def test_unparseable_stored_value_is_unset():
    assert (
        canonical_value("customfield_11498", {"type": "doc", "content": "nope"})
        is UNSET
    )
    assert canonical_value("summary", object()) is UNSET


def test_diff_fields_reports_changes_with_old_and_new():
    payload = {"summary": "new title", "labels": ["Automated"]}
    stored = {"summary": "old title", "labels": ["Automated"]}
    result = diff_fields(payload, stored)
    assert result.changed_fields == ["summary"]
    assert result.changes[0].old == "old title"
    assert result.changes[0].new == "new title"
    assert result.kept == []
    assert result.payload_subset(payload) == {"summary": "new title"}


def test_diff_fields_keeps_unparseable_stored_value():
    payload = {"customfield_11498": table_document(["#", "Step"], [["1", "x"]])}
    stored = {"customfield_11498": {"type": "doc", "content": "not-a-list"}}
    result = diff_fields(payload, stored)
    assert result.changes == []
    assert result.kept == [
        (
            "customfield_11498",
            "could not canonicalize the stored value; stored value kept",
        )
    ]


def test_diff_fields_missing_stored_field_is_a_change():
    payload = {"customfield_10933": "https://x.test/repo/blob/sha/f.py#L1"}
    result = diff_fields(payload, {})
    assert result.changed_fields == ["customfield_10933"]


def test_normalize_adf_strips_empty_text_nodes():
    node = paragraph(text_node("   "), text_node("real"))
    normalized = normalize_adf(node)
    texts = [n.get("text") for n in normalized["content"]]
    assert "real" in texts
    assert all(t for t in texts if t)


def test_display_value_truncates_and_renders():
    assert display_value(None) == "(absent)"
    assert display_value("short") == "short"
    long_value = display_value("x" * 500, limit=100)
    assert len(long_value) == 100
    assert long_value.endswith("…")
    assert display_value({"value": "Tier 2"}) == "Tier 2"
    assert display_value([{"name": "a"}, {"name": "b"}]) == "[a, b]"
