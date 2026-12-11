"""Unit tests for the --junit scope selector (BETELJIRA_JUNIT)."""

import xml.etree.ElementTree as ET

from click.testing import CliRunner

from beteljira.cli import main
from beteljira.collector import collect_tests, flatten_tests
from beteljira.junit import correlate, filter_tests_by_junit, parse_junit
from tests.test_collector import write_module

MODULE = '''
"""Module docstring.

:casecomponent: my-component
"""

import pytest


def test_alpha():
    """
    :id: aaaaaa11-1111-4111-8111-111111111111
    :title: Alpha
    """
    assert True


def test_beta():
    """
    :id: bbbbbb22-2222-4222-8222-222222222222
    :title: Beta
    """
    assert True


@pytest.mark.parametrize("x", [1, 2])
def test_param(x):
    """
    :id: ccccccc3-3333-4333-8333-333333333333
    :title: Param
    """
    assert x
'''


def _write_junit(tmp_path, cases):
    suite = tmp_path / "junit.xml"
    root = ET.Element("testsuite", name="suite")
    for classname, name in cases:
        ET.SubElement(root, "testcase", classname=classname, name=name, time="0.001")
    ET.ElementTree(root).write(suite)
    return suite


def _collect(tmp_path):
    write_module(tmp_path, "test_sample.py", MODULE)
    collected = collect_tests(str(tmp_path))
    return flatten_tests(collected)


def test_filter_keeps_only_junit_members(tmp_path):
    tests = _collect(tmp_path)
    module_dotted = (
        str(tmp_path / "test_sample.py").replace("/", ".").removesuffix(".py")
    )
    suite = _write_junit(tmp_path, [(module_dotted, "test_alpha")])
    kept, filtered_out = filter_tests_by_junit(tests, suite)
    assert [t.name for t in kept] == ["test_alpha"]
    assert {t.name for t in filtered_out} == {"test_beta", "test_param"}


def test_filter_matches_parametrized_cases_by_base_id(tmp_path):
    tests = _collect(tmp_path)
    module_dotted = (
        str(tmp_path / "test_sample.py").replace("/", ".").removesuffix(".py")
    )
    # A parametrized jUnit entry shares its base_id across parameter sets.
    suite = _write_junit(
        tmp_path, [(module_dotted, "test_param[1]"), (module_dotted, "test_param[2]")]
    )
    kept, filtered_out = filter_tests_by_junit(tests, suite)
    assert [t.name for t in kept] == ["test_param"]
    assert len(filtered_out) == 2


def test_filter_semantics_identical_to_correlate(tmp_path):
    tests = _collect(tmp_path)
    module_dotted = (
        str(tmp_path / "test_sample.py").replace("/", ".").removesuffix(".py")
    )
    suite = _write_junit(
        tmp_path,
        [
            (module_dotted, "test_alpha"),
            (module_dotted, "test_param[1]"),
            ("other.mod", "test_gone"),
        ],
    )
    outcomes = parse_junit(suite)
    matched, _unmatched = correlate(outcomes, tests)
    kept, _filtered = filter_tests_by_junit(tests, suite)
    assert sorted(t.name for _, t in matched) == sorted(t.name for t in kept)


def test_filter_with_no_match_keeps_nothing(tmp_path):
    tests = _collect(tmp_path)
    suite = _write_junit(tmp_path, [("other.mod", "test_elsewhere")])
    kept, filtered_out = filter_tests_by_junit(tests, suite)
    assert kept == []
    assert len(filtered_out) == len(tests)


def test_cli_test_case_junit_filter(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("BETELJIRA_JUNIT", raising=False)
    monkeypatch.delenv("BETELJIRA_JIRA_URL", raising=False)
    write_module(tmp_path, "test_sample.py", MODULE)
    module_dotted = (
        str(tmp_path / "test_sample.py").replace("/", ".").removesuffix(".py")
    )
    suite = _write_junit(tmp_path, [(module_dotted, "test_alpha")])

    runner = CliRunner()
    result = runner.invoke(
        main,
        ["test-case", str(tmp_path), "--profile", "basic", "--junit", str(suite)],
    )
    assert result.exit_code == 0
    assert "kept 1 of 3 collected tests (2 filtered out)" in result.output
    assert "test_alpha" in result.output
    assert "test_beta" not in result.output


def test_cli_junit_flag_missing_file_errors(tmp_path, monkeypatch):
    monkeypatch.delenv("BETELJIRA_JUNIT", raising=False)
    runner = CliRunner()
    result = runner.invoke(
        main,
        ["test-case", str(tmp_path), "--junit", str(tmp_path / "nope.xml")],
    )
    assert result.exit_code != 0


def test_cli_test_run_junit_scope(tmp_path, monkeypatch):
    monkeypatch.delenv("BETELJIRA_JUNIT", raising=False)
    monkeypatch.delenv("BETELJIRA_JIRA_URL", raising=False)
    write_module(tmp_path, "test_sample.py", MODULE)
    module_dotted = (
        str(tmp_path / "test_sample.py").replace("/", ".").removesuffix(".py")
    )
    suite = _write_junit(tmp_path, [(module_dotted, "test_alpha")])

    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "test-run",
            str(suite),
            str(tmp_path),
            "--profile",
            "basic",
            "--junit",
            str(suite),
        ],
    )
    assert result.exit_code == 0
    assert "kept 1 of 3 collected tests (2 filtered out)" in result.output
    assert "matched=1 unmatched=0" in result.output


def test_env_var_selects_junit(tmp_path, monkeypatch):
    monkeypatch.delenv("BETELJIRA_JIRA_URL", raising=False)
    write_module(tmp_path, "test_sample.py", MODULE)
    module_dotted = (
        str(tmp_path / "test_sample.py").replace("/", ".").removesuffix(".py")
    )
    suite = _write_junit(tmp_path, [(module_dotted, "test_beta")])
    monkeypatch.setenv("BETELJIRA_JUNIT", str(suite))

    runner = CliRunner()
    result = runner.invoke(main, ["test-case", str(tmp_path), "--profile", "basic"])
    assert result.exit_code == 0
    assert "kept 1 of 3 collected tests (2 filtered out)" in result.output
    assert "test_beta" in result.output


def test_classname_package_prefix_quirk(tmp_path):
    """classname with leading packages finds nothing (same as correlate)."""
    tests = _collect(tmp_path)
    suite = _write_junit(tmp_path, [("lead.pkgs.test_sample", "test_alpha")])
    kept, filtered_out = filter_tests_by_junit(tests, suite)
    matched, unmatched = correlate(parse_junit(suite), tests)
    assert kept == []
    assert matched == []
    assert len(unmatched) == 1
