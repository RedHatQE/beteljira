from beteljira.parser import pair_steps, parse_docstring, parse_markers


def test_parse_simple_fields():
    fields = parse_docstring(":id: abc-123\n:title: Simple test\n:tags: Tier 1\n")
    assert fields["id"] == "abc-123"
    assert fields["title"] == "Simple test"
    assert fields["tags"] == "Tier 1"


def test_parse_field_with_continuation():
    fields = parse_docstring(
        ":description:\n    This is the first line\n    and the second.\n"
    )
    assert fields["description"] == "This is the first line and the second."


def test_parse_numbered_list():
    fields = parse_docstring(":steps:\n    1. Do this\n    2. Then do that\n")
    assert fields["steps"] == ["Do this", "Then do that"]


def test_parse_list_with_continuation_lines():
    fields = parse_docstring(
        ":steps:\n"
        "    1. Do this thing,\n"
        "       with a continuation\n"
        "    2. Then do that\n"
    )
    assert fields["steps"] == ["Do this thing, with a continuation", "Then do that"]


def test_parse_inline_markup_stripped():
    fields = parse_docstring(":title: Run ``rhc`` command on *purpose* ``now``\n")
    assert fields["title"] == "Run rhc command on purpose now"


def test_parse_empty_field():
    fields = parse_docstring(":tags:\n")
    assert fields["tags"] == ""


def test_parse_duplicate_field_last_wins():
    fields = parse_docstring(":id: first\n:id: second\n")
    assert fields["id"] == "second"


def test_parse_module_merge_order():
    fields = parse_docstring(":id: module-id\n:title: module title\n")
    assert fields == {"id": "module-id", "title": "module title"}


def test_parse_list_expectedresults():
    fields = parse_docstring(
        ":expectedresults:\n    1. Result one\n    2. Result two\n"
    )
    assert fields["expectedresults"] == ["Result one", "Result two"]


def test_pair_steps_matching_lists():
    pairs = pair_steps(["a", "b"], ["A", "B"])
    assert pairs == [("a", "A"), ("b", "B")]


def test_pair_steps_mismatch_returns_single_pair():
    pairs = pair_steps(["a", "b", "c"], ["A"])
    assert pairs == [("a\nb\nc", "A")]


def test_pair_steps_plain_text():
    pairs = pair_steps("do stuff", "stuff happens")
    assert pairs == [("do stuff", "stuff happens")]


def test_parse_markers_basic():
    assert (
        parse_markers([["pytest.mark.tier1", 'pytest.mark.parametrize("x", [1])']])
        == "tier1, parametrize"
    )


def test_parse_markers_empty():
    assert parse_markers([[], []]) == ""


def test_truncate_summary_under_limit():
    from beteljira.fields import truncate_summary

    assert truncate_summary("short") == "short"


def test_truncate_summary_over_limit_ellipsis():
    from beteljira.fields import truncate_summary

    text = "x" * 300
    result = truncate_summary(text)
    assert len(result) == 255
    assert result.endswith("…")
