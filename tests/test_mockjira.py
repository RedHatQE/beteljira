"""Mock-Jira tests: verify the exact JQL and payloads beteljira sends."""

from beteljira.collector import collect_tests, flatten_tests
from beteljira.junit import JUnitOutcome
from beteljira.profile import load_builtin_profile
from beteljira.testcases import build_case_payload, resolve_case_key
from beteljira.testresults import (
    ResultItem,
    RunContext,
    _adf_text,
    build_result_payload,
)
from tests.conftest import DOCSTRING_MODULE
from tests.test_collector import write_module


class FakeJiraClient:
    def __init__(self, case_key="RHELTEST-100", case_fields=None):
        self.case_key = case_key
        self.case_fields = case_fields or {}
        self.jql_queries = []
        self.created = []
        self.updated = []
        self.transitions = []

    def search_jql(self, jql, fields=None, max_results=100):
        self.jql_queries.append(jql)
        if self.case_key:
            return [{"key": self.case_key, "fields": self.case_fields}]
        return []

    def get_issue(self, key, fields=None):
        return {"key": key, "fields": self.case_fields}


def collect_one(tmp_path, module="test_sample.py"):
    write_module(tmp_path, module, DOCSTRING_MODULE)
    collected = collect_tests(str(tmp_path))
    tests = {test.name: test for test in flatten_tests(collected)}
    return tests["test_with_docstring"], tests["test_parametrized"]


def test_resolve_customfield_lookup(tmp_path):
    profile = load_builtin_profile("rheltest")
    test, _ = collect_one(tmp_path)
    client = FakeJiraClient(case_key="RHELTEST-24821")
    key = resolve_case_key(client, test, profile)
    assert key == "RHELTEST-24821"
    assert client.jql_queries == [
        'customfield_10591 = "11111111-1111-4111-8111-111111111111" AND issuetype = "Test Case"'
    ]


def test_resolve_label_lookup(tmp_path):
    profile = load_builtin_profile("basic")
    test, _ = collect_one(tmp_path)
    client = FakeJiraClient(case_key="ST-1")
    key = resolve_case_key(client, test, profile)
    assert key == "ST-1"
    assert client.jql_queries == [
        'labels = "tc-11111111-1111-4111-8111-111111111111" AND issuetype = "Task"'
    ]


def test_rheltest_case_payload_fields(tmp_path):
    profile = load_builtin_profile("rheltest")
    test, _ = collect_one(tmp_path)
    payload = build_case_payload(
        test, profile, automation_script_format="https://example.test/{path}#{lineno}"
    )
    assert payload["summary"] == "A test with docstrings"
    assert payload["components"] == [{"name": "my-component"}]
    assert payload["labels"] == ["Automated"]
    assert payload["customfield_10606"] == {"value": "my-team"}
    assert (
        payload["customfield_10933"]
        == f"https://example.test/{test.module}#{test.lineno}"
    )
    assert payload["customfield_11498"].get("type") == "doc", (
        "case steps must be written as an ADF document"
    )
    assert "Do the first thing" in _adf_text(payload["customfield_11498"])


def test_basic_case_payload_standard_fields_only(tmp_path):
    profile = load_builtin_profile("basic")
    test, _ = collect_one(tmp_path)
    payload = build_case_payload(test, profile)
    assert payload["issuetype"] == {"name": "Task"}
    assert "customfield_10591" not in payload
    assert payload["components"] == [{"name": "my-component"}]


def test_result_payload_labels_and_fixversion(tmp_path):
    profile = load_builtin_profile("rheltest")
    test, parametrized = collect_one(tmp_path)
    run = RunContext(
        compose="RHEL-10.4-20261125.1",
        architecture="x86_64",
        test_cycle="CTC1",
        labels=["FIPS_MODE"],
    )
    item = ResultItem(
        test=parametrized,
        outcome=JUnitOutcome(
            classname="x",
            name="test_parametrized[1]",
            base_id="x",
            parameters="1, 2, 3",
            status="passed",
            message=None,
            time=0.1,
        ),
    )
    payload = build_result_payload(item, profile, run)
    assert payload["fixVersions"] == [{"name": "rhel-10.4"}]
    assert payload["customfield_11500"] == "RHEL-10.4-20261125.1"
    assert payload["customfield_10772"] == [{"value": "x86_64"}]
    assert "Automated" in payload["labels"] and "FIPS_MODE" in payload["labels"]
    assert "Parameter Values: (1, 2, 3)" in _adf_text(payload["customfield_11498"])
    assert payload["summary"] == "test_sample.test_parametrized"


def test_result_payload_fips_parameter_marker(tmp_path):
    profile = load_builtin_profile("rheltest")
    test, parametrized = collect_one(tmp_path)
    outcome = JUnitOutcome(
        classname="x",
        name="test_parametrized[1]",
        base_id="x",
        parameters="1, 2, 3",
        status="passed",
        message=None,
        time=0.1,
    )
    plain_outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=None,
        status="passed",
        message=None,
        time=0.1,
    )

    fips_payload = build_result_payload(
        ResultItem(test=parametrized, outcome=outcome),
        profile,
        RunContext(
            compose="RHEL-10.4-20261125.1",
            architecture="x86_64",
            test_cycle="CTC1",
            fips_mode="true",
        ),
    )
    assert _adf_text(fips_payload["customfield_11498"]).endswith(", fips")

    plain_payload = build_result_payload(
        ResultItem(test=parametrized, outcome=outcome),
        profile,
        RunContext(
            compose="RHEL-10.4-20261125.1",
            architecture="x86_64",
            test_cycle="CTC1",
        ),
    )
    assert "fips" not in _adf_text(plain_payload["customfield_11498"])

    # no parameters: fips marker is the whole field; non-fips sets nothing
    fips_plain = build_result_payload(
        ResultItem(test=test, outcome=plain_outcome),
        profile,
        RunContext(
            compose="RHEL-10.4-20261125.1", architecture="x86_64", fips_mode="true"
        ),
    )
    assert _adf_text(fips_plain["customfield_11498"]) == "fips"

    plain_plain = build_result_payload(
        ResultItem(test=test, outcome=plain_outcome),
        profile,
        RunContext(compose="RHEL-10.4-20261125.1", architecture="x86_64"),
    )
    assert "customfield_11498" not in plain_plain


def test_fix_version_derivation():
    from beteljira.testresults import derive_fix_version

    assert derive_fix_version("RHEL-10.4-20261125.1") == "rhel-10.4"
    assert derive_fix_version("RHEL-9.10.0-updates-20261125.1") == "rhel-9.10.z"
    assert derive_fix_version("not a compose") == ""
