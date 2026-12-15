"""Case Test Steps ADF, AssignedTeam aliases, and live resolve+diff."""

import json
import logging

import pytest

from beteljira.cli import _live_resolve_report
from beteljira.collector import collect_tests, flatten_tests
from beteljira.parser import pair_steps
from beteljira.profile import ProfileError, load_builtin_profile, load_profile
from beteljira.testcases import (
    apply_assigned_team_alias,
    build_case_payload,
    steps_adf_document,
)
from tests.conftest import DOCSTRING_MODULE
from tests.test_collector import write_module
from tests.test_upsert import FakeJira


def collect_all(tmp_path, content=DOCSTRING_MODULE):
    write_module(tmp_path, "test_sample.py", content)
    collected = collect_tests(str(tmp_path))
    return flatten_tests(collected)


def by_name(tests, name):
    return next(t for t in tests if t.name == name)


# ---------------------------------------------------------------- steps ADF


def test_steps_adf_document_shape():
    pairs = [("step one", "result one"), ("step two", "result two")]
    doc = steps_adf_document(pairs)
    assert doc["type"] == "doc"
    assert doc["version"] == 1
    table = doc["content"][0]
    assert table["type"] == "table"
    header_row = table["content"][0]
    assert [c["attrs"] == {} for c in header_row["content"]]
    cells = [c for row in table["content"][1:] for c in row["content"]]
    texts = [c["content"][0]["content"][0].get("text") for c in cells]
    assert "step one" in texts and "result two" in texts


def test_steps_adf_multiline_uses_hardbreaks():
    pairs = [("1. first\n2. second", "expected\nwith lines")]
    doc = steps_adf_document(pairs)
    raw = json.dumps(doc)
    assert "hardBreak" in raw
    json.dumps(doc)  # payload must serialize cleanly


def test_rheltest_profile_writes_steps_as_adf(tmp_path):
    profile = load_builtin_profile("rheltest")
    tests = collect_all(tmp_path)
    payload = build_case_payload(by_name(tests, "test_with_docstring"), profile)
    steps = payload["customfield_11498"]
    assert isinstance(steps, dict) and steps["type"] == "doc"
    json.dumps(payload)


