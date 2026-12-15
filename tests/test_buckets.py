"""Field-bucket update scoping: union labels, write-once external URL,
update_fields intersection, hidden-diff honesty, and CLI overrides."""

import logging

import pytest

from beteljira.buckets import (
    NOTE_WRITE_ONCE,
    bucket_for,
    evaluate_update,
    union_labels,
    unknown_update_fields,
    warn_unknown_update_fields,
)
from beteljira.cli import _live_resolve_report, _parse_update_fields
from beteljira.collector import collect_tests, flatten_tests
from beteljira.profile import ProfileError, load_builtin_profile, load_profile
from beteljira.testcases import build_case_payload, upsert_cases
from tests.conftest import DOCSTRING_MODULE
from tests.test_collector import write_module
from tests.test_upsert import FakeJira

FMT = "x/{path}#{lineno}"


def collect_all(tmp_path, content=DOCSTRING_MODULE):
    write_module(tmp_path, "test_sample.py", content)
    collected = collect_tests(str(tmp_path))
    return flatten_tests(collected)


def by_name(tests, name="test_with_docstring"):
    return next(t for t in tests if t.name == name)


def make_case(tmp_path, capsys=None, profile=None):
    """Create one case via FakeJira; return (client, profile, tests, key)."""
    profile = profile or load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    report = upsert_cases(
        client, [by_name(tests)], profile, dry_run=False, automation_script_format=FMT
    )
    assert not report.failed
    return client, profile, tests, report.created[0][1]


def _stored(client, key):
    return client.issues[key]["fields"]


def _put_fields(client, index=0):
    return client.update_calls[index][1]


# ------------------------------------------------------------- union labels


def test_union_labels_keeps_stored_and_appends_new_built():
    assert union_labels(["Automated"], ["Positive", "Automated"]) == [
        "Positive",
        "Automated",
    ]
    assert union_labels(["Automated", "Smoke"], ["Positive"]) == [
        "Positive",
        "Automated",
        "Smoke",
    ]
    assert union_labels([], ["Positive"]) == ["Positive"]
    assert union_labels(["Automated"], None) == ["Automated"]


def test_labels_never_dropped_on_update(tmp_path):
    client, profile, tests, key = make_case(tmp_path)
    assert _stored(client, key)["labels"] == ["Automated"]
    # Simulate the Polarion-era imported label the docstring knows nothing of.
    _stored(client, key)["labels"] = ["Automated", "Positive"]
    client.update_calls.clear()

    report = upsert_cases(
        client, [by_name(tests)], profile, dry_run=False, automation_script_format=FMT
    )
    assert (
        client.update_calls == []
    )  # union(built, stored) == stored → nothing to write
    assert report.skipped  # union absorbs the would-be label drop


def test_labels_union_in_update_fields_adds_without_dropping(tmp_path):
    client, profile, tests, key = make_case(tmp_path)
    _stored(client, key)["labels"] = ["Automated", "Positive"]
    client.update_calls.clear()

    smoke = DOCSTRING_MODULE.replace(
        ":caseautomation: Automated\n", ":caseautomation: Automated, Smoke\n"
    )
    tests = collect_all(tmp_path, smoke)  # rewrites the module, same ids
    report = upsert_cases(
        client,
        [by_name(tests)],
        profile,
        dry_run=False,
        automation_script_format=FMT,
        update_fields=["labels"],
    )
    assert not report.failed
    assert len(client.update_calls) == 1
    labels = _put_fields(client)["labels"]
    assert set(labels) == {"Automated", "Positive", "Smoke"}


def test_labels_add_stays_out_of_scope_by_default(tmp_path):
    client, profile, tests, key = make_case(tmp_path)
    _stored(client, key)["labels"] = ["Automated", "Positive"]
    client.update_calls.clear()

    smoke = DOCSTRING_MODULE.replace(
        ":caseautomation: Automated\n", ":caseautomation: Automated, Smoke\n"
    )
    tests = collect_all(tmp_path, smoke)
    report = upsert_cases(
        client, [by_name(tests)], profile, dry_run=False, automation_script_format=FMT
    )
    # rheltest default update_fields=[customfield_10933]: labels not written.
    assert client.update_calls == []
    assert report.skipped or report.updated == []


# ---------------------------------------------------- write-once cf[10766]


def test_external_url_filled_on_create(tmp_path):
    module = DOCSTRING_MODULE.replace(
        ":title: A test with docstrings\n",
        ":title: A test with docstrings\n"
        ":reference: https://issues.redhat.com/browse/CCT-123\n",
    )
    tests = collect_all(tmp_path, module)
    profile = load_builtin_profile("rheltest")
    payload = build_case_payload(by_name(tests), profile, automation_script_format=FMT)
    assert payload["customfield_10766"] == "https://issues.redhat.com/browse/CCT-123"


