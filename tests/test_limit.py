"""Tests for --limit / BETELJIRA_LIMIT (guarded applies)."""

import json
import xml.etree.ElementTree as ET

from click.testing import CliRunner

from beteljira.cli import main
from beteljira.collector import collect_tests, flatten_tests
from beteljira.junit import JUnitOutcome
from beteljira.profile import load_builtin_profile
from beteljira.testcases import upsert_cases
from beteljira.testresults import ResultItem, RunContext, upsert_results
from tests.test_collector import write_module
from tests.test_upsert import FakeJira

LIMIT_MODULE = '''
def test_alpha():
    """
    :id: bbbbbbbb-1111-4111-8111-bbbbbbbb0001
    :title: Alpha title
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True


def test_beta():
    """
    :id: bbbbbbbb-2222-4222-8222-bbbbbbbb0002
    :title: Beta title
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True


def test_gamma():
    """
    :id: bbbbbbbb-3333-4333-8333-bbbbbbbb0003
    :title: Gamma title
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
'''


def collect(tmp_path, content=LIMIT_MODULE):
    write_module(tmp_path, "test_limit_sample.py", content)
    return flatten_tests(collect_tests(str(tmp_path)))


def by_name(tests):
    return {test.name: test for test in tests}


# ---------------------------------------------------------------- test-case


def test_limit_caps_creates_applied_in_collection_order(tmp_path):
    profile = load_builtin_profile("basic")
    profile.project = "ST"
    tests = collect(tmp_path)
    assert [t.name for t in tests] == ["test_alpha", "test_beta", "test_gamma"]
    client = FakeJira()
    report = upsert_cases(client, tests, profile, dry_run=False, limit=2)
    assert not report.failed
    assert [test.name for test, _key in report.created] == ["test_alpha", "test_beta"]
    assert [(test.name, reason) for test, reason in report.skipped] == [
        ("test_gamma", "skipped (limit)")
    ]
    assert report.limit == 2
    assert report.limit_applied == 2
    assert report.limit_eligible == 3
    assert len(client.created_keys) == 2


def test_limit_counts_updates_and_creates_together(tmp_path):
    profile = load_builtin_profile("basic")
    profile.project = "ST"
    tests = collect(tmp_path)
    named = by_name(tests)
    client = FakeJira()
    # Seed an existing case for test_alpha whose stored summary differs from
    # the docstring-built payload → an in-scope diff → an update.
    stored_key = client.create_issue(
        {
            "project": {"key": "ST"},
            "issuetype": {"name": "Task"},
            "summary": "stale stored summary",
            "labels": [f"tc-{named['test_alpha'].fields['id']}"],
        }
    )
    client.created_keys.clear()
    report = upsert_cases(client, tests, profile, dry_run=False, limit=2)
    assert not report.failed
    # Budget consumed in collection order: update first, then one create.
    assert [test.name for test, _key in report.updated] == ["test_alpha"]
    assert report.updated[0][1] == stored_key
    assert [test.name for test, _key in report.created] == ["test_beta"]
    assert [(test.name, reason) for test, reason in report.skipped] == [
        ("test_gamma", "skipped (limit)")
    ]
    assert report.limit_applied == 2
    assert report.limit_eligible == 3


def test_limit_failed_write_consumes_a_slot(tmp_path, monkeypatch):
    profile = load_builtin_profile("basic")
    profile.project = "ST"
    tests = collect(tmp_path)
    client = FakeJira()
    original_create = client.create_issue
    calls = []

    def boom(fields):
        calls.append(fields)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return original_create(fields)

    monkeypatch.setattr(client, "create_issue", boom)
    report = upsert_cases(client, tests, profile, dry_run=False, limit=1)
    assert [test.name for test, _error in report.failed] == ["test_alpha"]
    assert [(test.name, reason) for test, reason in report.skipped] == [
        ("test_beta", "skipped (limit)"),
        ("test_gamma", "skipped (limit)"),
    ]
    # The failed attempt consumed the only slot; the rest were not attempted.
    assert len(calls) == 1
    assert report.limit_applied == 1
    assert report.limit_eligible == 3
    assert not report.ok


def test_limit_zero_and_none_disable_the_limit(tmp_path):
    profile = load_builtin_profile("basic")
    profile.project = "ST"
    for limit in (None, 0):
        tests = collect(tmp_path)
        client = FakeJira()
        report = upsert_cases(client, tests, profile, dry_run=False, limit=limit)
        assert not report.failed
        assert len(report.created) == 3
        assert report.skipped == []
        assert report.limit is None


def test_limit_ignored_in_dry_run(tmp_path):
    profile = load_builtin_profile("basic")
    profile.project = "ST"
    tests = collect(tmp_path)
    client = FakeJira()
    report = upsert_cases(client, tests, profile, dry_run=True, limit=1)
    assert not report.failed
    assert len(report.created) == 3
    assert report.skipped == []
    assert report.limit_applied == 0
    assert report.limit_eligible == 0