def test_wiki_steps_format_keeps_legacy_string(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.case_test_steps_format = "wiki"
    tests = collect_all(tmp_path)
    payload = build_case_payload(by_name(tests, "test_with_docstring"), profile)
    assert isinstance(payload["customfield_11498"], str)
    assert "| 1 | Do the first thing |" in payload["customfield_11498"]


def test_text_steps_format_unchanged(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.case_test_steps_format = "text"
    tests = collect_all(tmp_path)
    payload = build_case_payload(by_name(tests, "test_with_docstring"), profile)
    assert payload["customfield_11498"].startswith("1. Do the first thing")


def test_invalid_steps_format_rejected(tmp_path):
    profile_toml = tmp_path / "bad.toml"
    profile_toml.write_text(
        '[project]\nkey = "ST"\ntest_case = "Task"\ntest_result = "Sub-task"\n'
        '[case]\ntest_steps_format = "docx"\n'
    )
    with pytest.raises(ProfileError, match="test_steps_format"):
        load_profile(str(profile_toml))


def test_pair_steps_sentinel():
    # sanity: equal-length lists zip in order
    assert pair_steps(["a", "b"], ["x", "y"]) == [("a", "x"), ("b", "y")]


# ------------------------------------------------------------ team aliases


def test_alias_exact_match_applied():
    aliases = {"rhel-sst-csi-client-tools": "subs-client-tools-null"}
    assert apply_assigned_team_alias("rhel-sst-csi-client-tools", aliases) == (
        "subs-client-tools-null",
        "applied",
    )


def test_alias_case_insensitive_match():
    aliases = {"rhel-sst-csi-client-tools": "subs-client-tools-null"}
    assert apply_assigned_team_alias(" RHEL-SST-CSI-Client-Tools ", aliases) == (
        "subs-client-tools-null",
        "applied",
    )


def test_alias_unknown_value_passes_verbatim():
    aliases = {"rhel-sst-csi-client-tools": "subs-client-tools-null"}
    assert apply_assigned_team_alias("some-other-team", aliases) == (
        "some-other-team",
        "unknown",
    )


def test_alias_not_configured_passes_verbatim():
    assert apply_assigned_team_alias("any-team", {}) == ("any-team", None)


def test_rheltest_profile_aliases_subsystemteam(tmp_path, caplog):
    from beteljira import testcases as tc

    tc._alias_notes_logged.clear()
    profile = load_builtin_profile("rheltest")
    assert profile.case_assigned_team_aliases == {
        "rhel-sst-csi-client-tools": "subs-client-tools-null"
    }
    module = DOCSTRING_MODULE.replace("my-team", "rhel-sst-csi-client-tools")
    tests = collect_all(tmp_path, module)
    with caplog.at_level(logging.WARNING, logger="beteljira.testcases"):
        payload = build_case_payload(by_name(tests, "test_with_docstring"), profile)
    assert payload["customfield_10606"] == {"value": "subs-client-tools-null"}
    assert any("assigned_team alias applied" in r.message for r in caplog.records)


def test_rheltest_profile_unknown_team_verbatim_with_warning(tmp_path, caplog):
    from beteljira import testcases as tc

    tc._alias_notes_logged.clear()
    profile = load_builtin_profile("rheltest")
    module = DOCSTRING_MODULE.replace("my-team", "no-such-team")
    tests = collect_all(tmp_path, module)
    with caplog.at_level(logging.WARNING, logger="beteljira.testcases"):
        payload = build_case_payload(by_name(tests, "test_with_docstring"), profile)
    assert payload["customfield_10606"] == {"value": "no-such-team"}
    assert any(
        "not in [case].assigned_team_aliases" in r.message for r in caplog.records
    )


def test_profile_rejects_non_table_alias_map(tmp_path):
    profile_toml = tmp_path / "bad.toml"
    profile_toml.write_text(
        '[project]\nkey = "ST"\ntest_case = "Task"\ntest_result = "Sub-task"\n'
        '[case]\nassigned_team_aliases = ["not", "a", "table"]\n'
    )
    with pytest.raises(ProfileError, match="assigned_team_aliases"):
        load_profile(str(profile_toml))


def test_profile_rejects_non_string_alias_values(tmp_path):
    profile_toml = tmp_path / "bad.toml"
    profile_toml.write_text(
        '[project]\nkey = "ST"\ntest_case = "Task"\ntest_result = "Sub-task"\n'
        "[case]\nassigned_team_aliases = { a = 1 }\n"
    )
    with pytest.raises(ProfileError, match="assigned_team_aliases"):
        load_profile(str(profile_toml))


# ------------------------------------------------------- live resolve+diff


def test_live_resolve_reports_create_update_skip(tmp_path, capsys):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    # Pre-create one case exactly as beteljira would (so it resolves and matches).
    from beteljira.testcases import upsert_cases

    upsert_cases(client, tests[:1], profile, dry_run=False)
    client.update_calls.clear()

    report = _live_resolve_report(client, tests, profile, None, None, "text")
    out = capsys.readouterr().out
    assert "CREATE" in out
    pre_created = 1
    assert len(report.updated) + len(report.skipped) == pre_created
    assert f"matched={pre_created}" in out
    assert client.update_calls == []  # read-only: nothing written


def test_case_fetch_fields_includes_issuetype():
    from beteljira.testcases import case_fetch_fields

    profile = load_builtin_profile("rheltest")
    fields = case_fetch_fields(profile)
    for required in (
        "summary",
        "description",
        "components",
        "labels",
        "issuetype",
        "customfield_11498",
        "customfield_11499",
        "customfield_10606",
        "customfield_10933",
        "customfield_10766",
        "customfield_10591",
    ):
        assert required in fields


def test_live_resolve_no_issuetype_diff_when_stored_matches(tmp_path, capsys):
    """Jira echoes the full issue-type object; compare is by id, so no diff."""
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    from beteljira.testcases import upsert_cases

    upsert_cases(client, tests[:1], profile, dry_run=False)
    client.update_calls.clear()
    key = next(iter(client.issues))
    client.issues[key]["fields"]["issuetype"] = {
        "self": "https://redhat.atlassian.net/rest/api/3/issuetype/10239",
        "id": "10239",
        "name": "Test Case",
        "subtask": False,
        "description": "A test case",
    }

    report = _live_resolve_report(client, tests[:1], profile, None, None, "text")
    out = capsys.readouterr().out
    assert "issuetype: " not in out  # no field-level diff line
    assert "SKIP" in out or report.updated == []


def test_live_resolve_prints_field_level_diff(tmp_path, capsys):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    from beteljira.testcases import upsert_cases

    upsert_cases(
        client,
        tests[:1],
        profile,
        dry_run=False,
        automation_script_format="x/{path}#{lineno}",
    )
    client.update_calls.clear()
    key = next(iter(client.issues))
    client.issues[key]["fields"]["customfield_10933"] = "https://stale-url"
    client.issues[key]["fields"]["summary"] = "drifted summary"

    report = _live_resolve_report(
        client, tests[:1], profile, "x/{path}#{lineno}", None, "text"
    )
    out = capsys.readouterr().out
    assert f"UPDATE {key}" in out
    assert "customfield_10933: https://stale-url → " in out
    # The summary drift is bucket C (out of scope): not shown, not written.
    assert "summary: " not in out
    assert "hidden diffs (out of scope): 1 fields preserved" in out
    assert client.update_calls == []
    assert report.updated and report.updated[0][1] == key
