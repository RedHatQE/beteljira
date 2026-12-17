"""Upsert correctness tests for Test Cases and Test Results."""

import re

import pytest

from beteljira.collector import collect_tests, flatten_tests
from beteljira.jiraclient import JiraClientError, JiraWriteError
from beteljira.junit import JUnitOutcome
from beteljira.profile import load_builtin_profile
from beteljira.testcases import resolve_case_key, upsert_cases
from beteljira.testresults import ResultItem, RunContext, upsert_results
from tests.conftest import DOCSTRING_MODULE
from tests.test_collector import write_module


class FakeJira:
    """Dict-backed fake implementing the client's API surface."""

    def __init__(self):
        self.issues = {}  # key -> {"key": ..., "fields": {...}}
        self.next_id = 1000
        self.created_keys = []
        self.updated_keys = []
        self.update_calls = []
        self.transition_calls = []
        self.search_queries = []

    def _next_key(self, project="ST"):
        key = f"{project}-{self.next_id}"
        self.next_id += 1
        return key

    def search_jql(self, jql, fields=None, max_results=100):
        self.search_queries.append(jql)
        match = re.search(r'"([^"]+)"', jql)
        token = match.group(1) if match else None
        hits = []
        for key, issue in self.issues.items():
            f = issue["fields"]
            itype = f.get("issuetype", {}).get("name")
            if "issuetype" in jql and itype not in jql:
                continue
            if token and (
                f.get("customfield_10591") == token or token in (f.get("labels") or [])
            ):
                hits.append({"key": key, "fields": f})
        return hits

    def get_issue(self, key, fields=None):
        return self.issues.get(key)

    def create_issue(self, fields):
        project = fields.get("project", {}).get("key", "ST")
        key = self._next_key(project)
        issue = {"key": key, "fields": dict(fields)}
        parent_key = (fields.get("parent") or {}).get("key")
        if parent_key and parent_key in self.issues:
            stub = {
                "key": key,
                "fields": {
                    "issuetype": dict(fields.get("issuetype", {})),
                    "summary": fields.get("summary", ""),
                    "status": {"name": "New"},
                },
            }
            self.issues[parent_key]["fields"].setdefault("subtasks", []).append(stub)
        self.issues[key] = issue
        self.created_keys.append(key)
        return key

    def update_issue(self, key, fields):
        self.issues[key]["fields"].update(fields)
        self.updated_keys.append(key)
        self.update_calls.append((key, dict(fields)))

    def transition_issue(self, key, transition_id):
        self.transition_calls.append((key, str(transition_id)))

    def list_fields(self):
        # RHELTEST-ish field list for name→id resolution tests.
        return [
            {"id": "customfield_10591", "name": "id"},
            {"id": "customfield_10606", "name": "AssignedTeam"},
            {"id": "customfield_10742", "name": "Component Fix Version(s)"},
            {"id": "customfield_10766", "name": "External URL"},
            {"id": "customfield_10772", "name": "Architecture"},
            {"id": "customfield_10933", "name": "URL"},
            {"id": "customfield_11498", "name": "Test Steps"},
            {"id": "customfield_11499", "name": "Tier"},
            {"id": "customfield_11500", "name": "Compose Version"},
        ]

    def get_transitions(self, key):
        return [{"id": "31", "name": "Done"}, {"id": "11", "name": "New"}]

    def close(self):
        pass

    def add_label(self, key, label):
        labels = self.issues[key]["fields"].setdefault("labels", [])
        if label not in labels:
            labels.append(label)


def collect_all(tmp_path, content=DOCSTRING_MODULE):
    write_module(tmp_path, "test_sample.py", content)
    collected = collect_tests(str(tmp_path))
    return flatten_tests(collected)


def test_create_stamps_lookup_key_basic_profile(tmp_path):
    profile = load_builtin_profile("basic")
    profile.project = "ST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    report = upsert_cases(client, tests, profile, dry_run=False)
    assert not report.failed
    case_key = report.created[0][1]
    labels = client.issues[case_key]["fields"]["labels"]
    assert any(label.startswith("tc-") for label in labels)