def test_external_url_preserved_on_update_even_if_different_reference(tmp_path):
    module = DOCSTRING_MODULE.replace(
        ":title: A test with docstrings\n",
        ":title: A test with docstrings\n"
        ":reference: https://issues.redhat.com/browse/CCT-123\n",
    )
    tests = collect_all(tmp_path, module)
    client = FakeJira()
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    report = upsert_cases(
        client,
        [by_name(tests)],
        profile,
        dry_run=False,
        automation_script_format=FMT,
    )
    key = report.created[0][1]
    _stored(client, key)["customfield_10766"] = "https://polarion.example/RHSS-291640"
    client.update_calls.clear()

    report = upsert_cases(
        client,
        [by_name(tests)],
        profile,
        dry_run=False,
        automation_script_format=FMT,
        update_fields=["customfield_10933", "customfield_10766"],
    )
    # Even explicitly listed in update_fields the field is never written.
    for _key, fields in client.update_calls:
        assert "customfield_10766" not in fields


def test_external_url_write_once_even_when_stored_empty(tmp_path):
    module = DOCSTRING_MODULE.replace(
        ":title: A test with docstrings\n",
        ":title: A test with docstrings\n"
        ":reference: https://issues.redhat.com/browse/CCT-123\n",
    )
    tests = collect_all(tmp_path, module)
    client = FakeJira()
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    report = upsert_cases(
        client,
        [by_name(tests)],
        profile,
        dry_run=False,
        automation_script_format=FMT,
    )
    key = report.created[0][1]
    _stored(client, key)["customfield_10766"] = ""  # stored empty
    client.update_calls.clear()

    upsert_cases(
        client,
        [by_name(tests)],
        profile,
        dry_run=False,
        automation_script_format=FMT,
        update_fields=["customfield_10766"],
    )
    # Doctrine: fill from docstring ONLY on create — never on update.
    for _key, fields in client.update_calls:
        assert "customfield_10766" not in fields


# ---------------------------------------------------- update_fields scoping


def test_default_rheltest_update_touches_only_automation_url(tmp_path):
    client, profile, tests, key = make_case(tmp_path)
    stored = _stored(client, key)
    stored["summary"] = "drifted summary"
    stored["customfield_11499"] = {"value": "3"}  # Tier drift
    stored["customfield_10933"] = "https://stale-url"
    client.update_calls.clear()

    report = upsert_cases(
        client, [by_name(tests)], profile, dry_run=False, automation_script_format=FMT
    )
    assert len(client.update_calls) == 1
    assert set(_put_fields(client)) == {"customfield_10933"}
    assert report.updated


def test_update_fields_empty_list_disables_case_updates(tmp_path):
    client, profile, tests, key = make_case(tmp_path)
    _stored(client, key)["customfield_10933"] = "https://stale-url"
    client.update_calls.clear()

    report = upsert_cases(
        client,
        [by_name(tests)],
        profile,
        dry_run=False,
        automation_script_format=FMT,
        update_fields=[],
    )
    assert client.update_calls == []
    assert not report.updated
    assert any("no in-scope fields differ" in reason for _t, reason in report.skipped)


def test_update_fields_intersection_and_unknown_names(tmp_path, caplog):
    client, profile, tests, key = make_case(tmp_path)
    stored = _stored(client, key)
    stored["summary"] = "drifted summary"
    stored["customfield_10933"] = "https://stale-url"
    client.update_calls.clear()

    with caplog.at_level(logging.WARNING, logger="beteljira.buckets"):
        upsert_cases(
            client,
            [by_name(tests)],
            profile,
            dry_run=False,
            automation_script_format=FMT,
            update_fields=["customfield_10933", "bogus_field_123"],
        )
    assert set(_put_fields(client)) == {"customfield_10933"}
    assert any("bogus_field_123" in r.message for r in caplog.records)


def test_unknown_update_fields_helper():
    profile = load_builtin_profile("rheltest")
    assert unknown_update_fields(["customfield_10933", "nope"], profile) == ["nope"]
    assert unknown_update_fields(None, profile) == []
    with_profile_unknown = unknown_update_fields(["labels", "summary"], profile)
    assert with_profile_unknown == []


def test_warn_unknown_update_fields_dedupes(caplog):
    profile = load_builtin_profile("rheltest")
    with caplog.at_level(logging.WARNING, logger="beteljira.buckets"):
        warn_unknown_update_fields(["bogus_aaa"], profile)
        warn_unknown_update_fields(["bogus_aaa"], profile)
    matches = [r for r in caplog.records if "bogus_aaa" in r.message]
    assert len(matches) == 1


def test_profile_update_fields_parsing():
    assert load_builtin_profile("rheltest").case_update_fields == ["customfield_10933"]


def test_profile_update_fields_rejects_non_list(tmp_path):
    toml = tmp_path / "bad.toml"
    toml.write_text(
        '[project]\nkey = "ST"\ntest_case = "Task"\ntest_result = "Sub-task"\n'
        '[case]\nupdate_fields = "customfield_10933"\n'
    )
    with pytest.raises(ProfileError, match="update_fields"):
        load_profile(str(toml))