def test_limit_still_resolves_every_test(tmp_path):
    """The limit scopes writes only: resolve/lookup still covers all tests."""
    profile = load_builtin_profile("basic")
    profile.project = "ST"
    tests = collect(tmp_path)
    client = FakeJira()
    upsert_cases(client, tests, profile, dry_run=False, limit=1)
    # One lookup per test (all three), even though only one write happened.
    assert len(client.search_queries) == 3


# ---------------------------------------------------------------- test-run


def _passing_outcomes(tests, parameters=None):
    parameters = parameters or [None] * len(tests)
    outcomes = []
    for test, params in zip(tests, parameters, strict=True):
        outcomes.append(
            JUnitOutcome(
                classname=test.junit_id.rpartition(".")[0],
                name=test.name,
                base_id=test.junit_id,
                parameters=params,
                status="passed",
                message=None,
                time=0.001,
            )
        )
    return outcomes


def _make_items(client, tests, parent_key, statuses=None, parameters=None):
    items = []
    outcomes = _passing_outcomes(tests, parameters)
    for index, (test, outcome) in enumerate(zip(tests, outcomes, strict=True)):
        if statuses and statuses[index]:
            outcome.status = statuses[index]
        items.append(ResultItem(test=test, outcome=outcome, case_key=parent_key))
    return items


def _seed_parent_with_subtask(client, existing_fix_version="rhel-10.4"):
    parent_key = client.create_issue(
        {
            "project": {"key": "RHELTEST"},
            "issuetype": {"name": "Test Case"},
            "summary": "parent case",
        }
    )
    client.create_issue(
        {
            "project": {"key": "RHELTEST"},
            "issuetype": {"name": "Test Result"},
            "summary": "existing result",
            "parent": {"key": parent_key},
            "fixVersions": [{"name": existing_fix_version}],
        }
    )
    return parent_key


def test_run_limit_caps_creates_and_updates_together(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect(tmp_path)
    client = FakeJira()
    parent_key = _seed_parent_with_subtask(client, existing_fix_version="rhel-10.4")
    run = RunContext(fix_version="rhel-10.4", architecture="")
    # beta/gamma carry a parameter discriminator so they do NOT re-match the
    # seeded (parameterless) subtask and land on the create path.
    items = _make_items(client, tests, parent_key, parameters=[None, "2", "3"])
    report = upsert_results(client, items, profile, run, dry_run=False, limit=2)
    assert not report.failed
    # First item matches the seeded subtask → update; second creates; the
    # budget is shared between creates and updates.
    assert [test.name for test, _key in report.updated] == ["test_alpha"]
    assert [test.name for test, _key in report.created] == ["test_beta"]
    assert [(test.name, reason) for test, reason in report.skipped] == [
        ("test_gamma", "skipped (limit)")
    ]
    assert report.limit_applied == 2
    assert report.limit_eligible == 3


def test_run_limit_failed_write_consumes_a_slot(tmp_path, monkeypatch):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect(tmp_path)
    client = FakeJira()
    parent_key = _seed_parent_with_subtask(client, existing_fix_version="rhel-9.0")
    run = RunContext(fix_version="rhel-10.4", architecture="")
    items = _make_items(client, tests, parent_key)
    original_create = client.create_issue
    calls = []

    def boom(fields):
        calls.append(fields)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return original_create(fields)

    monkeypatch.setattr(client, "create_issue", boom)
    report = upsert_results(client, items, profile, run, dry_run=False, limit=1)
    assert [test.name for test, _error in report.failed] == ["test_alpha"]
    assert [(test.name, reason) for test, reason in report.skipped] == [
        ("test_beta", "skipped (limit)"),
        ("test_gamma", "skipped (limit)"),
    ]
    assert report.limit_applied == 1
    assert report.limit_eligible == 3


def test_run_limit_skipped_and_unmatched_are_not_eligible(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect(tmp_path)
    client = FakeJira()
    parent_key = _seed_parent_with_subtask(client, existing_fix_version="rhel-9.0")
    run = RunContext(fix_version="rhel-10.4", architecture="")
    items = _make_items(client, tests, parent_key, statuses=["skipped", None, None])
    items[1].case_key = None  # no matching Test Case → not eligible
    report = upsert_results(client, items, profile, run, dry_run=False, limit=1)
    reasons = {test.name: reason for test, reason in report.skipped}
    assert reasons["test_alpha"] == "skipped tests do not produce results"
    assert reasons["test_beta"] == "no matching Test Case found"
    assert "test_gamma" not in reasons  # it was applied within the limit
    assert report.limit_eligible == 1  # only test_gamma
    assert report.limit_applied == 1
    assert [test.name for test, _key in report.created] == ["test_gamma"]


# ---------------------------------------------------------------- CLI


def test_cli_limit_negative_value_rejected(tmp_path):
    write_module(tmp_path, "test_limit_sample.py", LIMIT_MODULE)
    runner = CliRunner()
    result = runner.invoke(main, ["test-case", str(tmp_path), "--limit", "-1"])
    assert result.exit_code != 0
    assert "--limit" in result.output


def test_cli_limit_env_var_rejected_negative(tmp_path):
    write_module(tmp_path, "test_limit_sample.py", LIMIT_MODULE)
    runner = CliRunner()
    result = runner.invoke(
        main, ["test-case", str(tmp_path)], env={"BETELJIRA_LIMIT": "-3"}
    )
    assert result.exit_code != 0
    assert "--limit" in result.output


def test_cli_limit_env_var_applies(monkeypatch, tmp_path):
    write_module(tmp_path, "test_limit_sample.py", LIMIT_MODULE)
    client = FakeJira()
    monkeypatch.setattr("beteljira.cli._client_or_die", lambda *a, **k: client)
    runner = CliRunner()
    result = runner.invoke(
        main,
        ["test-case", str(tmp_path), "--profile", "basic", "--execute"],
        env={"BETELJIRA_LIMIT": "1"},
    )
    assert result.exit_code == 0
    assert "limited: applied 1 of 3 eligible" in result.output
    assert len(client.created_keys) == 1
    assert "skipped (limit)" in result.output


def test_cli_limit_dry_run_prints_planned_limit(monkeypatch, tmp_path):
    write_module(tmp_path, "test_limit_sample.py", LIMIT_MODULE)
    monkeypatch.setattr("beteljira.cli._try_client", lambda *a, **k: None)
    runner = CliRunner()
    result = runner.invoke(
        main, ["test-case", str(tmp_path), "--profile", "basic", "--limit", "2"]
    )
    assert result.exit_code == 0
    assert "limit: 2 planned" in result.output
    assert result.output.count("WOULD CREATE") == 3  # dry-run shape unchanged
    assert "limited:" not in result.output


def test_cli_limit_json_dry_run_stays_valid_json(monkeypatch, tmp_path):
    write_module(tmp_path, "test_limit_sample.py", LIMIT_MODULE)
    monkeypatch.setattr("beteljira.cli._try_client", lambda *a, **k: None)
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "basic",
            "--limit",
            "2",
            "--format",
            "json",
        ],
    )
    assert result.exit_code == 0
    payloads = json.loads(result.stdout)
    assert isinstance(payloads, list) and len(payloads) == 3
    assert "limit: 2 planned" in result.stderr