def test_create_stamps_lookup_key_rheltest_profile(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    report = upsert_cases(client, tests, profile, dry_run=False)
    assert not report.failed
    case_key = report.created[0][1]
    assert (
        client.issues[case_key]["fields"]["customfield_10591"] == tests[0].fields["id"]
    )


def test_upsert_cases_idempotent(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    first = upsert_cases(client, tests, profile, dry_run=False)
    assert len(first.created) == len(tests)
    second = upsert_cases(client, tests, profile, dry_run=False)
    assert second.created == []
    assert second.updated == []
    # Targeted writes: when nothing differs nothing is PUT at all.
    assert client.update_calls == []
    assert len(second.skipped) == len(tests)


def test_update_pushes_only_differing_fields(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    created = upsert_cases(
        client,
        tests,
        profile,
        dry_run=False,
        automation_script_format="x/{path}#{lineno}",
    )
    assert len(created.created) == len(tests)
    client.update_calls.clear()

    # Drift only the bucket A field (source URL) on one stored case.
    target_key = created.created[0][1]
    client.issues[target_key]["fields"]["customfield_10933"] = "https://stale-url"

    second = upsert_cases(
        client,
        tests,
        profile,
        dry_run=False,
        automation_script_format="x/{path}#{lineno}",
    )
    assert len(second.updated) == 1
    assert second.updated[0][1] == target_key
    changed_fields = set(client.update_calls[0][1])
    assert changed_fields == {"customfield_10933"}


def test_update_steps_field_adf_roundtrip_is_not_a_spurious_diff(tmp_path):
    """A case created by beteljira (ADF steps) compares equal to itself."""
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    upsert_cases(client, tests, profile, dry_run=False)
    client.update_calls.clear()

    # Simulate Jira echoing the document with cosmetic differences: extra
    # table attrs and non-normalized text spacing must not count as changes.
    for issue in client.issues.values():
        steps = issue["fields"].get("customfield_11498")
        if steps:
            steps["content"][0]["attrs"] = {
                "isNumberColumnEnabled": True,
                "layout": "wide",
            }

    second = upsert_cases(client, tests, profile, dry_run=False)
    assert second.updated == []
    assert client.update_calls == []


def test_ambiguous_lookup_raises(tmp_path):
    profile = load_builtin_profile("basic")
    profile.project = "ST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    first = upsert_cases(client, tests, profile, dry_run=False)
    assert not first.failed
    # Manufacture a duplicate: clone the created issue under a new key
    case_key = first.created[0][1]
    dup = client.issues[case_key]
    dup_key = client._next_key("ST")
    client.issues[dup_key] = {"key": dup_key, "fields": dict(dup["fields"])}
    with pytest.raises(JiraClientError):
        resolve_case_key(client, tests[0], profile)


def _item(test, outcome):
    return ResultItem(test=test, outcome=outcome, case_key=None)


def test_results_create_subtask_and_transition(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=None,
        status="passed",
        message=None,
        time=0.1,
    )
    item = ResultItem(test=tests[0], outcome=outcome, case_key=case_key)
    run = RunContext(
        compose="RHEL-10.4-20261125.1",
        architecture="x86_64",
        test_cycle="CTC1",
        labels=["FIPS_MODE"],
    )
    report = upsert_results(client, [item], profile, run, dry_run=False)
    assert not report.failed
    result_key = report.created[0][1]
    result = client.issues[result_key]["fields"]
    assert result["parent"] == {"key": case_key}
    assert result["issuetype"]["name"] == "Test Result"
    assert client.transition_calls == [(result_key, profile.transition_pass)]
    assert "Automated" in result["labels"]
    assert "FIPS_MODE" in result["labels"]


def test_results_fail_routes_to_fail_transition(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=None,
        status="failure",
        message="boom",
        time=0.1,
    )
    item = ResultItem(test=tests[0], outcome=outcome, case_key=case_key)
    report = upsert_results(
        client, [item], profile, RunContext(compose="RHEL-10.4-1"), dry_run=False
    )
    assert client.transition_calls[-1] == (
        report.created[0][1],
        profile.transition_fail,
    )


def test_skipped_outcome_creates_no_result(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=None,
        status="skipped",
        message="reason",
        time=0.1,
    )
    item = ResultItem(test=tests[0], outcome=outcome, case_key=case_key)
    before = list(client.created_keys)
    report = upsert_results(
        client, [item], profile, RunContext(compose="RHEL-10.4-1"), dry_run=False
    )
    assert report.created == []
    assert client.created_keys == before  # nothing new created


def test_existing_result_is_updated_not_duplicated(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    def run_once():
        outcome = JUnitOutcome(
            classname="x",
            name="test_with_docstring",
            base_id="x",
            parameters=None,
            status="passed",
            message=None,
            time=0.1,
        )
        item = ResultItem(test=tests[0], outcome=outcome, case_key=case_key)
        return upsert_results(
            client,
            [item],
            profile,
            RunContext(
                compose="RHEL-10.4-20261125.1",
                architecture="x86_64",
                test_cycle="CTC1",
                labels=["FIPS_MODE"],
            ),
            dry_run=False,
        )

    first = run_once()
    second = run_once()
    assert first.created and not second.created
    assert len(second.updated) == 1


def test_cycle_labels_do_not_fork_results(tmp_path):
    """Both CTC1 and RC are in ignore_labels: same fixVersion/arch/params = one result."""
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    def run(label):
        outcome = JUnitOutcome(
            classname="x",
            name="test_with_docstring",
            base_id="x",
            parameters=None,
            status="passed",
            message=None,
            time=0.1,
        )
        item = ResultItem(test=tests[0], outcome=outcome, case_key=case_key)
        return upsert_results(
            client,
            [item],
            profile,
            RunContext(
                compose="RHEL-10.4-20261125.1",
                architecture="x86_64",
                test_cycle=label,
                labels=[label],
            ),
            dry_run=False,
        )

    first = run("CTC1")
    second = run("RC")
    assert first.created and second.updated and not second.created


def test_labels_match_respects_ignore_labels(tmp_path):
    """With 'labels' in upsert_match, ignore_labels are dropped from both sides."""
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    profile.upsert_match = ["fixVersions", "customfield_10772", "labels"]
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    def run(label):
        outcome = JUnitOutcome(
            classname="x",
            name="test_with_docstring",
            base_id="x",
            parameters=None,
            status="passed",
            message=None,
            time=0.1,
        )
        item = ResultItem(test=tests[0], outcome=outcome, case_key=case_key)
        return upsert_results(
            client,
            [item],
            profile,
            RunContext(
                compose="RHEL-10.4-20261125.1",
                architecture="x86_64",
                test_cycle=label,
                labels=[label],
            ),
            dry_run=False,
        )

    first = run("CTC1")
    second = run("RC")  # RC also ignored -> matches existing -> update
    third = run("FIPS_MODE")  # FIPS_MODE not ignored -> new result
    assert first.created
    assert second.updated and not second.created
    assert third.created


def test_dry_run_makes_zero_jira_calls(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    upsert_cases(client, tests, profile, dry_run=True)
    assert client.issues == {}
    assert client.search_queries == []


def test_rheltest_testcase_payload_is_valid(tmp_path):
    profile = load_builtin_profile("rheltest")
    tests = collect_all(tmp_path)
    from beteljira.testcases import build_case_payload

    payload = build_case_payload(
        tests[0], profile, automation_script_format="x/{path}#{lineno}"
    )
    assert payload["issuetype"] == {"name": "Test Case"}
    assert payload["components"] == [{"name": "my-component"}]


def _run_result(client, case_key, test, *, parameters, fips, profile):
    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=parameters,
        status="passed",
        message=None,
        time=0.1,
    )
    item = ResultItem(test=test, outcome=outcome, case_key=case_key)
    run = RunContext(
        compose="RHEL-10.4-20261125.1",
        architecture="x86_64",
        test_cycle="CTC1",
        labels=[],
        fips_mode="true" if fips else "",
    )
    return upsert_results(client, [item], profile, run, dry_run=False)


def _result_subtasks(client, parent_key):
    return [
        key
        for key, issue in client.issues.items()
        if (issue["fields"].get("parent") or {}).get("key") == parent_key
    ]


def test_fips_and_standard_cells_distinct_nonparametrized(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    first = _run_result(
        client, case_key, tests[0], parameters=None, fips=True, profile=profile
    )
    second = _run_result(
        client, case_key, tests[0], parameters=None, fips=False, profile=profile
    )
    assert first.created and second.created
    assert first.created[0][1] != second.created[0][1]

    # Both reruns must be idempotent updates against their own subtask
    again_fips = _run_result(
        client, case_key, tests[0], parameters=None, fips=True, profile=profile
    )
    again_std = _run_result(
        client, case_key, tests[0], parameters=None, fips=False, profile=profile
    )
    assert again_fips.updated and not again_fips.created
    assert again_std.updated and not again_std.created
    assert sorted(_result_subtasks(client, case_key)) == sorted(
        [first.created[0][1], second.created[0][1]]
    )


def test_fips_and_standard_cells_distinct_parametrized(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    first = _run_result(
        client, case_key, tests[0], parameters="1, 2, 3", fips=True, profile=profile
    )
    second = _run_result(
        client, case_key, tests[0], parameters="1, 2, 3", fips=False, profile=profile
    )
    assert first.created and second.created
    assert first.created[0][1] != second.created[0][1]

    again_fips = _run_result(
        client, case_key, tests[0], parameters="1, 2, 3", fips=True, profile=profile
    )
    again_std = _run_result(
        client, case_key, tests[0], parameters="1, 2, 3", fips=False, profile=profile
    )
    assert again_fips.updated and not again_fips.created
    assert again_std.updated and not again_std.created


def test_fips_runs_do_not_match_standard_substring(tmp_path):
    """Regression for NEW-1: '1, 2, 3' must not match '1, 2, 3, fips'."""
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    fips = _run_result(
        client, case_key, tests[0], parameters="1, 2, 3", fips=True, profile=profile
    )
    std = _run_result(
        client, case_key, tests[0], parameters="1, 2, 3", fips=False, profile=profile
    )
    # standard cell creates its own subtask instead of updating the FIPS one
    assert std.created and std.created[0][1] != fips.created[0][1]
    assert len(_result_subtasks(client, case_key)) == 2


def test_parameter_field_written_as_adf_and_roundtrips(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring[p]",
        base_id="x",
        parameters="a, b",
        status="passed",
        message=None,
        time=0.1,
    )
    item = ResultItem(test=tests[0], outcome=outcome, case_key=case_key)
    run = RunContext(
        compose="RHEL-10.4-20261125.1", architecture="x86_64", test_cycle="CTC1"
    )
    report = upsert_results(client, [item], profile, run, dry_run=False)
    assert not report.failed
    stored = client.issues[report.created[0][1]]["fields"]["customfield_11498"]
    assert isinstance(stored, dict) and stored.get("type") == "doc"

    again = upsert_results(
        client,
        [ResultItem(test=tests[0], outcome=outcome, case_key=case_key)],
        profile,
        run,
        dry_run=False,
    )
    assert again.updated and not again.created


def test_parameter_match_ignores_boilerplate_prose(tmp_path):
    """Only the 'Parameter Values:' tail decides a match; the prose sentence
    (incl. Java-harness 'data driven' wording) may evolve freely."""
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring[p]",
        base_id="x",
        parameters="a, b",
        status="passed",
        message=None,
        time=0.1,
    )
    item = ResultItem(test=tests[0], outcome=outcome, case_key=case_key)
    run = RunContext(
        compose="RHEL-10.4-20261125.1", architecture="x86_64", test_cycle="CTC1"
    )
    first = upsert_results(client, [item], profile, run, dry_run=False)
    created_key = first.created[0][1]
    # Rewrite the stored value to Java-harness wording but keep the identical
    # Parameter Values tail; matcher must update, not duplicate:
    client.issues[created_key]["fields"]["customfield_11498"] = {
        "version": 1,
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {
                        "type": "text",
                        "text": "This is the test result of a data driven test case run with the following parameters.",
                    },
                    {"type": "hardBreak"},
                    {"type": "text", "text": "Parameter Values: (a, b)"},
                ],
            }
        ],
    }
    second = upsert_results(
        client,
        [ResultItem(test=tests[0], outcome=outcome, case_key=case_key)],
        profile,
        run,
        dry_run=False,
    )
    assert second.updated and not second.created


class ScreenDroppingFakeJira(FakeJira):
    """FakeJira that drops screen-less create fields, like RHELTEST's create screen.

    The real create screen silently drops these fields; they only stick via
    the follow-up PUT, so a failed PUT leaves them absent on read-back.
    """

    screen_dropped = ("customfield_11500", "customfield_10742")

    def create_issue(self, fields):
        fields = dict(fields)
        for name in self.screen_dropped:
            fields.pop(name, None)
        return super().create_issue(fields)


class FailingUpdateFakeJira(ScreenDroppingFakeJira):
    """update_issue fails for the given field names (read-back shows them absent)."""

    def __init__(self, fail_on=()):
        super().__init__()
        self.fail_on = set(fail_on)
        self.screen_dropped = tuple(self.fail_on)

    def update_issue(self, key, fields):
        if any(name in self.fail_on for name in fields):
            raise JiraClientError("HTTP 400: Field cannot be set on this screen")
        return super().update_issue(key, fields)


class LandedWriteFakeJira(ScreenDroppingFakeJira):
    """update_issue applies the write, then raises a 500-like error (UPP gateway)."""

    def update_issue(self, key, fields):
        super().update_issue(key, fields)
        raise JiraWriteError(
            "PUT issue failed: HTTP 500: UPPHTTPClientException: "
            "UPP returned result with missing actions from input"
        )


class DroppedWriteFakeJira(ScreenDroppingFakeJira):
    """update_issue raises a 500-like error without applying the write."""

    def update_issue(self, key, fields):
        raise JiraWriteError(
            "PUT issue failed: HTTP 500: UPPHTTPClientException: "
            "UPP returned result with missing actions from input"
        )


def _create_result(
    client,
    case_key,
    test,
    *,
    compose="RHEL-10.4-20261125.1",
    component_versions=(),
    profile=None,
):
    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=None,
        status="passed",
        message=None,
        time=0.1,
    )
    item = ResultItem(test=test, outcome=outcome, case_key=case_key)
    run = RunContext(
        compose=compose,
        architecture="x86_64",
        test_cycle="CTC1",
        component_versions=list(component_versions),
    )
    return upsert_results(client, [item], profile, run, dry_run=False)


def test_create_issues_post_create_put_for_compose_and_component_version(tmp_path):
    """Compose Version is not on the RHELTEST create screen: set via follow-up PUT."""
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    report = _create_result(
        client,
        case_key,
        tests[0],
        component_versions=["rpm-name-1.2.3-4.el10"],
        profile=profile,
    )
    assert not report.failed
    result_key = report.created[0][1]
    assert (result_key, {"customfield_11500": "RHEL-10.4-20261125.1"}) in (
        client.update_calls
    )
    assert (result_key, {"customfield_10742": "rpm-name-1.2.3-4.el10"}) in (
        client.update_calls
    )
    stored = client.issues[result_key]["fields"]
    assert stored["customfield_11500"] == "RHEL-10.4-20261125.1"
    assert stored["customfield_10742"] == "rpm-name-1.2.3-4.el10"


def test_create_post_create_put_failure_keeps_issue_and_reports(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FailingUpdateFakeJira(fail_on={"customfield_11500"})
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    report = _create_result(
        client,
        case_key,
        tests[0],
        component_versions=["rpm-name-1.2.3-4.el10"],
        profile=profile,
    )
    # The created issue is kept (no rollback) …
    result_key = report.created[0][1]
    assert result_key in client.issues
    # … the failure names the created key and the field …
    failed_messages = [message for _, message in report.failed]
    assert any(
        f"created {result_key} but setting customfield_11500 failed" in message
        for message in failed_messages
    )
    # … the other field is still applied (separate PUT) …
    assert (result_key, {"customfield_10742": "rpm-name-1.2.3-4.el10"}) in (
        client.update_calls
    )
    # … and the PASS/FAIL transition still happened.
    assert (result_key, profile.transition_pass) in client.transition_calls


def test_create_post_create_put_failure_does_not_abort_run(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FailingUpdateFakeJira(fail_on={"customfield_11500"})
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    items = [
        ResultItem(
            test=test,
            outcome=JUnitOutcome(
                classname="x",
                name=test.name,
                base_id="x",
                parameters=str(index),
                status="passed",
                message=None,
                time=0.1,
            ),
            case_key=case_key,
        )
        for index, test in enumerate(tests)
    ]
    run = RunContext(compose="RHEL-10.4-20261125.1", architecture="x86_64")
    report = upsert_results(client, items, profile, run, dry_run=False)
    # Both results were created despite both PUT failures.
    assert len(report.created) == len(tests)
    assert len(report.failed) == len(tests)


def test_create_post_create_put_500_with_landed_write_counts_as_success(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = LandedWriteFakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    report = _create_result(
        client,
        case_key,
        tests[0],
        component_versions=["rpm-name-1.2.3-4.el10"],
        profile=profile,
    )
    # The 500 from the compliance gateway is not a failure: the writes landed.
    assert not report.failed
    result_key = report.created[0][1]
    stored = client.issues[result_key]["fields"]
    assert stored["customfield_11500"] == "RHEL-10.4-20261125.1"
    assert stored["customfield_10742"] == "rpm-name-1.2.3-4.el10"


def test_create_post_create_put_500_without_landed_write_reports_failure(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = DroppedWriteFakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]

    report = _create_result(
        client,
        case_key,
        tests[0],
        component_versions=["rpm-name-1.2.3-4.el10"],
        profile=profile,
    )
    # The write did not land: failure is reported as today.
    result_key = report.created[0][1]
    failed_messages = [message for _, message in report.failed]
    assert any(
        f"created {result_key} but setting customfield_11500 failed" in message
        for message in failed_messages
    )
    assert any(
        f"created {result_key} but setting customfield_10742 failed" in message
        for message in failed_messages
    )


def test_dry_run_makes_no_post_create_put(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]
    client.update_calls.clear()

    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=None,
        status="passed",
        message=None,
        time=0.1,
    )
    item = ResultItem(test=tests[0], outcome=outcome, case_key=case_key)
    run = RunContext(compose="RHEL-10.4-20261125.1", architecture="x86_64")
    report = upsert_results(client, [item], profile, run, dry_run=True)
    assert report.created  # would-create is still reported
    assert client.update_calls == []


def test_dry_run_with_client_names_unmatched_outcomes(tmp_path):
    """--resolve: outcomes with no resolved Test Case are named skips, not would-creates."""
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=None,
        status="passed",
        message=None,
        time=0.1,
    )
    item = ResultItem(test=tests[0], outcome=outcome, case_key=None)
    run = RunContext(compose="RHEL-10.4-20261125.1", architecture="x86_64")
    report = upsert_results(client, [item], profile, run, dry_run=True)
    assert not report.created
    assert [reason for _, reason in report.skipped] == ["no matching Test Case found"]
    assert client.created_keys == []  # zero writes
    assert client.update_calls == []


def test_dry_run_with_client_counts_would_update(tmp_path):
    """--resolve: an outcome matching an existing result is a would-update, read-only."""
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]
    _create_result(client, case_key, tests[0], profile=profile)
    client.update_calls.clear()
    client.created_keys.clear()
    client.transition_calls.clear()

    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=None,
        status="passed",
        message=None,
        time=0.1,
    )
    item = ResultItem(test=tests[0], outcome=outcome, case_key=case_key)
    run = RunContext(
        compose="RHEL-10.4-20261125.1",
        architecture="x86_64",
        test_cycle="CTC1",
    )
    report = upsert_results(client, [item], profile, run, dry_run=True)
    assert not report.created
    assert len(report.updated) == 1  # WOULD UPDATE, not WOULD CREATE
    assert not report.skipped
    assert client.update_calls == []  # zero writes
    assert client.created_keys == []
    assert client.transition_calls == []


def test_plain_dry_run_without_client_counts_would_create(tmp_path):
    """Plain dry-run (no creds): every non-skipped outcome is a would-create."""
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    outcome = JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=None,
        status="passed",
        message=None,
        time=0.1,
    )
    item = ResultItem(test=tests[0], outcome=outcome, case_key=None)
    run = RunContext(compose="RHEL-10.4-20261125.1", architecture="x86_64")
    report = upsert_results(None, [item], profile, run, dry_run=True)
    assert len(report.created) == 1
    assert not report.updated
    assert not report.skipped