def test_profile_update_fields_rejects_non_string_entry(tmp_path):
    toml = tmp_path / "bad.toml"
    toml.write_text(
        '[project]\nkey = "ST"\ntest_case = "Task"\ntest_result = "Sub-task"\n'
        "[case]\nupdate_fields = [1]\n"
    )
    with pytest.raises(ProfileError, match="update_fields"):
        load_profile(str(toml))


def test_profile_update_fields_empty_list_is_valid(tmp_path):
    toml = tmp_path / "ok.toml"
    toml.write_text(
        '[project]\nkey = "ST"\ntest_case = "Task"\ntest_result = "Sub-task"\n'
        "[case]\nupdate_fields = []\n"
    )
    assert load_profile(str(toml)).case_update_fields == []


def test_basic_profile_without_update_fields_is_unrestricted(tmp_path):
    """Profiles without the key behave as before: changed fields are written."""
    profile = load_builtin_profile("basic")
    profile.project = "ST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    first = upsert_cases(client, [by_name(tests)], profile, dry_run=False)
    key = first.created[0][1]
    client.issues[key]["fields"]["summary"] = "drifted summary"
    client.update_calls.clear()
    upsert_cases(client, [by_name(tests)], profile, dry_run=False)
    assert set(_put_fields(client)) == {"summary"}


# ------------------------------------------------------- printout honesty


def _seed_stored(tmp_path):
    module = DOCSTRING_MODULE.replace(
        ":title: A test with docstrings\n",
        ":title: A test with docstrings\n"
        ":reference: https://issues.redhat.com/browse/CCT-123\n",
    )
    write_module(tmp_path, "test_sample.py", module)
    collected = collect_tests(str(tmp_path))
    tests = flatten_tests(collected)
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    client = FakeJira()
    report = upsert_cases(
        client, [by_name(tests)], profile, dry_run=False, automation_script_format=FMT
    )
    key = report.created[0][1]
    stored = _stored(client, key)
    stored["customfield_10933"] = "https://stale-url"
    stored["summary"] = "drifted summary"
    stored["labels"] = ["Automated", "Positive"]
    stored["customfield_10766"] = "https://polarion.example/RHSS-291640"
    stored["customfield_11498"] = {"type": "doc", "version": 1, "content": []}
    client.update_calls.clear()
    return client, profile, tests, key


def test_default_output_shows_only_in_scope_plus_hidden_count(tmp_path, capsys):
    client, profile, tests, key = _seed_stored(tmp_path)
    _live_resolve_report(
        client, [by_name(tests)], profile, FMT, None, "text", update_fields=None
    )
    out = capsys.readouterr().out
    assert f"UPDATE {key}" in out
    assert "customfield_10933: https://stale-url → " in out
    assert "summary: " not in out
    assert "labels:" not in out
    assert "customfield_11498:" not in out
    # cf[10766] differs (docstring :reference: vs Polarion) → write-once note
    assert "customfield_10766: " in out
    assert NOTE_WRITE_ONCE in out
    # steps + summary out of scope (2) + labels union drop absorbed (1) = 3;
    # cf[10766] is guarded and printed individually, so NOT counted as hidden.
    assert "hidden diffs (out of scope): 3 fields preserved" in out
    assert client.update_calls == []


def test_show_all_diffs_prints_buckets_and_dispositions(tmp_path, capsys):
    client, profile, tests, key = _seed_stored(tmp_path)

    _live_resolve_report(
        client,
        [by_name(tests)],
        profile,
        FMT,
        None,
        "text",
        update_fields=None,
        show_all_diffs=True,
    )
    out = capsys.readouterr().out
    assert "[A] in scope" in out
    assert "[C] preserved (out of scope)" in out
    assert "[B] preserved (union: never drop stored)" in out
    assert "[B] preserved (write-once)" in out
    assert "hidden diffs (out of scope)" not in out
    assert client.update_calls == []


def test_parse_update_fields_flag():
    assert _parse_update_fields(None) is None
    assert _parse_update_fields("") == []
    assert _parse_update_fields("  ") == []
    assert _parse_update_fields("customfield_10933") == ["customfield_10933"]
    assert _parse_update_fields("a, b ,c") == ["a", "b", "c"]


def test_bucket_for_assignment():
    profile = load_builtin_profile("rheltest")
    assert bucket_for("customfield_10933", profile) == "A"
    assert bucket_for("customfield_10766", profile) == "B"
    assert bucket_for("labels", profile) == "B"
    assert bucket_for("summary", profile) == "C"
    assert bucket_for("customfield_11499", profile) == "C"


def test_evaluate_update_write_fields_use_union_labels(tmp_path):
    client, profile, tests, key = make_case(tmp_path)
    stored = _stored(client, key)
    stored["labels"] = ["Automated", "Positive"]
    smoke = DOCSTRING_MODULE.replace(
        ":caseautomation: Automated\n", ":caseautomation: Automated, Smoke\n"
    )
    tests = collect_all(tmp_path, smoke)
    fields = build_case_payload(by_name(tests), profile, automation_script_format=FMT)
    plan = evaluate_update(
        profile, fields, stored, update_fields=["labels", "customfield_10933"]
    )
    assert plan.write_fields["labels"] == ["Automated", "Positive", "Smoke"]