def test_cli_test_run_execute_prints_limited_line(monkeypatch, tmp_path):
    test_module = tmp_path / "test_sample.py"
    test_module.write_text(LIMIT_MODULE)
    suite = tmp_path / "junit.xml"
    root = ET.Element("testsuite", name="suite")
    classname = str(test_module).replace("/", ".").removesuffix(".py")
    for name in ("test_alpha", "test_beta", "test_gamma"):
        ET.SubElement(root, "testcase", classname=classname, name=name, time="0.001")
    ET.ElementTree(root).write(suite)

    client = FakeJira()
    # Seed Test Cases so results are eligible (rheltest lookup: customfield_10591).
    for doc_id in (
        "bbbbbbbb-1111-4111-8111-bbbbbbbb0001",
        "bbbbbbbb-2222-4222-8222-bbbbbbbb0002",
        "bbbbbbbb-3333-4333-8333-bbbbbbbb0003",
    ):
        client.create_issue(
            {
                "project": {"key": "RHELTEST"},
                "issuetype": {"name": "Test Case"},
                "summary": f"case {doc_id}",
                "customfield_10591": doc_id,
            }
        )
    monkeypatch.setattr("beteljira.cli._client_or_die", lambda *a, **k: client)
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "test-run",
            str(suite),
            str(tmp_path),
            "--profile",
            "rheltest",
            "--execute",
            "--limit",
            "1",
        ],
    )
    assert result.exit_code == 0
    assert "limited: applied 1 of 3 eligible" in result.output


def test_cli_test_run_dry_run_prints_planned_limit(tmp_path):
    test_module = tmp_path / "test_sample.py"
    test_module.write_text(LIMIT_MODULE)
    suite = tmp_path / "junit.xml"
    root = ET.Element("testsuite", name="suite")
    classname = str(test_module).replace("/", ".").removesuffix(".py")
    ET.SubElement(
        root, "testcase", classname=classname, name="test_alpha", time="0.001"
    )
    ET.ElementTree(root).write(suite)

    runner = CliRunner()
    result = runner.invoke(
        main,
        ["test-run", str(suite), str(tmp_path), "--limit", "1"],
    )
    assert result.exit_code == 0
    assert "limit: 1 planned" in result.output
